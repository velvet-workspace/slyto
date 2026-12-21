"""Native mesh-only inspection and transformations, without a 3MF renderer.

The installed Orca-family CLI owns import, transforms, mesh export and readback.
Only its documented --info text is parsed here; there is no second mesh parser.
These APIs are not project, plate, paint or live-GUI state operations.
"""
from __future__ import annotations

import math
import re
import subprocess
import uuid
from pathlib import Path

from . import native_cli as native
from .native_exports import _base_args, _finish, _publish, export_stl
from .geometry import inspect_3mf


_KEYS = {"size_x", "size_y", "size_z", "min_x", "min_y", "min_z", "max_x", "max_y", "max_z",
         "volume", "number_of_facets", "number_of_parts", "manifold", "open_edges", "degenerate_facets",
         "edges_fixed", "facets_removed", "facets_reversed", "backwards_edges"}
_REQUIRED = {"size_x", "size_y", "size_z", "min_x", "min_y", "min_z", "max_x", "max_y", "max_z",
             "volume", "number_of_facets", "manifold"}
_LIMITS = ["Native --info describes non-modifier model-part meshes with volume transforms; it does not report project instance or plate world coordinates.",
           "STL retains geometry only. No project settings, colors, painting, GUI session or printer is modified."]


def parse_mesh_info(text):
    """Parse only anchored native key=value records; reject ambiguous/missing data."""
    rows, current = [], {}
    for line in text.splitlines():
        match = re.fullmatch(r"([a-z_]+)\s*=\s*(.*?)\s*", line)
        if not match or match[1] not in _KEYS:
            continue
        key, value = match.groups()
        if key == "size_x" and current:
            rows.append(current)
            current = {}
        if key in current:
            raise native.NativeCliError("Duplicate native mesh info field: " + key)
        current[key] = value
    if current:
        rows.append(current)
    if not rows:
        raise native.NativeCliError("Native CLI produced no readable mesh info")
    objects = []
    for row in rows:
        if not _REQUIRED.issubset(row) or row["manifold"] not in {"yes", "no"}:
            raise native.NativeCliError("Native mesh info is incomplete or malformed")
        numbers = {key: float(value) for key, value in row.items() if key != "manifold"}
        if not all(math.isfinite(v) for v in numbers.values()):
            raise native.NativeCliError("Native mesh info contains nonfinite values")
        dimensions = [numbers["size_" + axis] for axis in "xyz"]
        minimum = [numbers["min_" + axis] for axis in "xyz"]
        maximum = [numbers["max_" + axis] for axis in "xyz"]
        if any(d < 0 or not math.isclose(b - a, d, rel_tol=1e-5, abs_tol=1e-4)
               for a, b, d in zip(minimum, maximum, dimensions)):
            raise native.NativeCliError("Native mesh bounds and dimensions disagree")
        count_keys = set(numbers) - {"volume", *[p + a for p in ("size_", "min_", "max_") for a in "xyz"]}
        if any(numbers[k] < 0 or not numbers[k].is_integer() for k in count_keys) or numbers["number_of_facets"] == 0:
            raise native.NativeCliError("Native mesh counts must be nonnegative integers with nonzero facets")
        objects.append({"index": len(objects), "dimensions_mm": dimensions,
                        "bbox_mm": {"min": minimum, "max": maximum}, "volume_mm3": numbers["volume"],
                        "facets": int(numbers["number_of_facets"]), "manifold": row["manifold"] == "yes",
                        "native_values": {**numbers, "manifold": row["manifold"]}})
    return {"scope": "native_raw_model_part_mesh", "object_count": len(objects), "objects": objects}


