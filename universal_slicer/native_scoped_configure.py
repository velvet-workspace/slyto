"""Scoped saved-project edits, reusing the installed slicer's native reopen."""
from __future__ import annotations

import json
import math
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from collections import Counter

from . import native_cli as native
from .geometry import inspect_3mf
from .saved_variants import inspect_saved_variants
from .model_edit import read_assembly_state
from .native_configure import _BY_KEY, normalize_changes, setting_matches, _geometry_check

MODEL_SETTINGS = "Metadata/model_settings.config"
PROJECT_SETTINGS = "Metadata/project_settings.config"
LAYER_RANGES = "Metadata/layer_config_ranges.xml"
FILAMENT_SEQUENCE = "Metadata/filament_sequence.json"
PROFILE_FIELDS = ("native_settings", "native_filaments", "native_config", "profile_path", "selected_profile")


def _json_member(archive, name):
    if name not in archive.namelist():
        return None
    data = json.loads(archive.read(name))
    if not isinstance(data, dict):
        raise native.NativeCliError("Expected saved JSON object: " + name)
    return data


def _filament_slots(settings):
    if not isinstance(settings, dict):
        return []
    colors = settings.get("filament_colour", [])
    if not isinstance(colors, list):
        raise native.NativeCliError("Unsupported saved filament colour representation")
    types = settings.get("filament_type", [])
    presets = settings.get("filament_settings_id", [])
    return [{"id": i + 1, "colour": color,
             "type": types[i] if isinstance(types, list) and i < len(types) else None,
             "preset": presets[i] if isinstance(presets, list) and i < len(presets) else None}
            for i, color in enumerate(colors)]


# Saved values only. Bambu v02.09.02.65 PrintConfig.cpp/.hpp source review
# includes these keys; other forks may omit or encode them differently.
_MATERIAL_FIELDS = (
    "filament_map", "filament_map_2", "filament_map_mode", "filament_nozzle_map",
    "filament_colour", "filament_type", "filament_settings_id",
    "flush_volumes_matrix", "flush_multiplier", "nozzle_diameter",
    "filament_multi_colour", "filament_is_support", "filament_soluble",
    "filament_diameter", "filament_density", "filament_flow_ratio",
    "filament_max_volumetric_speed", "filament_cost",
)


def _saved_material_values(settings):
    # Do not broadcast singleton vectors or substitute code defaults: the
    # native preset bundle can expand variants during effective-value resolution.
    settings = settings or {}
    return {key: {"present": key in settings,
                  "value": settings.get(key),
                  "stored_length": len(settings[key]) if isinstance(settings.get(key), list) else None,
                  "provenance": PROJECT_SETTINGS if key in settings else "absent",
                  "effective_value_status": "not_resolved"}
            for key in _MATERIAL_FIELDS}


def inspect_materials(source, include_variant_settings=False):
    """Read actual saved project material slots, assignment and raw paint presence.
    Triangle attributes are counted, never decoded as physical filament IDs.
    """
    source = Path(source).expanduser().resolve()
    state = read_assembly_state(source)
    before = state["geometry"]["sha256"]
    with zipfile.ZipFile(source) as archive:
        settings = _json_member(archive, PROJECT_SETTINGS)
        slots = _filament_slots(settings)
        root = ET.fromstring(archive.read(MODEL_SETTINGS))
        objects = []
        for obj in root.findall("object"):
            parts = []
            for part in obj.findall("part"):
                md = _metadata(part)
                parts.append({"part_id": part.get("id"), "subtype": part.get("subtype"),
                              "name": md.get("name"), "extruder": md.get("extruder")})
            md = _metadata(obj)
            objects.append({"object_id": obj.get("id"), "name": md.get("name"),
                            "extruder": md.get("extruder"), "parts": parts})
        paint = []
        for name in archive.namelist():
            if not name.lower().endswith(".model"):
                continue
            with archive.open(name) as model:
                stack = []
                counts = {}
                for event, elem in ET.iterparse(model, events=("start", "end")):
                    tag = elem.tag.rsplit("}", 1)[-1]
                    if event == "start" and tag == "object":
                        stack.append(elem.get("id"))
                    elif event == "end" and tag == "triangle" and stack:
                        row = counts.setdefault(stack[-1], {"triangles": 0, "attributes": Counter()})
                        row["triangles"] += 1
                        for attr, value in elem.attrib.items():
                            key = attr.rsplit("}", 1)[-1]
                            if value and ("paint" in key.lower() or key.lower() == "mmu_segmentation"):
                                row["attributes"][key] += 1
                    elif event == "end" and tag == "object":
                        stack.pop()
                    if event == "end":
                        elem.clear()
                paint.extend({"model_part": name, "object_id": oid,
                              "triangles": row["triangles"], "paint_attribute_faces": dict(row["attributes"])}
                             for oid, row in counts.items())
        flush = settings.get("flush_volumes_matrix") if settings else None
        sequence = _json_member(archive, FILAMENT_SEQUENCE)
    if native._sha256(source) != before:
        raise native.NativeCliError("Input changed while reading material metadata")
    result = {"status": "ok", "method": "saved_3mf_material_readback", "scope": "project_file",
            "source_sha256": before, "slots": slots, "objects": objects,
            "plates": state["plates"], "paint_resources": sorted(paint, key=lambda row: (row["model_part"], str(row["object_id"]))),
            "flush_matrix_entries": len(flush) if isinstance(flush, list) else None,
            "flushing": _flush_layout(settings, slots),
            "filament_sequence_present": sequence is not None,
            "saved_material_values": _saved_material_values(settings),
            "saved_filament_sequence": sequence,
            "limitations": ["Saved metadata only; no unsaved GUI state, live AMS state or printer operation.",
                            "Raw paint-attribute face counts are not decoded subdivision leaves or filament states.",
                            "An absent extruder value can mean inheritance; no effective material is guessed."]}
    if include_variant_settings:
        result["saved_variant_settings"] = inspect_saved_variants(settings)
    return result


