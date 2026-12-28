"""Recipe-owned project assembly through the original Orca-family CLI.

The native load-assemble-list implementation owns mesh import, placement, copies,
multipart grouping, filament assignment and object/layer configuration. This
adapter writes that existing JSON protocol, never a 3MF model. Geometry readback
reuses the common read-only probe; process values reuse native_configure.

An assembly creates a new project from STL/OBJ inputs. It is not an editor for an
arbitrary existing 3MF or an active GUI project. Retained logical IDs and source
hashes make explicit follow-up rebuilding possible without losing ownership.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import shutil
import uuid
import zipfile

from . import native_cli as native
from .geometry import inspect_3mf, _read_xml
from .native_configure import CHANGE_PROPERTIES, normalize_changes, setting_matches, _geometry_check, _PROFILE_FIELDS


RECIPE_SCHEMA = "velvetos.universal_slicer.assembly_recipe.v1"
_OBJECT_KEYS = {"id", "source", "source_sha256", "translation_mm", "filament_id", "group_id", "settings", "height_ranges", "subtype"}
_PLATE_KEYS = {"id", "name", "objects"}
VOLUME_SUBTYPES = ("normal_part", "negative_part", "modifier_part", "support_enforcer", "support_blocker")
_MATERIAL_SUBTYPES = {"normal_part", "modifier_part"}


class _AssemblyEffectUnverified(native.NativeCliError):
    """Native output exists but its metadata cannot identify every mesh part."""


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise native.NativeCliError(f"{name} must be an integer >= {minimum}")
    return value


def _identifier(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise native.NativeCliError(f"{name} must be a nonempty string of at most 128 characters")
    return value


def _settings(value, scope="object"):
    if value == {}:
        return {}
    return {key: item["serialized_value"] for key, item in normalize_changes(value, "orca", scope=scope).items()}


def normalize_recipe(plates):
    """Normalize only the published recipe fields, preserving stable logical IDs."""
    if not isinstance(plates, list) or not plates:
        raise native.NativeCliError("plates must be a nonempty list")
    normalized, plate_ids, object_ids = [], set(), set()
    for plate_index, plate in enumerate(plates):
        if not isinstance(plate, dict) or set(plate) - _PLATE_KEYS:
            raise native.NativeCliError("Unsupported assembly plate fields")
        plate_id = _identifier(plate.get("id", f"plate-{plate_index + 1}"), "plate id")
        if plate_id in plate_ids:
            raise native.NativeCliError("Plate IDs must be unique")
        plate_ids.add(plate_id)
        name = _identifier(plate.get("name", plate_id), "plate name")
        rows = plate.get("objects")
        if not isinstance(rows, list) or not rows:
            raise native.NativeCliError("Each plate needs at least one source object")
        objects, grouped_settings, required_normal_groups = [], {}, set()
        for object_index, row in enumerate(rows):
            if not isinstance(row, dict) or set(row) - _OBJECT_KEYS:
                raise native.NativeCliError("Unsupported assembly object fields; native arbitrary object renaming is not available")
            oid = _identifier(row.get("id", f"{plate_id}-object-{object_index + 1}"), "object id")
            if oid in object_ids:
                raise native.NativeCliError("Logical object IDs must be unique across plates")
            object_ids.add(oid)
            if not isinstance(row.get("source"), str) or not row["source"]:
                raise native.NativeCliError("Each object needs a source STL or OBJ")
            source = Path(row["source"]).expanduser().resolve()
            if source.suffix.lower() not in {".stl", ".obj"} or not source.is_file() or not source.stat().st_size:
                raise native.NativeCliError("Native assembly accepts existing nonempty STL/OBJ meshes, not an existing project")
            source_hash = native._sha256(source)
            if "source_sha256" in row and row["source_sha256"] != source_hash:
                raise native.NativeCliError("Retained recipe source changed: " + oid)
            translation = row.get("translation_mm", [0, 0, 0])
            if not isinstance(translation, (list, tuple)) or len(translation) != 3:
                raise native.NativeCliError("translation_mm must contain X, Y and Z offsets")
            translation = [native._number(number, "translation_mm") for number in translation]
            filament = _integer(row.get("filament_id", 1), "filament_id", 1)
            group = _integer(row.get("group_id", 0), "group_id")
            subtype = row.get("subtype", "normal_part")
            # Native type_from_string silently maps unknown values to a normal
            # part. Reject misspellings before any execution or support claim.
            if subtype not in VOLUME_SUBTYPES:
                raise native.NativeCliError("Unknown native volume subtype")
            if subtype != "normal_part" and (not group or source.suffix.lower() != ".stl"):
                raise native.NativeCliError("Native non-normal volumes require an STL source and a multipart group")
            settings = _settings(row.get("settings", {}), scope="volume" if subtype == "modifier_part" else "object")
            ranges = row.get("height_ranges", [])
            if not isinstance(ranges, list):
                raise native.NativeCliError("height_ranges must be a list")
            normalized_ranges = []
            for value in ranges:
                if not isinstance(value, dict) or set(value) != {"min_z", "max_z", "settings"}:
                    raise native.NativeCliError("Height ranges require min_z, max_z and settings")
                minimum = native._number(value["min_z"], "min_z")
                maximum = native._number(value["max_z"], "max_z")
                if minimum < 0 or maximum <= minimum:
                    raise native.NativeCliError("Height ranges require 0 <= min_z < max_z")
                config = _settings(value["settings"], scope="layer")
                if not config:
                    raise native.NativeCliError("A height range must specify process settings")
                normalized_ranges.append({"min_z": minimum, "max_z": maximum, "settings": config})
            normalized_ranges.sort(key=lambda value: value["min_z"])
            if any(a["max_z"] > b["min_z"] for a, b in zip(normalized_ranges, normalized_ranges[1:])):
                raise native.NativeCliError("Height ranges may not overlap")
            if subtype != "normal_part" and normalized_ranges:
                raise native.NativeCliError("Native height ranges apply only to normal parts")
            if subtype not in _MATERIAL_SUBTYPES and (settings or filament != 1):
                raise native.NativeCliError("Negative/support volumes do not store per-volume process settings or material assignment")
            if group and subtype != "normal_part":
                required_normal_groups.add(group)
            if group and subtype == "normal_part":
                signature = (settings, normalized_ranges)
                if group in grouped_settings and signature != grouped_settings[group]:
                    raise native.NativeCliError("Members of one multipart group must request identical object settings and height ranges")
                grouped_settings[group] = signature
            normalized_object = {"id": oid, "source": str(source), "source_sha256": source_hash,
                            "translation_mm": translation, "filament_id": filament, "group_id": group,
                            "settings": settings, "height_ranges": normalized_ranges}
            if subtype != "normal_part":
                normalized_object["subtype"] = subtype
            objects.append(normalized_object)
        if required_normal_groups - grouped_settings.keys():
            raise native.NativeCliError("Each modifier/support/negative group needs a normal printable part")
        normalized.append({"id": plate_id, "name": name, "objects": objects})
    return {"schema": RECIPE_SCHEMA, "scope": "new_project_from_meshes", "plates": normalized}


def native_recipe(recipe, *, baseline=False):
    """Map to the existing native protocol; every entry has count=1.

    Native count>1 copies an already translated first mesh and adds the next
    offset. Explicit rows instead give every logical copy the requested offset.
    Multipart settings/ranges use the native assembled_params override, because
    merge_or_add_object copies volumes but does not copy layer ranges.
    """
    plates = []
    for plate in recipe["plates"]:
        objects, groups = [], {}
        for row in plate["objects"]:
            offset = [0, 0, 0] if baseline else row["translation_mm"]
            group = 0 if baseline else row["group_id"]
            ranges = [{"min_z": item["min_z"], "max_z": item["max_z"], "range_params": item["settings"]}
                      for item in row["height_ranges"]]
            native_object = {"path": row["source"], "count": 1, "filaments": [row["filament_id"]],
                            "pos_x": [offset[0]], "pos_y": [offset[1]], "pos_z": [offset[2]],
                            "assemble_index": [group], "print_params": row["settings"], "height_ranges": ranges}
            subtype = row.get("subtype", "normal_part")
            if not baseline and subtype != "normal_part":
                native_object["subtype"] = subtype
            objects.append(native_object)
            if group and subtype == "normal_part":
                groups[group] = {"assemble_index": group, "print_params": row["settings"], "height_ranges": ranges}
        plates.append({"plate_name": plate["name"], "need_arrange": False, "objects": objects,
                       "assembled_params": list(groups.values())})
    return {"plates": plates}


def _write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def _metadata_values(node):
    result = {}
    for item in node.findall("metadata"):
        key = item.get("key")
        # Bambu writes attribute-style mesh statistics such as face_count in
        # the same tag. They are not key/value process configuration entries.
        if key is None:
            continue
        if not key or key in result:
            raise native.NativeCliError("Native model settings contain missing or duplicate metadata keys")
        result[key] = item.get("value", "")
    return result


def read_assembly_state(path):
    """Read native saved geometry plus its existing object/plate/range metadata.

    No XML is written. The shared geometry reader checks the OPC archive, units,
    resource references and transformed meshes before metadata is inspected.
    """
    geometry = inspect_3mf(path)
    with zipfile.ZipFile(path) as archive:
        root = _read_xml(archive, "Metadata/model_settings.config")
        objects = {}
        for node in root.findall("object"):
            oid = node.get("id")
            if not oid or oid in objects:
                raise native.NativeCliError("Native object settings lack unique IDs")
            objects[oid] = {"id": oid, "settings": _metadata_values(node),
                            "parts": [{"id": part.get("id"), "subtype": part.get("subtype"),
                                       "settings": _metadata_values(part)} for part in node.findall("part")]}
        plates = [{**_metadata_values(plate),
                   "instances": [_metadata_values(item) for item in plate.findall("model_instance")]}
                  for plate in root.findall("plate")]
        ranges = {}
        if "Metadata/layer_config_ranges.xml" in archive.namelist():
            range_root = _read_xml(archive, "Metadata/layer_config_ranges.xml")
            for obj in range_root.findall("object"):
                ranges[int(obj.attrib["id"])] = [
                    {"min_z": float(item.attrib["min_z"]), "max_z": float(item.attrib["max_z"]),
                     "settings": {option.attrib["opt_key"]: option.text or "" for option in item.findall("option")}}
                    for item in obj.findall("range")]
    rows = []
    for index, geometry_row in enumerate(geometry["objects"]):
        if geometry_row["object_id"] not in objects:
            raise native.NativeCliError("Native geometry object has no matching settings metadata")
        rows.append({**geometry_row, "native_metadata": objects[geometry_row["object_id"]],
                     "height_ranges": ranges.get(index + 1, [])})
    return {"geometry": geometry, "objects": rows, "plates": plates}


def _near(left, right):
    return math.isclose(float(left), float(right), rel_tol=1e-7, abs_tol=0.001)


def _settings_match(requested, actual, scope="object"):
    normalized = normalize_changes(requested, "orca", scope=scope) if requested else {}
    # These are explicit object/volume/range overrides, not an effective global
    # profile. Extra known override keys would undo replace/clear semantics.
    # Structural native metadata (name, extruder, matrix, source_*) is excluded.
    if {key for key in actual if key in CHANGE_PROPERTIES} != set(normalized):
        return False
    for key, spec in normalized.items():
        if key not in actual or not setting_matches(actual[key], spec):
            return False
    return True


def _ranges_match(requested, actual):
    if len(requested) != len(actual):
        return False
    return all(_near(a["min_z"], b["min_z"]) and _near(a["max_z"], b["max_z"])
               and _settings_match(a["settings"], b["settings"], scope="layer") for a, b in zip(requested, actual))


def _bound_mesh_parts(row):
    """Bind native part IDs to leaves measured by the shared geometry walk.

    A repeated ID in distinct model parts cannot be resolved from native part
    metadata alone. Retain that as unverified rather than selecting by order.
    """
    metadata = row.get("native_metadata", {}).get("parts")
    leaves = row.get("mesh_parts")
    if not isinstance(metadata, list) or not metadata or not isinstance(leaves, list) or len(leaves) != len(metadata):
        raise _AssemblyEffectUnverified("Native part metadata cannot be bound to all measured mesh leaves")
    bound, indices = [], []
    for part in metadata:
        matches = [(i, leaf) for i, leaf in enumerate(leaves)
                   if part.get("id") and leaf.get("object_id") == part["id"] and leaf.get("model_part")]
        if len(matches) != 1 or matches[0][0] in indices:
            raise _AssemblyEffectUnverified("Native part ID has missing, repeated or ambiguous mesh-resource identity")
        index, leaf = matches[0]
        indices.append(index)
        bound.append(leaf)
    return bound, indices == list(range(len(leaves)))


def expected_groups(recipe, baseline):
    members = [row for plate in recipe["plates"] for row in plate["objects"]]
    if len(baseline["objects"]) != len(members):
        raise native.NativeCliError("Native baseline did not retain one object per recipe source row")
    groups, row_index = [], 0
    for plate in recipe["plates"]:
        group_lookup = {}
        for row in plate["objects"]:
            base = baseline["objects"][row_index]
            row_index += 1
            group_key = ("group", row["group_id"]) if row["group_id"] else ("object", row["id"])
            if group_key not in group_lookup:
                entry = {"plate_id": plate["id"], "plate_name": plate["name"], "group_id": row["group_id"],
                         "logical_ids": [], "settings": {}, "height_ranges": [],
                         "bbox_mm": {"min": [math.inf] * 3, "max": [-math.inf] * 3},
                         "part_filaments": [], "part_subtypes": [], "part_settings": [], "part_parent_settings": [],
                         "mesh_parts": []}
                group_lookup[group_key] = entry
                groups.append(entry)
            entry = group_lookup[group_key]
            entry["logical_ids"].append(row["id"])
            subtype = row.get("subtype", "normal_part")
            if subtype == "normal_part":
                entry["settings"], entry["height_ranges"] = row["settings"], row["height_ranges"]
            for axis, offset in enumerate(row["translation_mm"]):
                entry["bbox_mm"]["min"][axis] = min(entry["bbox_mm"]["min"][axis], base["bbox_mm"]["min"][axis] + offset)
                entry["bbox_mm"]["max"][axis] = max(entry["bbox_mm"]["max"][axis], base["bbox_mm"]["max"][axis] + offset)
            parts = base["native_metadata"]["parts"]
            if not parts:
                raise native.NativeCliError("Native baseline object has no saved mesh-part metadata")
            entry["part_filaments"].extend([row["filament_id"] if subtype in _MATERIAL_SUBTYPES else None] * len(parts))
            entry["part_subtypes"].extend([subtype] * len(parts))
            entry["part_settings"].extend([row["settings"] if subtype == "modifier_part" else {}] * len(parts))
            # Orca retains normal-part settings on the assembled parent only;
            # Bambu's native merge additionally copies the exact same config to
            # each normal volume. Accept these two observed native formats,
            # never a partial/stale/extra volume override that can mask parent
            # settings. Modifier settings remain independently volume-scoped.
            entry["part_parent_settings"].extend([row["settings"] if row["group_id"] and subtype == "normal_part" else None] * len(parts))
            measured_parts, ordered = _bound_mesh_parts(base)
            if not ordered:
                raise _AssemblyEffectUnverified("Native baseline part metadata and mesh traversal disagree on part order")
            for part in measured_parts:
                entry["mesh_parts"].append({"logical_id": row["id"],
                    "bbox_mm": {side: [value + offset for value, offset in zip(part["bbox_mm"][side], row["translation_mm"])]
                                for side in ("min", "max")},
                    "vertices": part["vertices"], "triangles": part["triangles"]})
    return groups


def _verify_effects(recipe, baseline, actual):
    expected = expected_groups(recipe, baseline)
    checks = {"object_count": actual["geometry"]["object_count"] == len(expected),
              "instance_count": actual["geometry"]["instance_count"] == len(expected),
              "plate_names": [p.get("plater_name") for p in actual["plates"]] == [p["name"] for p in recipe["plates"]]}
    mapping = []
    if len(actual["objects"]) != len(expected):
        checks["object_rows"] = False
    for index, (want, got) in enumerate(zip(expected, actual["objects"])):
        meta = got["native_metadata"]
        actual_parts, ordered = _bound_mesh_parts(got)
        object_checks = {
            "placement_bounds": all(_near(want["bbox_mm"][side][axis], got["bbox_mm"][side][axis])
                                    for side in ("min", "max") for axis in range(3)),
            "part_count": len(meta["parts"]) == len(want["part_filaments"]),
            "part_geometry_order": ordered,
            "part_placement_bounds": len(actual_parts) == len(want["mesh_parts"]) and all(
                all(_near(a["bbox_mm"][side][axis], b["bbox_mm"][side][axis]) for side in ("min", "max") for axis in range(3))
                for a, b in zip(want["mesh_parts"], actual_parts)),
            "part_mesh_counts": len(actual_parts) == len(want["mesh_parts"]) and all(
                a["vertices"] == b["vertices"] and a["triangles"] == b["triangles"]
                for a, b in zip(want["mesh_parts"], actual_parts)),
            "part_subtypes": [part["subtype"] for part in meta["parts"]] == want["part_subtypes"],
            "modifier_settings": len(meta["parts"]) == len(want["part_settings"])
                and all(_settings_match(requested, part["settings"], scope="volume")
                        or (parent is not None and _settings_match(parent, part["settings"], scope="object"))
                        for requested, parent, part in zip(want["part_settings"], want["part_parent_settings"], meta["parts"])),
            "object_settings": _settings_match(want["settings"], meta["settings"]),
            "height_ranges": _ranges_match(want["height_ranges"], got["height_ranges"]),
        }
        expected_plate = next(i for i, plate in enumerate(recipe["plates"]) if plate["id"] == want["plate_id"])
        memberships = [(plate_index, item.get("instance_id"))
                       for plate_index, plate in enumerate(actual["plates"])
                       for item in plate.get("instances", []) if item.get("object_id") == got["object_id"]]
        object_checks["plate_membership"] = memberships == [(expected_plate, "0")]
        if want["group_id"]:
            assigned = [part["settings"].get("extruder") for part in meta["parts"]]
        else:
            assigned = [meta["settings"].get("extruder")] * len(meta["parts"])
        object_checks["filament_assignments"] = len(assigned) == len(want["part_filaments"]) and all(
            number is None or value == str(number) for value, number in zip(assigned, want["part_filaments"]))
        checks.update({f"object_{index}.{key}": value for key, value in object_checks.items()})
        mapping.append({"logical_ids": want["logical_ids"], "plate_id": want["plate_id"],
                        "group_id": want["group_id"], "native_object_id": got["object_id"],
                        "native_instance_id": got["instance_id"], "native_name": meta["settings"].get("name"),
                        "native_part_ids": [part["id"] for part in meta["parts"]], "checks": object_checks,
                        "native_part_subtypes": [part["subtype"] for part in meta["parts"]],
                        "part_mapping": [{"logical_id": expected["logical_id"], "native_part_id": part["id"],
                            "model_part": measured["model_part"], "component_path": measured.get("component_path"),
                            "expected_bbox_mm": expected["bbox_mm"], "actual_bbox_mm": measured["bbox_mm"],
                            "vertices": measured["vertices"], "triangles": measured["triangles"]}
                            for expected, part, measured in zip(want["mesh_parts"], meta["parts"], actual_parts)],
                        "expected_bbox_mm": want["bbox_mm"], "actual_bbox_mm": got["bbox_mm"]})
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks, "object_mapping": mapping,
            "absolute_tolerance_mm": 0.001,
            "scope": "Native recipe effect readback; per-part bounds/counts/order, saved object settings, filaments, ranges and plate names; not full topology equivalence."}


def verify_effects(recipe, baseline, actual):
    try:
        return _verify_effects(recipe, baseline, actual)
    except _AssemblyEffectUnverified as error:
        return {"status": "effect_unverified", "checks": {"mesh_part_identity": False},
                "error": str(error), "object_mapping": [],
                "scope": "Native output exists, but complete part placement identity could not be verified."}


def _assemble_args(target, recipe_path, destination, datadir):
    argv = [str(target["path"])]
    if not native._is_qidi(target):
        argv += ["--datadir", str(datadir)]
    # Native rejects load-assemble-list when positional model files OR transform
    # flags are present. Placement is exclusively expressed in the recipe.
    return argv + native.profile_args(target) + ["--load-assemble-list", str(recipe_path), "--export-3mf", str(destination)]


def assemble_project_copy(target, plates, output, workspace, *, timeout=120):
    """Create/reopen a native project and verify every requested recipe effect."""
    if native._target_mode(target) != "orca":
        raise native.NativeCliError("The native assembly-list interface belongs to the Orca/Bambu family")
    binary = Path(target["path"]).expanduser().resolve()
    if not binary.is_file():
        raise native.NativeCliError("Installed native slicer executable does not exist")
    if (target.get("name"), target.get("version")) == ("Flash Studio Desktop", "1.7.26"):
        raise native.NativeCliError("Flash 1.7.26 assembly export can crash. Use project_transform_copy on a saved 3MF.")
    recipe = normalize_recipe(plates)
    has_special_volumes = any(row.get("subtype", "normal_part") != "normal_part"
                              for plate in recipe["plates"] for row in plate["objects"])
    if has_special_volumes and (target.get("name") != "Bambu Studio" or target.get("version") != "02.09.02.62"):
        raise native.NativeCliError("Native subtype recipes are source-matched only to Bambu Studio 02.09.02.62; other targets would ignore the field")
    root, destination = Path(workspace).expanduser().resolve(), Path(output).expanduser().resolve()
    if destination.suffix.lower() != ".3mf" or destination.exists() or not destination.is_relative_to(root):
        raise native.NativeCliError("output must be a new .3mf path inside the task workspace")
    timeout = native._number(timeout, "timeout", positive=True)
    native.profile_args(target)
    filaments = target.get("native_filaments", [])
    if not filaments or not target.get("native_settings"):
        raise native.NativeCliError("New native assembly requires an explicitly resolved machine/process and filament profile")
    if any(row["filament_id"] > len(filaments) for plate in recipe["plates"] for row in plate["objects"]):
        raise native.NativeCliError("Requested filament slot is not present in the explicitly selected profile")
    run_dir = root / "native-assemblies" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    datadir = run_dir / "datadir"
    datadir.mkdir()
    recipe_path, baseline_path, assembly_path = (run_dir / name for name in ("recipe-request.json", "native-baseline.json", "native-assembly.json"))
    _write_json(recipe_path, recipe)
    _write_json(baseline_path, native_recipe(recipe, baseline=True))
    _write_json(assembly_path, native_recipe(recipe))
    tracked = {row["source"]: row["source_sha256"] for plate in recipe["plates"] for row in plate["objects"]}
    for path in [*target.get("native_settings", []), *filaments, str(binary)]:
        tracked[str(Path(path).resolve())] = native._sha256(Path(path))
    result = {"status": "failed", "method": "native_assembly_project_copy", "scope": "project_file",
              "requested_effects_verified": False, "gui_session_modified": False,
              "target": {key: target[key] for key in ("id", "name", "version", "family", "path") if key in target},
              "recipe": {"path": str(recipe_path), "sha256": native._sha256(recipe_path), "schema": RECIPE_SCHEMA},
              "native_recipe": {"path": str(assembly_path), "sha256": native._sha256(assembly_path)},
              "inputs": [{"path": path, "sha256": sha} for path, sha in tracked.items()],
              "evidence_directory": str(run_dir), "receipt_path": str(run_dir / "receipt.json"),
              "readback": {"status": "not_run"},
              "limitations": ["New saved project assembled from explicit mesh sources; no arbitrary existing-project or live-GUI editing.",
                              "Placement uses native mesh translation; native object names are observed, not arbitrary rename requests.",
                              "Geometry verification measures bounds and counts; it is not full topology or paint equivalence."]}
    if has_special_volumes:
        result["native_subtype_contract"] = {"target": "Bambu Studio 02.09.02.62",
            "source_revision": "23a33758933e712c6041e1f8f135f7d6b50004aa",
            "implementation": "native load_assemble_plate_list / merge_or_add_object / ModelVolume::type_from_string",
            "verification": "Saved native part subtype and modifier configuration, followed by native reopen; no physical print or slicing-effect claim."}
    try:
        baseline_output = run_dir / "baseline.3mf"
        result["baseline"] = {"execution": native._execute(_assemble_args(target, baseline_path, baseline_output, datadir), run_dir, "baseline", timeout)}
        result["execution"] = result["baseline"]["execution"]
        if result["execution"]["status"] != "completed":
            raise native.NativeCliError("Native baseline assembly failed")
        result["baseline"]["artifact"] = native._archive_evidence(baseline_output)
        baseline = read_assembly_state(baseline_output)
        result["baseline"]["state"] = baseline
        staged, reopened = run_dir / "assembled.3mf", run_dir / "reopened.3mf"
        result["execution"] = native._execute(_assemble_args(target, assembly_path, staged, datadir), run_dir, "assembly", timeout)
        if result["execution"]["status"] != "completed":
            raise native.NativeCliError("Native requested assembly failed")
        artifact = native._archive_evidence(staged)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output_stream, staged.open("rb") as input_stream:
            shutil.copyfileobj(input_stream, output_stream)
        if native._sha256(destination) != artifact["sha256"]:
            raise native.NativeCliError("Published project differs from native assembly output")
        result["artifact"] = {**artifact, "path": str(destination), "native_staged_path": str(staged)}
        saved = read_assembly_state(destination)
        result["artifact"]["geometry"] = saved["geometry"]
        result["saved_effects"] = verify_effects(recipe, baseline, saved)
        if result["saved_effects"]["status"] == "effect_unverified":
            raise _AssemblyEffectUnverified(result["saved_effects"]["error"])
        if result["saved_effects"]["status"] != "passed":
            raise native.NativeCliError("Native saved assembly did not match all requested effects")
        saved_target = {key: value for key, value in target.items() if key not in _PROFILE_FIELDS}
        argv = native.build_export_args(saved_target, destination, reopened, {}, datadir)
        result["readback"]["execution"] = native._execute(argv, run_dir, "reopen", timeout)
        if result["readback"]["execution"]["status"] != "completed":
            result["readback"]["status"] = "failed"
            raise native.NativeCliError("Native assembly reopen failed")
        result["readback"]["artifact"] = native._archive_evidence(reopened)
        after = read_assembly_state(reopened)
        result["readback"]["artifact"]["geometry"] = after["geometry"]
        result["readback"]["comparison"] = _geometry_check(saved["geometry"], after["geometry"])
        result["readback"]["effects"] = verify_effects(recipe, baseline, after)
        if result["readback"]["effects"]["status"] == "effect_unverified":
            result["readback"]["status"] = "effect_unverified"
            raise _AssemblyEffectUnverified(result["readback"]["effects"]["error"])
        if (result["readback"]["comparison"]["status"] != "passed"
                or result["readback"]["effects"]["status"] != "passed"):
            result["readback"]["status"] = "failed"
            raise native.NativeCliError("Native reopen changed requested assembly effects")
        result["readback"]["status"] = "verified"
        result["status"] = "verified"
        result["requested_effects_verified"] = True
        result["object_mapping"] = result["readback"]["effects"]["object_mapping"]
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result["status"] = "effect_unverified" if isinstance(error, _AssemblyEffectUnverified) else "failed"
        result["error"] = str(error)
    finally:
        try:
            result["inputs_unchanged"] = all(Path(path).is_file() and native._sha256(Path(path)) == sha for path, sha in tracked.items())
        except OSError:
            result["inputs_unchanged"] = False
        if not result["inputs_unchanged"]:
            result["status"] = "failed"
            result["requested_effects_verified"] = False
            result["error"] = "A source mesh, selected profile or native executable changed during execution"
            result["recipe"].pop("output_binding", None)
        if result["status"] == "verified":
            bound_recipe = {**recipe, "target": result["target"],
                            "native_profiles": {key: list(target.get(key, [])) for key in ("native_settings", "native_filaments")},
                            "output_binding": {"path": str(destination), "sha256": result["artifact"]["sha256"]}}
            bound_path = run_dir / "recipe.json"
            _write_json(bound_path, bound_recipe)
            result["recipe"] = {"path": str(bound_path), "sha256": native._sha256(bound_path),
                                "schema": RECIPE_SCHEMA, "output_binding": bound_recipe["output_binding"]}
        _write_json(run_dir / "receipt.json", result)
    return result


_EDIT_FIELDS = {
    "add_object": ({"plate_id", "object"}, set()),
    "remove_object": ({"object_id"}, set()),
    "clone_object": ({"object_id", "new_id"}, {"plate_id", "translation_mm"}),
    "move_object": ({"object_id", "translation_mm"}, set()),
    "translate_object": ({"object_id", "delta_mm"}, set()),
    "assign_filament": ({"object_id", "filament_id"}, set()),
    "configure_object": ({"object_id", "settings"}, {"replace"}),
    "set_height_ranges": ({"object_id", "height_ranges"}, set()),
    "set_group": ({"object_id", "group_id"}, set()),
    "set_subtype": ({"object_id", "subtype"}, set()),
    "move_to_plate": ({"object_id", "plate_id"}, set()),
    "create_plate": ({"plate"}, set()),
    "delete_plate": ({"plate_id"}, set()),
    "rename_plate": ({"plate_id", "name"}, set()),
    "reorder_plates": ({"plate_ids"}, set()),
    "reorder_objects": ({"plate_id", "object_ids"}, set()),
    "replace_source": ({"object_id", "source"}, set()),
}
RECIPE_EDIT_OPERATIONS = tuple(_EDIT_FIELDS)


def apply_recipe_edits(recipe, edits):
    """Edit a deep-copied recipe; geometry remains entirely native-owned."""
    if not isinstance(edits, list) or not edits:
        raise native.NativeCliError("edits must be a nonempty list")
    plates = copy.deepcopy(recipe["plates"])

    def plate_by_id(pid):
        matches = [plate for plate in plates if plate["id"] == pid]
        if len(matches) != 1:
            raise native.NativeCliError("Unknown or ambiguous recipe plate ID")
        return matches[0]

    def object_by_id(oid):
        matches = [(plate, obj) for plate in plates for obj in plate["objects"] if obj["id"] == oid]
        if len(matches) != 1:
            raise native.NativeCliError("Unknown or ambiguous recipe object ID")
        return matches[0]

    def reordered(rows, ids):
        if not isinstance(ids, list) or len(ids) != len(rows) or set(ids) != {row["id"] for row in rows}:
            raise native.NativeCliError("Reordering must list every existing ID exactly once")
        return [next(row for row in rows if row["id"] == oid) for oid in ids]

    for edit in edits:
        if not isinstance(edit, dict) or not isinstance(edit.get("op"), str) or edit["op"] not in _EDIT_FIELDS:
            raise native.NativeCliError("Unknown recipe edit operation")
        op = edit["op"]
        required, optional = _EDIT_FIELDS[op]
        fields = set(edit) - {"op"}
        if not required <= fields or fields - required - optional:
            raise native.NativeCliError("Missing or unsupported fields for recipe edit: " + op)
        if op == "add_object":
            if not isinstance(edit["object"], dict) or "id" not in edit["object"]:
                raise native.NativeCliError("Added objects require an explicit stable id")
            plate_by_id(edit["plate_id"])["objects"].append(copy.deepcopy(edit["object"]))
        elif op == "create_plate":
            new_plate = copy.deepcopy(edit["plate"])
            if not isinstance(new_plate, dict) or "id" not in new_plate or set(new_plate) - _PLATE_KEYS:
                raise native.NativeCliError("Created plates require an explicit id and known plate fields")
            new_plate.setdefault("name", new_plate["id"])
            new_plate.setdefault("objects", [])
            plates.append(new_plate)
        elif op == "delete_plate":
            plates.remove(plate_by_id(edit["plate_id"]))
        elif op == "rename_plate":
            plate_by_id(edit["plate_id"])["name"] = edit["name"]
        elif op == "reorder_plates":
            plates = reordered(plates, edit["plate_ids"])
        elif op == "reorder_objects":
            plate = plate_by_id(edit["plate_id"])
            plate["objects"] = reordered(plate["objects"], edit["object_ids"])
        else:
            plate, obj = object_by_id(edit["object_id"])
            if op == "remove_object":
                plate["objects"].remove(obj)
            elif op == "clone_object":
                cloned = copy.deepcopy(obj)
                cloned["id"] = edit["new_id"]
                if "translation_mm" in edit:
                    cloned["translation_mm"] = edit["translation_mm"]
                plate_by_id(edit.get("plate_id", plate["id"]))["objects"].append(cloned)
            elif op == "move_to_plate":
                destination = plate_by_id(edit["plate_id"])
                plate["objects"].remove(obj)
                destination["objects"].append(obj)
            elif op == "move_object":
                obj["translation_mm"] = edit["translation_mm"]
            elif op == "translate_object":
                delta = edit["delta_mm"]
                if not isinstance(delta, (list, tuple)) or len(delta) != 3:
                    raise native.NativeCliError("delta_mm must contain three numbers")
                obj["translation_mm"] = [a + native._number(b, "delta_mm") for a, b in zip(obj["translation_mm"], delta)]
            elif op == "assign_filament":
                obj["filament_id"] = edit["filament_id"]
            elif op == "configure_object":
                if "replace" in edit and type(edit["replace"]) is not bool:
                    raise native.NativeCliError("replace must be a boolean")
                obj["settings"] = {**({} if edit.get("replace", False) else obj["settings"]), **_settings(edit["settings"])}
            elif op == "set_height_ranges":
                obj["height_ranges"] = edit["height_ranges"]
            elif op == "set_group":
                obj["group_id"] = edit["group_id"]
            elif op == "set_subtype":
                obj["subtype"] = edit["subtype"]
            elif op == "replace_source":
                obj["source"] = edit["source"]
                obj.pop("source_sha256", None)
    result = normalize_recipe(plates)
    if result["plates"] == recipe["plates"]:
        raise native.NativeCliError("Recipe edit batch has no resulting change")
    return result


def _load_owned_recipe(target, recipe_path, workspace, profile_override):
    root = Path(workspace).expanduser().resolve()
    path = Path(recipe_path).expanduser().resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise native.NativeCliError("Recipe must be a retained task-owned recipe file")
    recipe = json.loads(path.read_text(encoding="utf-8"))
    if recipe.get("schema") != RECIPE_SCHEMA or recipe.get("scope") != "new_project_from_meshes":
        raise native.NativeCliError("This project was not created by the native assembly recipe adapter")
    prior_path = path.parent / "receipt.json"
    if not prior_path.is_file():
        raise native.NativeCliError("Retained native assembly proof is missing")
    prior = json.loads(prior_path.read_text(encoding="utf-8"))
    if (prior.get("status") != "verified" or prior.get("requested_effects_verified") is not True
            or prior.get("method") != "native_assembly_project_copy"
            or prior.get("recipe", {}).get("sha256") != native._sha256(path)
            or Path(prior.get("recipe", {}).get("path", "")).resolve() != path):
        raise native.NativeCliError("Recipe does not match its retained successful native proof")
    for key in ("id", "version"):
        if recipe.get("target", {}).get(key) != target.get(key) or not target.get(key):
            raise native.NativeCliError("Recipe belongs to a different exact slicer installation/version")
    binding = recipe.get("output_binding", {})
    saved = Path(binding.get("path", "")).expanduser().resolve()
    if (not saved.is_relative_to(root) or saved.suffix.lower() != ".3mf" or not saved.is_file()
            or native._sha256(saved) != binding.get("sha256")
            or prior.get("artifact", {}).get("sha256") != binding.get("sha256")
            or Path(prior.get("artifact", {}).get("path", "")).resolve() != saved):
        raise native.NativeCliError("Bound saved project changed or is not the verified recipe output")
    native_profiles = recipe.get("native_profiles")
    if native_profiles is None:
        # Initial v1 recipes predate this field. Recover ONLY the actual retained
        # native command's list arguments; no profile lookup/default is invented.
        argv = prior.get("execution", {}).get("argv", [])
        native_profiles = {}
        for field, flag in (("native_settings", "--load-settings"), ("native_filaments", "--load-filaments")):
            if argv.count(flag) != 1 or argv.index(flag) + 1 >= len(argv):
                raise native.NativeCliError("Retained recipe has no unambiguous native profile arguments")
            native_profiles[field] = argv[argv.index(flag) + 1].split(";")
    rebuilt_target = dict(target)
    if not profile_override:
        rebuilt_target = {key: value for key, value in target.items() if key not in _PROFILE_FIELDS}
        rebuilt_target.update(copy.deepcopy(native_profiles))
    tracked = {Path(item["path"]).resolve(): item["sha256"] for item in prior.get("inputs", [])}
    required = [Path(target["path"]).resolve()]
    if not profile_override:
        required += [Path(value).resolve() for field in ("native_settings", "native_filaments")
                     for value in native_profiles.get(field, [])]
    if any(path not in tracked or not path.is_file() or native._sha256(path) != tracked[path] for path in required):
        raise native.NativeCliError("A retained native executable/profile changed; select an explicit current profile or create a fresh recipe")
    return recipe, prior, rebuilt_target, path, saved


def edit_recipe_copy(target, recipe_path, output, workspace, edits, *, timeout=120, profile_override=False):
    """Apply explicit edits to an owned recipe and rebuild a new native project.

    move_object sets the absolute native mesh translation; translate_object adds
    a delta. Source 3MF, recipe and models remain untouched. Arbitrary manually
    modified 3MF files cannot silently become recipe-owned projects.
    """
    if type(profile_override) is not bool:
        raise native.NativeCliError("profile_override must be a boolean")
    recipe, prior, native_target, source_recipe, source_project = _load_owned_recipe(target, recipe_path, workspace, profile_override)
    edited = apply_recipe_edits(recipe, edits)
    source_hash, project_hash = native._sha256(source_recipe), native._sha256(source_project)
    result = assemble_project_copy(native_target, edited["plates"], output, workspace, timeout=timeout)
    result["method"] = "native_recipe_edit_copy"
    result["assembly_receipt_path"] = result["receipt_path"]
    result["source_recipe"] = {"path": str(source_recipe), "sha256": source_hash}
    result["source_project"] = {"path": str(source_project), "sha256": project_hash}
    result["edits"] = copy.deepcopy(edits)
    result["profile_source"] = "explicit_profile_override" if profile_override else "verified_source_recipe"
    result["source_recipe_unchanged"] = source_recipe.is_file() and native._sha256(source_recipe) == source_hash
    result["source_project_unchanged"] = source_project.is_file() and native._sha256(source_project) == project_hash
    if not result["source_recipe_unchanged"] or not result["source_project_unchanged"]:
        result.update(status="failed", requested_effects_verified=False,
                      error="Source recipe or bound saved project changed during rebuild")
    result["receipt_path"] = str(Path(result["evidence_directory"]) / "edit-receipt.json")
    _write_json(Path(result["receipt_path"]), result)
    return result