def _prepare(target, source, workspace):
    if native._target_mode(target) != "orca":
        raise native.NativeCliError("Native mesh info adapter currently supports Orca-family CLI only")
    source = Path(source).expanduser().resolve()
    executable = Path(target.get("path", "")).expanduser().resolve()
    if source.suffix.lower() not in {".stl", ".obj"} or not source.is_file() or source.stat().st_size == 0:
        raise native.NativeCliError("Native mesh operations require an existing nonempty STL or OBJ")
    if not executable.is_file():
        raise native.NativeCliError("Selected installed executable is unavailable")
    native.profile_args(target)
    profiles = dict.fromkeys([*target.get("native_settings", []), *target.get("native_filaments", [])])
    run = Path(workspace).expanduser().resolve() / "native-evidence" / uuid.uuid4().hex
    datadir = run / "datadir"
    datadir.mkdir(parents=True)
    result = {"status": "failed", "scope": "mesh_file", "gui_session_modified": False, "printer_sent": False,
              "target": {k: target[k] for k in ("id", "name", "version", "family", "path") if k in target},
              "executable_sha256": native._sha256(executable),
              "input": {"path": str(source), "sha256": native._sha256(source)},
              "profile_files": [{"path": p, "sha256": native._sha256(Path(p))} for p in profiles],
              "evidence_directory": str(run), "receipt_path": str(run / "receipt.json"),
              "datadir_isolated": not native._is_qidi(target), "limitations": list(_LIMITS)}
    return source, run, datadir, result


def _read_info(target, source, run, datadir, label, timeout):
    argv = _base_args(target, datadir) + ["--arrange", "0", "--orient", "0", "--info", str(source)]
    execution = native._execute(argv, run, label, timeout)
    result = {"status": "failed", "execution": execution}
    if execution["status"] == "completed":
        try:
            text = Path(execution["stdout_path"]).read_text(encoding="utf-8", errors="replace")
            result["stdout_empty"] = not text.strip()
            result.update(status="verified", info=parse_mesh_info(text))
        except (OSError, ValueError) as error:
            result["error"] = str(error)
    return result


def _use_project_fallback(target, observed):
    identity = " ".join(str(target.get(k, "")) for k in ("id", "name", "path")).casefold()
    return ("bambu" in identity and observed.get("stdout_empty") is True
            and observed.get("execution", {}).get("exit_code") == 0)


def _converted_info(target, source, run, workspace, timeout):
    conversion = native.run_native(target, source, run / "inspection.3mf", {}, workspace,
                                   timeout=timeout, geometry_reader=inspect_3mf)
    if conversion.get("status") != "verified":
        return {"status": "failed", "execution": conversion.get("execution"), "conversion": conversion,
                "error": "Native project conversion for mesh readback failed"}
    geometry = dict(conversion["readback"]["artifact"]["geometry"])
    geometry["scope"] = "native_converted_project_world_geometry"
    return {"status": "verified", "execution": conversion["execution"], "conversion": conversion, "info": geometry}


def _conversion_scope(result):
    result["limitations"] = ["Native conversion may recenter the input mesh; coordinates describe converted project world geometry, not the original mesh-local origin.",
                              _LIMITS[1], "Volume and mesh repair health are not supplied by the existing 3MF geometry reader."]


def _finish_mesh(result, source, run):
    try:
        result["profile_files_unchanged"] = all(Path(row["path"]).is_file() and native._sha256(Path(row["path"])) == row["sha256"]
                                                for row in result["profile_files"])
        result["executable_unchanged"] = native._sha256(Path(result["target"]["path"])) == result["executable_sha256"]
    except OSError:
        result["profile_files_unchanged"] = False
        result["executable_unchanged"] = False
    if not result["profile_files_unchanged"] or not result["executable_unchanged"]:
        result.update(status="failed", error="A selected profile or native executable changed during execution")
    _finish(result, source, run)


def inspect_mesh_info(target, source, workspace, timeout=60):
    """Read native mesh dimensions, volume, facet count and limited repair stats."""
    timeout = native._number(timeout, "timeout", positive=True)
    source, run, datadir, result = _prepare(target, source, workspace)
    result["method"] = "native_cli_mesh_info"
    try:
        observed = _read_info(target, source, run, datadir, "mesh-info", timeout)
        if _use_project_fallback(target, observed):
            result["native_info_attempt"] = observed
            observed = _converted_info(target, source, run, workspace, timeout)
            result["method"] = "native_mesh_info_via_project_conversion"
            _conversion_scope(result)
        result.update(observed)
        if result["status"] != "verified":
            result["error"] = "Native mesh inspection failed"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(status="failed", error=str(error))
    finally:
        _finish_mesh(result, source, run)
    return result