def _metadata(node):
    result = {}
    for child in node.findall("metadata"):
        key = child.get("key")
        if key is None:
            continue
        if not key or key in result:
            raise native.NativeCliError("Duplicate or empty native setting key")
        result[key] = child.get("value", "")
    return result


def _set(node, key, value):
    matches = [x for x in node.findall("metadata") if x.get("key") == key]
    if len(matches) > 1:
        raise native.NativeCliError("Duplicate native setting: " + key)
    if value is None:
        for item in matches:
            node.remove(item)
    elif matches:
        matches[0].set("value", value)
    else:
        ET.SubElement(node, "metadata", {"key": key, "value": value})


def _ranges(values):
    if not isinstance(values, list):
        raise native.NativeCliError("height_ranges must be an array")
    result = []
    for item in values:
        if not isinstance(item, dict) or set(item) != {"min_z", "max_z", "settings"}:
            raise native.NativeCliError("Each height range requires min_z, max_z and settings")
        a, b = item["min_z"], item["max_z"]
        if type(a) not in (int, float) or type(b) not in (int, float) or not math.isfinite(a) or not math.isfinite(b) or not 0 <= a < b:
            raise native.NativeCliError("Invalid height range")
        specs = normalize_changes(item["settings"], "orca", scope="layer")
        result.append({"min_z": float(a), "max_z": float(b),
                       "settings": {k: v["serialized_value"] for k, v in specs.items()}})
    result.sort(key=lambda x: x["min_z"])
    if any(a["max_z"] > b["min_z"] for a, b in zip(result, result[1:])):
        raise native.NativeCliError("Overlapping height ranges")
    return result


def _row_map(state):
    rows = {}
    for row in state["objects"]:
        key = (str(row["object_id"]), str(row["instance_id"]))
        if key in rows:
            raise native.NativeCliError("Duplicate saved object instance")
        rows[key] = row
    return rows


def _structural(root):
    # Keyless mesh statistics must not be discarded. Attribute order is irrelevant.
    return {obj.get("id"): {
        "object": sorted([dict(c.attrib) for c in obj.findall("metadata") if c.get("key") is None],
                         key=lambda x: json.dumps(x, sort_keys=True)),
        "parts": {p.get("id"): sorted([dict(c.attrib) for c in p.findall("metadata") if c.get("key") is None],
                                     key=lambda x: json.dumps(x, sort_keys=True)) for p in obj.findall("part")}}
        for obj in root.findall("object")}


def _project_diff(source, destination):
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(destination) as b:
        result = {}
        for name in (PROJECT_SETTINGS, FILAMENT_SEQUENCE):
            x, y = _json_member(a, name), _json_member(b, name)
            if x is None and y is None:
                result[name] = {"status": "absent_in_both"}
                continue
            if x is None or y is None:
                result[name] = {"status": "normalized", "before_present": x is not None, "after_present": y is not None}
                continue
            changed = sorted(k for k in x.keys() & y.keys() if x[k] != y[k])
            missing, added = sorted(x.keys() - y.keys()), sorted(y.keys() - x.keys())
            result[name] = {"status": "normalized" if changed or missing or added else "preserved",
                            "changed_count": len(changed), "missing_count": len(missing), "added_count": len(added),
                            "changed_sample": changed[:20], "missing_sample": missing[:20], "added_sample": added[:20]}
        return {"status": "normalized" if any(v["status"] == "normalized" for v in result.values()) else "preserved",
                "members": result}