def _matches(left, right):
    return (left["facets"] == right["facets"]
            and math.isclose(left["volume_mm3"], right["volume_mm3"], rel_tol=1e-4, abs_tol=1e-3)
            and all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-3)
                    for a, b in zip(left["dimensions_mm"], right["dimensions_mm"])))


def _effect_check(before, after, operations):
    scale = operations.get("scale", 1.0)
    angles = operations.get("rotate_deg", [0, 0, 0])
    volume_ok = math.isclose(after["volume_mm3"], before["volume_mm3"] * scale ** 3,
                             rel_tol=1e-4, abs_tol=1e-3)
    if not all(math.isclose(a / 90.0, round(a / 90.0), abs_tol=1e-9) for a in angles):
        return {"verified": False, "volume_scale_verified": volume_ok,
                "method": "native_report_and_roundtrip_only_for_arbitrary_rotation",
                "limitation": "No independent expected bounds for non-quarter-turn rotations; native requested argv and reimport measurements are retained."}
    dimensions = _quarter_turn_dimensions(before["dimensions_mm"], operations)
    dimensions_ok = all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-3)
                        for a, b in zip(dimensions, after["dimensions_mm"]))
    return {"verified": dimensions_ok and volume_ok, "method": "quarter_turn_dimensions_and_uniform_scale_volume",
            "expected_dimensions_mm": dimensions, "dimensions_verified": dimensions_ok,
            "volume_scale_verified": volume_ok}


def _quarter_turn_dimensions(before, operations):
    dimensions = [d * operations.get("scale", 1.0) for d in before]
    angles = operations.get("rotate_deg", [0, 0, 0])
    if not all(math.isclose(a / 90.0, round(a / 90.0), abs_tol=1e-9) for a in angles):
        return None
    for axis, angle in enumerate(angles):
        if round(angle / 90.0) % 2:
            a, b = [(1, 2), (0, 2), (0, 1)][axis]
            dimensions[a], dimensions[b] = dimensions[b], dimensions[a]
    return dimensions


def _transform_via_project(target, source, destination, operations, workspace, run, result, timeout):
    """Reuse the already-proven project route when Bambu emits no --info text."""
    result["method"] = "native_mesh_transform_via_project_conversion"
    result["verification_scope"] = "native_project_conversion_transform_and_STL_reimport"
    _conversion_scope(result)
    before = _converted_info(target, source, run, workspace, timeout)
    result["converted_input"] = before
    result["execution"] = before.get("execution")
    if before["status"] != "verified":
        raise native.NativeCliError(before["error"])
    geometry = before["info"]
    if geometry.get("object_count") != 1 or geometry.get("instance_count") != 1:
        raise native.NativeCliError("Converted mesh must contain exactly one object and one build instance")
    transformed = native.run_native(target, source, run / "transformed.3mf", operations, workspace,
                                    timeout=timeout, geometry_reader=inspect_3mf)
    result["native_project_transform"] = transformed
    result["execution"] = transformed.get("execution")
    if transformed.get("status") != "verified":
        raise native.NativeCliError("Native mesh transformation through a project copy failed")
    exported = export_stl(target, transformed["artifact"]["path"], destination, workspace,
                          timeout=timeout, geometry_reader=inspect_3mf)
    result["stl_export"] = exported
    result["execution"] = exported.get("execution")
    if exported.get("status") != "verified":
        result["readback"] = exported.get("readback", {})
        raise native.NativeCliError("Native STL export or its selected-engine readback failed")
    after = exported["readback"]["artifact"]["geometry"]
    result["readback"] = {**exported["readback"], "info": {**after, "scope": "native_converted_project_world_geometry"}}
    expected = _quarter_turn_dimensions(geometry["dimensions_mm"], operations)
    counts_ok = (after.get("object_count") == 1 and after.get("instance_count") == 1
                 and after.get("triangles") == geometry.get("triangles"))
    dimensions_ok = (all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-3)
                         for a, b in zip(expected, after["dimensions_mm"])) if expected is not None else None)
    result["effect_verification"] = {"method": "converted_project_quarter_turn_dimensions_and_triangle_count",
                                     "expected_dimensions_mm": expected, "dimensions_verified": dimensions_ok,
                                     "triangle_count_verified": counts_ok, "volume_scale_verified": None,
                                     "arbitrary_rotation_independently_verified": False,
                                     "verified": dimensions_ok is True and counts_ok}
    result["requested_effects_verified"] = result["effect_verification"]["verified"]
    if not counts_ok or dimensions_ok is False:
        raise native.NativeCliError("Converted mesh failed the requested dimensions or triangle-count invariant")
    result["artifact"] = exported["artifact"]
    result["status"] = "verified"


def transform_mesh_copy(target, source, output, operations, workspace, timeout=120):
    """Uniform scale and X/Y/Z rotations of one mesh; export/reimport native STL.

    The original/native family order is scale then X/Y/Z rotations. Arbitrary
    angles are executed, but exact independent dimension verification is limited
    to quarter turns; this limitation is explicit in the returned effect check.
    """
    timeout = native._number(timeout, "timeout", positive=True)
    if not isinstance(operations, dict) or set(operations) - {"scale", "rotate_deg"}:
        raise native.NativeCliError("Mesh operations support only uniform scale and rotate_deg[X,Y,Z]")
    operations = native._validate_operations(operations, "orca")
    destination = Path(output).expanduser().resolve()
    if destination.suffix.lower() != ".stl" or destination.exists() or not destination.is_relative_to(Path(workspace).expanduser().resolve()):
        raise native.NativeCliError("Output must be a new STL path inside the task workspace")
    source, run, datadir, result = _prepare(target, source, workspace)
    result.update(method="native_cli_mesh_transform_copy", operations=operations,
                  verification_scope="native_stl_export_and_same_engine_info_readback", requested_effects_verified=False)
    try:
        before = _read_info(target, source, run, datadir, "mesh-before", timeout)
        result["input_inspection"] = before
        result["execution"] = before["execution"]
        if _use_project_fallback(target, before):
            _transform_via_project(target, source, destination, operations, workspace, run, result, timeout)
            return result
        if before["status"] != "verified" or before["info"]["object_count"] != 1:
            raise native.NativeCliError("Mesh transform currently requires one native model object")
        folder = run / "stl"
        folder.mkdir()
        # Reuse the family transform builder; only its final output action differs.
        argv = native.build_export_args(target, source, folder, operations, datadir)
        argv[argv.index("--export-3mf")] = "--export-stls"
        argv.insert(-1, "--info")
        result["execution"] = native._execute(argv, run, "mesh-export", timeout)
        if result["execution"]["status"] != "completed":
            raise native.NativeCliError("Native mesh transform/export failed")
        info = parse_mesh_info(Path(result["execution"]["stdout_path"]).read_text(encoding="utf-8", errors="replace"))
        candidates = sorted(p for p in folder.iterdir() if p.is_file())
        result["native_artifacts"] = [{"path": str(p), "sha256": native._sha256(p), "size_bytes": p.stat().st_size} for p in candidates]
        if len(candidates) != 1 or info["object_count"] != 1:
            raise native.NativeCliError("Native export did not produce exactly one mesh and info record")
        result["export_info"] = info
        after = _read_info(target, candidates[0], run, datadir, "mesh-reimport", timeout)
        result["readback"] = after
        if after["status"] != "verified" or after["info"]["object_count"] != 1:
            raise native.NativeCliError("Selected native slicer could not read back the exported STL")
        if not _matches(info["objects"][0], after["info"]["objects"][0]):
            raise native.NativeCliError("Native exported mesh and reimported mesh statistics differ")
        effects = _effect_check(before["info"]["objects"][0], after["info"]["objects"][0], operations)
        result["effect_verification"] = effects
        result["requested_effects_verified"] = effects["verified"]
        if (effects["method"] == "quarter_turn_dimensions_and_uniform_scale_volume" and not effects["verified"]) or not effects["volume_scale_verified"]:
            raise native.NativeCliError("Native mesh output did not preserve the requested transform invariants")
        destination.parent.mkdir(parents=True, exist_ok=True)
        result["artifact"] = _publish(candidates[0], destination)
        result["status"] = "verified"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(status="failed", error=str(error))
    finally:
        _finish_mesh(result, source, run)
    return result