# Preserve the staged archive: native serializers can accumulate source matrices
# on every export even when component and mesh geometry is unchanged.
_MODIFIER_TARGETS = {("Bambu Studio", "02.09.02.65"),
                     ("OrcaSlicer", "2.5.2"), ("Snapmaker Orca", "2.4.2")}


def _model_signature(path):
    with zipfile.ZipFile(path) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise native.NativeCliError("Duplicate modifier archive members")
        return {name: (root.attrib.get("unit", "millimeter"),
                       tuple(ET.canonicalize(ET.tostring(e, encoding="unicode"), strip_text=True)
                             for e in root if e.tag.rsplit("}", 1)[-1] in ("resources", "build")))
                for name in z.namelist() if name.lower().endswith(".model")
                for root in [ET.fromstring(z.read(name))]}


def _scoped_snapshot(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read(MODEL_SETTINGS))
    rows = {}
    for obj in root.findall("object"):
        for part in [obj] + obj.findall("part"):
            key = (obj.get("id"), None if part is obj else part.get("id"))
            if key in rows:
                raise native.NativeCliError("Ambiguous modifier metadata identity")
            rows[key] = (dict(part.attrib), _metadata(part))
    return rows, _structural(root)


def _component_translations(path):
    # Only direct, uniquely addressed, translation-only components have a
    # demonstrated source-matrix accumulation rule in these native versions.
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("3D/3dmodel.model"))
    rows = {}
    for obj in root.findall("./{*}resources/{*}object"):
        for part in obj.findall("./{*}components/{*}component"):
            key = (obj.get("id"), part.get("objectid"))
            raw = part.get("transform", "1 0 0 0 1 0 0 0 1 0 0 0")
            values = list(map(float, raw.split()))
            delta = (values[9:] if len(values) == 12 and
                     values[:9] == [1,0,0,0,1,0,0,0,1] and
                     all(math.isfinite(v) for v in values) else None)
            rows[key] = delta if key not in rows else None
    return rows


def _known_matrix_normalization(old, new, delta, passes):
    if delta is None:
        return False
    a, b = (list(map(float, m.split())) for m in (old, new))
    identity = [1,0,0,0,1,0,0,0,1]
    linear = (0,1,2,4,5,6,8,9,10)
    if not all(len(m) == 16 and all(math.isfinite(v) for v in m) and
               m[12:] == [0,0,0,1] and [m[i] for i in linear] == identity
               for m in (a,b)):
        return False
    return all(math.isclose(b[i], a[i] + passes*d, rel_tol=1e-9, abs_tol=1e-7)
               for i,d in zip((3,7,11),delta))


def _verify_modifier_roundtrip(source, staged, control, edited, *, passes=1):
    # The no-op control must exhibit exactly the same native normalization.
    # Never waive actual component, mesh, paint, identity or requested-value drift.
    signature = _model_signature(source)
    if not signature or any(_model_signature(p) != signature for p in (staged, control, edited)):
        raise native.NativeCliError("Modifier native geometry or component identity changed")
    original, structure = _scoped_snapshot(source)
    wanted, wanted_structure = _scoped_snapshot(staged)
    baseline, baseline_structure = _scoped_snapshot(control)
    observed, observed_structure = _scoped_snapshot(edited)
    if not (structure == wanted_structure == baseline_structure == observed_structure):
        raise native.NativeCliError("Modifier native structural metadata changed")
    if not (original.keys() == wanted.keys() == baseline.keys() == observed.keys()):
        raise native.NativeCliError("Modifier native part identities changed")
    translations = _component_translations(source)
    for key, (attrs, old) in original.items():
        wa, new = wanted[key]
        ba, base = baseline[key]
        oa, actual = observed[key]
        if not attrs == wa == ba == oa:
            raise native.NativeCliError("Modifier native part role changed")
        for field in old.keys() | base.keys():
            if old.get(field) == base.get(field):
                continue
            if field == "matrix" and key[1] is not None and field in old and field in base:
                if _known_matrix_normalization(old[field], base[field], translations.get(key), passes):
                    continue
            if field == "extruder" and key[1] is None and field not in old and base.get(field) == "1":
                continue
            raise native.NativeCliError("Unrelated native normalization: " + field)
        expected = dict(base)
        for field in old.keys() | new.keys():
            if old.get(field) != new.get(field):
                if field in new:
                    expected[field] = new[field]
                else:
                    expected.pop(field, None)
        if expected != actual:
            raise native.NativeCliError("Modifier native overrides or unrelated metadata changed: " + str(key))
    if _project_diff(control, edited)["status"] != "preserved":
        raise native.NativeCliError("Modifier edit changed native project settings")
    a, b = read_assembly_state(control), read_assembly_state(edited)
    if a["plates"] != b["plates"] or any(
        row["height_ranges"] != _row_map(b)[key]["height_ranges"]
        for key, row in _row_map(a).items()):
        raise native.NativeCliError("Modifier edit changed native plates or height ranges")


def configure_scoped_project_copy(target, input3mf, output3mf, workspace, edits, *, timeout=120):
    if native._target_mode(target) != "orca" or Path(input3mf).suffix.lower() != ".3mf":
        raise native.NativeCliError("Scoped editing requires a saved Orca-family 3MF")
    if not isinstance(edits, list) or not edits:
        raise native.NativeCliError("objects must be a nonempty array")
    source, destination, root = native._validate_paths(target, input3mf, output3mf, workspace)
    source_hash = native._sha256(source)
    before = read_assembly_state(source)
    before_rows = _row_map(before)
    run_dir = root / "native-scoped-configurations" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    staged = run_dir / "patched.3mf"
    receipt = run_dir / "receipt.json"
    result = {"status": "failed", "method": "native_scoped_project_copy", "scope": "saved_project_copy",
              "verification_scope": "native_reopen_object_part_overrides_and_layer_ranges",
              "target": {k: target[k] for k in ("id", "name", "path", "version", "family") if k in target},
              "input": {"path": str(source), "sha256": source_hash}, "output": str(destination),
              "requested_objects": edits, "requested_effects_verified": False, "gui_session_modified": False,
              "evidence_directory": str(run_dir), "receipt_path": str(receipt),
              "limitations": ["Saved project copy only, not live GUI editing or physical printing.",
                              "Geometry checks establish bounds/counts and saved instance identity, not complete mesh equivalence."]}
    modifier_edit = False
    modifier_output_owned = False
    try:
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise native.NativeCliError("Duplicate 3MF member names")
            model = ET.fromstring(archive.read(MODEL_SETTINGS))
            structural = _structural(model)
            ranges = ET.fromstring(archive.read(LAYER_RANGES)) if LAYER_RANGES in names else ET.Element("objects")
            settings = _json_member(archive, PROJECT_SETTINGS)
            slot_count = len(_filament_slots(settings))
            nodes = {obj.get("id"): obj for obj in model.findall("object")}
            if None in nodes or len(nodes) != len(model.findall("object")):
                raise native.NativeCliError("Missing or duplicate object IDs")
            seen = set()
            for edit in edits:
                allowed = {"object_id", "changes", "clear_settings", "height_ranges", "filament_id", "parts"}
                if not isinstance(edit, dict) or set(edit) - allowed or len(edit) < 2:
                    raise native.NativeCliError("Invalid scoped object edit")
                oid = edit.get("object_id")
                if not isinstance(oid, str) or oid in seen or oid not in nodes:
                    raise native.NativeCliError("Unknown or repeated object ID")
                rows = [r for r in before["objects"] if r["object_id"] == oid]
                if not rows:
                    raise native.NativeCliError("Object lacks saved instance identity")
                seen.add(oid)
                obj = nodes[oid]
                specs = normalize_changes(edit["changes"], "orca", scope="object") if edit.get("changes") else {}
                clear = edit.get("clear_settings", [])
                if not isinstance(clear, list):
                    raise native.NativeCliError("clear_settings must be an array")
                clear_keys = []
                for key in clear:
                    if not isinstance(key, str) or key not in _BY_KEY or "object" not in _BY_KEY[key]["scopes"]:
                        raise native.NativeCliError("Unsupported object setting to clear")
                    clear_keys.append(_BY_KEY[key]["key"])
                if set(clear_keys) & specs.keys() or len(set(clear_keys)) != len(clear_keys):
                    raise native.NativeCliError("Conflicting clear/set keys")
                for key, spec in specs.items():
                    _set(obj, key, spec["serialized_value"])
                for key in clear_keys:
                    _set(obj, key, None)
                def assign(node, value):
                    if type(value) is not int or not 1 <= value <= slot_count:
                        raise native.NativeCliError("filament_id must address an existing saved slot")
                    _set(node, "extruder", str(value))
                if "filament_id" in edit:
                    assign(obj, edit["filament_id"])
                if "parts" in edit:
                    parts = {p.get("id"): p for p in obj.findall("part")}
                    visited = set()
                    if not isinstance(edit["parts"], list) or not edit["parts"]:
                        raise native.NativeCliError("parts must be a nonempty array")
                    if None in parts or "" in parts or len(parts) != len(obj.findall("part")):
                        raise native.NativeCliError("Missing or duplicate part IDs")
                    for part_edit in edit["parts"]:
                        if (not isinstance(part_edit, dict)
                                or set(part_edit) - {"part_id", "filament_id", "changes", "clear_settings"}
                                or len(part_edit) < 2):
                            raise native.NativeCliError("Invalid scoped part edit")
                        pid = part_edit.get("part_id")
                        if not isinstance(pid, str) or pid in visited or pid not in parts:
                            raise native.NativeCliError("Unknown or repeated part ID")
                        visited.add(pid)
                        part = parts[pid]
                        if "filament_id" in part_edit:
                            if part.get("subtype") != "normal_part":
                                raise native.NativeCliError("Filament assignment only applies to normal parts")
                            # The exact-version Bambu loader erases only the volume extruder
                            # when ModelObject::volumes.size() == 1 (bbs_3mf.cpp:2700).
                            if (target.get("name") == "Bambu Studio"
                                    and target.get("version") == "02.09.02.65"
                                    and len(parts) == 1):
                                raise native.NativeCliError(
                                    "Bambu Studio 02.09.02.65 removes single-volume filament overrides on load; "
                                    "use object-level filament_id instead")
                            assign(part, part_edit["filament_id"])
                        if "changes" in part_edit or "clear_settings" in part_edit:
                            if part.get("subtype") == "modifier_part":
                                if (target.get("name"), target.get("version")) not in _MODIFIER_TARGETS:
                                    raise native.NativeCliError("modifier reopen preservation is not verified for this target")
                                modifier_edit = True
                            elif part.get("subtype") != "normal_part":
                                raise native.NativeCliError("Region overrides require a normal or modifier part")
                            specs = (normalize_changes(part_edit["changes"], "orca", scope="volume")
                                     if "changes" in part_edit else {})
                            clear = part_edit.get("clear_settings", [])
                            if not isinstance(clear, list) or ("clear_settings" in part_edit and not clear):
                                raise native.NativeCliError("Part clear_settings must be a nonempty array")
                            keys = []
                            for key in clear:
                                if not isinstance(key, str) or key not in _BY_KEY or "volume" not in _BY_KEY[key]["scopes"]:
                                    raise native.NativeCliError("Unsupported volume setting to clear")
                                keys.append(_BY_KEY[key]["key"])
                            if set(keys) & specs.keys() or len(set(keys)) != len(keys):
                                raise native.NativeCliError("Conflicting clear/set keys")
                            for key, spec in specs.items():
                                _set(part, key, spec["serialized_value"])
                            for key in keys:
                                _set(part, key, None)
                if "height_ranges" in edit:
                    if len(rows) != 1:
                        raise native.NativeCliError("Height ranges require one unambiguous saved object")
                    range_id = str(int(rows[0]["index"]) + 1)
                    existing = [n for n in ranges.findall("object") if n.get("id") == range_id]
                    if len(existing) > 1:
                        raise native.NativeCliError("Duplicate height-range identity")
                    for node in existing:
                        ranges.remove(node)
                    values = _ranges(edit["height_ranges"])
                    if values:
                        node = ET.SubElement(ranges, "object", {"id": range_id})
                        for item in values:
                            rn = ET.SubElement(node, "range", {k: format(item[k], ".15g") for k in ("min_z", "max_z")})
                            for key, value in item["settings"].items():
                                ET.SubElement(rn, "option", {"opt_key": key}).text = value
            members = {MODEL_SETTINGS: ET.tostring(model, encoding="utf-8", xml_declaration=True)}
            if (not modifier_edit and LAYER_RANGES in names) or any("height_ranges" in e for e in edits):
                members[LAYER_RANGES] = ET.tostring(ranges, encoding="utf-8", xml_declaration=True)
            with zipfile.ZipFile(staged, "x") as output:
                output.comment = archive.comment
                for info in archive.infolist():
                    output.writestr(info, members.pop(info.filename) if info.filename in members else archive.read(info))
                for name, data in members.items():
                    output.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)
        expected = read_assembly_state(staged)
        native_target = {k: v for k, v in target.items() if k not in PROFILE_FIELDS}
        if modifier_edit:
            # Modifier-only requests keep all source geometry and metadata bytes
            # other than the explicitly patched model settings. Native exports
            # are evidence, never the delivered archive.
            if any(set(e) != {"object_id", "parts"} or any(
                    "filament_id" in p for p in e["parts"]) for e in edits):
                raise native.NativeCliError("Modifier overrides cannot be combined with other scoped operations")
            control = run_dir / "control.3mf"
            candidate = run_dir / "native-edited.3mf"
            staged_hash = native._sha256(staged)
            baseline = native.run_native(native_target, source, control, {}, root, timeout=timeout, geometry_reader=inspect_3mf)
            result["native_control"] = baseline
            if baseline.get("status") != "verified":
                raise native.NativeCliError("Modifier native no-op control failed")
            copy = native.run_native(native_target, staged, candidate, {}, root, timeout=timeout, geometry_reader=inspect_3mf)
            result["native_copy"] = copy
            if copy.get("status") != "verified":
                raise native.NativeCliError("Modifier native edit failed")
            _verify_modifier_roundtrip(source, staged, control, candidate)
            _verify_modifier_roundtrip(source, staged,
                Path(baseline["readback"]["artifact"]["path"]),
                Path(copy["readback"]["artifact"]["path"]), passes=2)
            result["native_control_metadata_diff"] = _project_diff(source, control)
            result["native_control_reopen_metadata_diff"] = _project_diff(source, Path(baseline["readback"]["artifact"]["path"]))
            # Check the original is unchanged before exposing the actual result.
            if native._sha256(source) != source_hash:
                raise native.NativeCliError("Input changed during operation")
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Publish exactly the bytes already successfully loaded by native CLI.
            if native._sha256(staged) != staged_hash:
                raise native.NativeCliError("Native input changed during verification")
            with destination.open("xb") as out:
                modifier_output_owned = True
                try:
                    with staged.open("rb") as incoming:
                        shutil.copyfileobj(incoming, out)
                except BaseException:
                    out.close()
                    destination.unlink()
                    modifier_output_owned = False
                    raise
            if native._sha256(destination) != staged_hash:
                result["output_integrity"] = "uncertain_do_not_use"
                raise native.NativeCliError("Published modifier archive differs from native input")
            result["native_reopen_scope"] = "byte_identical_published_copy_of_native_loaded_input"
            result["verification_scope"] = "native_controlled_roundtrip_and_source_preserving_delivery"
            result["delivery_checks_scope"] = "source_and_staged_archive_identity_not_native_export"
            result["native_geometry_metadata_checks"] = "control_and_edited_first_and_second_exports"
            result["limitations"].append("Delivered model settings XML is reserialized; its formatting, comments and processing instructions are not preserved.")
            result["modifier_native_control_verified"] = True
            result["modifier_delivery"] = "source_preserving_staged_archive"
        else:
            copy = native.run_native(native_target, staged, destination, {}, root, timeout=timeout, geometry_reader=inspect_3mf)
        result["native_copy"] = copy
        if copy.get("status") != "verified":
            raise native.NativeCliError("Original slicer did not verify the saved copy")
        after = read_assembly_state(destination)
        result["geometry_check"] = _geometry_check(before["geometry"], after["geometry"])
        if result["geometry_check"]["status"] != "passed":
            raise native.NativeCliError("Saved geometry bounds/counts changed")
        expected_rows, actual_rows = _row_map(expected), _row_map(after)
        if expected_rows.keys() != actual_rows.keys() or before_rows.keys() != actual_rows.keys():
            raise native.NativeCliError("Saved object/instance identities changed")
        for key, row in expected_rows.items():
            actual = actual_rows[key]
            if row["native_metadata"] != actual["native_metadata"]:
                raise native.NativeCliError("Object/part metadata differs after native reopen: " + str(key))
            if row["height_ranges"] != actual["height_ranges"]:
                raise native.NativeCliError("Height ranges differ after native reopen: " + str(key))
        if before["plates"] != after["plates"]:
            raise native.NativeCliError("Native reopen changed plate metadata or membership")
        with zipfile.ZipFile(destination) as archive:
            structural_after = _structural(ET.fromstring(archive.read(MODEL_SETTINGS)))
        if structural != structural_after:
            raise native.NativeCliError("Native reopen changed keyless structural metadata")
        if native._sha256(source) != source_hash:
            raise native.NativeCliError("Input changed during operation")
        diff = _project_diff(source, destination)
        if diff["status"] == "normalized":
            result["limitations"].append("Native engine normalized project-wide settings; review project_metadata_diff.")
        result.update(status="verified", requested_effects_verified=True, native_reopen_verified=True,
                      source_unchanged=True, artifact=(native._archive_evidence(destination) if modifier_edit else copy["artifact"]), preserved_plate_layout=True,
                      preserved_unmodified_object_settings=True, preserved_unmodified_height_ranges=True,
                      preserved_keyless_object_metadata=True, project_metadata_diff=diff,
                      verified_objects={str(key): row["native_metadata"] for key, row in actual_rows.items()})
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        result["error"] = str(error)
        if destination.exists() and (not modifier_edit or modifier_output_owned):
            result["partial_output"] = {"path": str(destination), "sha256": native._sha256(destination)}
    receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def _flush_layout(settings, slots):
    """Inspect the saved matrix shape; do not infer physical nozzle identities."""
    raw = settings.get("flush_volumes_matrix") if settings else None
    n = len(slots)
    base = {"slot_count": n, "multiplier": settings.get("flush_multiplier") if settings else None,
            "nozzle_diameter": settings.get("nozzle_diameter") if settings else None,
            "prime_volume_mode": settings.get("prime_volume_mode") if settings else None,
            "blocks": []}
    if raw is None:
        return dict(base, status="absent")
    if not isinstance(raw, list) or not n or not raw or len(raw) % (n*n):
        return dict(base, status="invalid", reason="Saved matrix is not a whole number of slot_count x slot_count blocks")
    try:
        values = [float(x) for x in raw if not isinstance(x, bool)]
        if len(values) != len(raw) or any(not math.isfinite(x) or x < 0 for x in values):
            raise ValueError("Invalid volume")
    except (TypeError, ValueError, OverflowError):
        return dict(base, status="invalid", reason="Saved volumes must be finite nonnegative numbers")
    # A divisible length is not proof of the saved slot axes: Bambu can
    # retain a default matrix unrelated to the current palette cardinality.
    # A nonzero self-transition contradicts this adapter's editable layout.
    nonzero_diagonals = [
        offset // (n*n) + 1 for offset in range(0, len(values), n*n)
        if any(values[offset + i*n + i] != 0 for i in range(n))
    ]
    if nonzero_diagonals:
        return dict(base, status="ambiguous",
                    candidate_block_count=len(values)//(n*n),
                    nonzero_diagonal_blocks=nonzero_diagonals,
                    reason="Slot-sized partition has nonzero self-transitions; saved axes are unresolved",
                    interpretation="Raw values remain in saved_material_values; no addressable blocks inferred.")
    for offset in range(0, len(values), n*n):
        base["blocks"].append({"matrix_index": offset//(n*n)+1,
                               "rows_mm3": [values[i:i+n] for i in range(offset, offset+n*n, n)]})
    return dict(base, status="ok",
                interpretation="Stored block order, from-slot rows to-slot columns, before multiplier. No physical nozzle mapping inferred.")


def configure_filament_project_copy(target, input3mf, output3mf, workspace,
                                    colour_edits=None, flush_edits=None, *, timeout=120):
    """Edit the explicitly saved palette and flushing entries, using native reopen/readback."""
    if native._target_mode(target) != "orca" or Path(input3mf).suffix.lower() != ".3mf":
        raise native.NativeCliError("Saved material editing requires an Orca-family 3MF")
    colour_edits = [] if colour_edits is None else colour_edits
    flush_edits = [] if flush_edits is None else flush_edits
    if not isinstance(colour_edits, list) or not isinstance(flush_edits, list) or not (colour_edits or flush_edits):
        raise native.NativeCliError("Give at least one colour or flushing edit")
    source, destination, root = native._validate_paths(target, input3mf, output3mf, workspace)
    source_hash = native._sha256(source)
    run_dir = root / "native-filament-configurations" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    staged = run_dir / "patched.3mf"
    receipt = run_dir / "receipt.json"
    result = {"status": "failed", "method": "native_filament_project_copy", "scope": "saved_project_copy",
              "verification_scope": "native_reopen_saved_palette_and_flushing",
              "target": {k: target[k] for k in ("id", "name", "path", "version", "family") if k in target},
              "input": {"path": str(source), "sha256": source_hash}, "output": str(destination),
              "colour_edits": colour_edits, "flush_edits": flush_edits, "requested_effects_verified": False,
              "gui_session_modified": False, "evidence_directory": str(run_dir), "receipt_path": str(receipt),
              "limitations": ["Saved project copy only; no hardware or live GUI operation.",
                              "Checks saved palette, matrix values, assignments, plate membership, geometry bounds and raw paint counts; not physical purge performance."]}
    try:
        before = read_assembly_state(source)
        material_before = inspect_materials(source)
        with zipfile.ZipFile(source) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise native.NativeCliError("Duplicate archive members")
            settings = _json_member(archive, PROJECT_SETTINGS)
            if settings is None:
                raise native.NativeCliError("No saved project settings")
            slots = _filament_slots(settings)
            n = len(slots)
            if not n:
                raise native.NativeCliError("No saved palette slots")
            mixed = settings.get("filament_mixed_components")
            if mixed is not None and (not isinstance(mixed, list) or len(mixed) != n):
                raise native.NativeCliError("Unrecognized saved mixed-filament slot layout")
            def slot(value):
                if type(value) is not int or not 1 <= value <= n:
                    raise native.NativeCliError("Slot must be a 1-based existing palette slot")
                if mixed is not None and mixed[value-1] not in ("", None, [], "0", 0):
                    raise native.NativeCliError("Mixed filament colour/flush is derived; edit its components instead")
                return value-1
            expected = dict(settings)
            changed_keys = set()
            if colour_edits:
                palette = list(settings["filament_colour"])
                seen = set()
                for item in colour_edits:
                    if not isinstance(item, dict) or set(item) != {"filament_id", "colour"}:
                        raise native.NativeCliError("Colour edit requires filament_id and colour")
                    index = slot(item["filament_id"])
                    value = item["colour"]
                    if index in seen or not isinstance(value, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", value) is None:
                        raise native.NativeCliError("Repeated slot or invalid #RRGGBB colour")
                    seen.add(index)
                    palette[index] = value.upper()
                expected["filament_colour"] = palette
                changed_keys.add("filament_colour")
                result["limitations"].append("Palette edits do not automatically recalculate flushing; supply explicit flush edits or recalculate in the slicer.")
            if flush_edits:
                layout = _flush_layout(settings, slots)
                if layout["status"] != "ok":
                    raise native.NativeCliError("No recognized saved flushing matrix")
                values = list(settings["flush_volumes_matrix"])
                seen = set()
                for item in flush_edits:
                    if not isinstance(item, dict) or set(item) != {"matrix_index", "from_slot", "to_slot", "volume_mm3"}:
                        raise native.NativeCliError("Flush edit requires matrix_index, from_slot, to_slot and volume_mm3")
                    block, a, b = item["matrix_index"], slot(item["from_slot"]), slot(item["to_slot"])
                    value = item["volume_mm3"]
                    if type(block) is not int or not 1 <= block <= len(layout["blocks"]):
                        raise native.NativeCliError("matrix_index must address an existing saved block")
                    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (a == b and value != 0):
                        raise native.NativeCliError("Flushing volume must be finite, nonnegative and zero on the diagonal")
                    index = (block-1)*n*n+a*n+b
                    if index in seen:
                        raise native.NativeCliError("Repeated flushing entry")
                    seen.add(index)
                    values[index] = format(value, ".15g") if isinstance(values[index], str) else value
                expected["flush_volumes_matrix"] = values
                changed_keys.add("flush_volumes_matrix")
            with zipfile.ZipFile(staged, "x") as out:
                out.comment = archive.comment
                for info in archive.infolist():
                    out.writestr(info, (json.dumps(expected, ensure_ascii=False)+"\n").encode("utf-8")
                                 if info.filename == PROJECT_SETTINGS else archive.read(info))
        native_target = {k:v for k,v in target.items() if k not in PROFILE_FIELDS}
        saved = native.run_native(native_target, staged, destination, {}, root, timeout=timeout, geometry_reader=inspect_3mf)
        result["native_copy"] = saved
        if saved.get("status") != "verified":
            raise native.NativeCliError("Original slicer did not verify the saved copy")
        after = read_assembly_state(destination)
        material_after = inspect_materials(destination)
        result["geometry_check"] = _geometry_check(before["geometry"], after["geometry"])
        if result["geometry_check"]["status"] != "passed":
            raise native.NativeCliError("Geometry bounds/counts changed")
        if before["plates"] != after["plates"] or _row_map(before).keys() != _row_map(after).keys():
            raise native.NativeCliError("Plate or object/instance identity changed")
        for key, row in _row_map(before).items():
            actual = _row_map(after)[key]
            if row["native_metadata"] != actual["native_metadata"] or row["height_ranges"] != actual["height_ranges"]:
                raise native.NativeCliError("Object/part metadata or height ranges changed")
        if material_before["paint_resources"] != material_after["paint_resources"]:
            raise native.NativeCliError("Raw paint attribute counts or resource identity changed")
        with zipfile.ZipFile(destination) as archive:
            actual = _json_member(archive, PROJECT_SETTINGS)
        for key in changed_keys:
            if key == "flush_volumes_matrix":
                expected_values = [float(v) for v in expected[key]]
                actual_values = [float(v) for v in actual.get(key, [])]
                if len(expected_values) != len(actual_values) or any(not math.isclose(a,b,rel_tol=1e-7,abs_tol=1e-6) for a,b in zip(expected_values,actual_values)):
                    raise native.NativeCliError("Saved flushing values did not read back")
            elif actual.get(key) != expected[key]:
                raise native.NativeCliError("Saved palette did not read back")
        material_keys = {k for k in settings.keys() | actual.keys()
                         if k.startswith(("filament_", "flush_", "prime_")) or k == "enable_prime_tower"}
        unexpected = sorted(k for k in material_keys-changed_keys if settings.get(k) != actual.get(k))
        result["unexpected_material_changes"] = unexpected
        if unexpected:
            raise native.NativeCliError("Native save changed unrelated material settings: " + ", ".join(unexpected[:15]))
        if native._sha256(source) != source_hash:
            raise native.NativeCliError("Source project changed")
        result.update(status="verified", requested_effects_verified=True, native_reopen_verified=True,
                      source_unchanged=True, artifact=saved["artifact"], preserved_plate_layout=True,
                      preserved_raw_paint_counts=True, verified_fields={key:actual[key] for key in sorted(changed_keys)},
                      project_metadata_diff=_project_diff(source,destination))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, ET.ParseError, zipfile.BadZipFile) as error:
        result["error"] = str(error)
        if destination.exists():
            result["partial_output"] = {"path": str(destination), "sha256": native._sha256(destination)}
    receipt.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
    return result
