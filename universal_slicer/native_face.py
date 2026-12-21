"""Saved-copy face placement through stock OrcaSlicer's own LayOnFace action.

No hull, mesh, rotation or 3MF writer is implemented here. The original engine
chooses and rotates a face. Its existing JSON inspector supplies the candidate
planes; shared saved geometry supplies the independently read build transform.
The adapter checks the chosen normal and face centre on the bed after export
and native reopen. Point mode deliberately accepts reported face centres only,
so this adapter does not reproduce the engine's polygon containment algorithm.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from . import native_cli as native
from .geometry import inspect_3mf
from .native_exports import _prepare, _publish, _finish
from .native_inspect import _compare_mesh, _vector


SOURCE = {
    "repository": "OrcaSlicer/OrcaSlicer", "commit": "f92a7c065c5718b8ef1baac1cd704df2911238f4",
    "files": {"src/OrcaSlicer.cpp": "native ground_* dispatch",
              "src/libslic3r/PrintConfig.cpp": "registered CLI transforms",
              "src/libslic3r/LayOnFace.cpp": "native plane selection and instance rotation",
              "src/slic3r/Utils/MeshInspect.cpp": "native plane/object JSON"},
    "reuse": "Calls installed native implementations; no upstream C++ is copied or linked.",
    "license": "AGPL-3.0 native application; this adapter invokes the existing executable."}
_PROFILE_KEYS = {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}


def _unit(vector):
    vector = _vector(vector, "plane vector")
    length = math.sqrt(sum(v * v for v in vector))
    if length < 1e-12:
        raise native.NativeCliError("Face normal must be nonzero")
    return [v / length for v in vector]


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _world_normal(linear, normal):
    """Readback only: a normal transforms by the inverse transpose, not A*n."""
    if not isinstance(linear, list) or len(linear) != 3:
        raise native.NativeCliError("Saved object lacks its build transform")
    a, b, c = [_vector(row, "build transform") for row in linear]
    # Rows of the cofactor matrix = det(A) * inverse(A).transpose().
    cross = lambda x, y: [x[1]*y[2]-x[2]*y[1], x[2]*y[0]-x[0]*y[2], x[0]*y[1]-x[1]*y[0]]
    cofactors = [cross(b, c), cross(c, a), cross(a, b)]
    determinant = _dot(a, cofactors[0])
    if not math.isfinite(determinant) or abs(determinant) < 1e-12:
        raise native.NativeCliError("Saved build transform is singular")
    return _unit([_dot(row, normal) / determinant for row in cofactors])


def _mesh_object(data):
    if not isinstance(data, dict) or not isinstance(data.get("objects"), list) or len(data["objects"]) != 1:
        raise native.NativeCliError("Face placement requires one native logical object")
    obj = data["objects"][0]
    if obj.get("instance_count") != 1:
        raise native.NativeCliError("Face placement requires one native instance")
    planes = obj.get("planes")
    if not isinstance(planes, list) or not planes or obj.get("plane_count") != len(planes):
        raise native.NativeCliError("Native inspector must report all eligible face planes; no truncated or empty plane list")
    for plane in planes:
        _unit(plane.get("normal"))
        _vector(plane.get("center"), "face center")
        native._number(plane.get("area_mm2"), "face area", positive=True)
    return obj


def select_candidates(data, geometry, mode, vector=None):
    """Constrain the requested face using native measurements; do not build a hull."""
    obj = _mesh_object(data)
    planes = obj["planes"]
    if mode == "largest":
        maximum = max(p["area_mm2"] for p in planes)
        candidates = [p for p in planes if p["area_mm2"] >= maximum * .999 - .001]
        linear = geometry["objects"][0]["build_transform"]["linear_3x3"]
        scores = [-_world_normal(linear, p["normal"])[2] for p in candidates]
        best = max(scores)
        return [p for p, score in zip(candidates, scores) if score >= best - 1e-6]
    if mode == "normal":
        direction = _unit(vector)
        scores = [_dot(_unit(p["normal"]), direction) for p in planes]
        best = max(scores)
        return [p for p, score in zip(planes, scores) if score >= best - 1e-8]
    if mode == "point":
        point = _vector(vector, "point")
        candidates = [p for p in planes if max(abs(x-y) for x, y in zip(p["center"], point)) <= .001]
        if len(candidates) != 1:
            raise native.NativeCliError("Point mode requires one native-reported face center; inspect project planes first")
        return candidates
    raise native.NativeCliError("mode must be largest, normal or point")


def verify_placement(before_data, candidates, after_data, saved):
    """Verify a selected native face in independently parsed saved coordinates."""
    before, after = _mesh_object(before_data), _mesh_object(after_data)
    comparison = _compare_mesh(after_data, saved)
    transform = saved["objects"][0]["build_transform"]
    linear, translation = transform["linear_3x3"], transform["translation_mm"]
    checks = {"native_saved_bounds": comparison["status"] == "passed",
              "single_object_instance": saved["object_count"] == saved["instance_count"] == 1,
              "triangle_count": before.get("triangle_count", 0) > 0 and before["triangle_count"] == after.get("triangle_count"),
              "object_dimensions": all(math.isclose(x, y, rel_tol=1e-7, abs_tol=.001)
                  for x, y in zip(_vector(before["bbox_object"]["size"], "object size"),
                                  _vector(after["bbox_object"]["size"], "object size"))),
              "bed_z_zero": abs(saved["bbox_mm"]["min"][2]) <= .001,
              "eligible_plane_count": before["plane_count"] == after["plane_count"]}
    matches = []
    for expected in candidates:
        for plane in after["planes"]:
            if (_dot(_unit(expected["normal"]), _unit(plane["normal"])) < 1 - 1e-7
                    or not math.isclose(expected["area_mm2"], plane["area_mm2"], rel_tol=1e-5, abs_tol=.002)):
                continue
            # A native import/export may recenter local coordinates. Compare
            # centres relative to the object's local bounding-box centre.
            centers = []
            for obj, value in ((before, expected), (after, plane)):
                centers.append([value["center"][i] - (obj["bbox_object"]["min"][i] + obj["bbox_object"]["max"][i]) / 2
                                for i in range(3)])
            if any(abs(x-y) > .002 for x, y in zip(*centers)):
                continue
            normal = _world_normal(linear, plane["normal"])
            center = [_dot(row, plane["center"]) + offset for row, offset in zip(linear, translation)]
            if normal[2] <= -1 + 1e-6 and abs(center[2]) <= .02:
                matches.append({"input_plane": expected, "saved_plane": plane,
                                "normal_world": normal, "center_world_mm": center})
    checks["requested_face_down_on_bed"] = len(matches) == 1
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks,
            "matched_faces": matches, "bounds_comparison": comparison,
            "scope": "Requested native face, its saved build normal/centre, bed placement and unchanged measured object geometry.",
            "normal_tolerance": 1e-6, "bed_tolerance_mm": .001, "face_center_tolerance_mm": .02}


def place_on_face_copy(target, input_path, output_path, workspace, *, mode="largest", vector=None, timeout=120):
    """Use exact stock Orca2.5.2; return verified only after independent readback."""
    if target.get("name") != "OrcaSlicer" or target.get("version") != "2.5.2":
        raise native.NativeCliError("Face placement is source-matched only to original OrcaSlicer 2.5.2")
    if Path(input_path).suffix.lower() != ".3mf":
        raise native.NativeCliError("Face placement requires a saved 3MF; import a mesh into a project first")
    if mode not in {"largest", "normal", "point"}:
        raise native.NativeCliError("mode must be largest, normal or point")
    if mode == "largest" and vector is not None:
        raise native.NativeCliError("largest mode does not accept a vector")
    if mode != "largest":
        vector = _vector(vector, mode)
        if mode == "normal":
            _unit(vector)
    timeout = native._number(timeout, "timeout", positive=True)
    if timeout > 120:
        raise native.NativeCliError("Face placement timeout must not exceed 120 seconds per native action")
    before = inspect_3mf(input_path)
    if before["object_count"] != 1 or before["instance_count"] != 1:
        raise native.NativeCliError("Face placement currently requires one saved object and one instance")
    file_target = {k: v for k, v in target.items() if k not in _PROFILE_KEYS}
    source, destination, run, datadir, result = _prepare(file_target, input_path, output_path, workspace, ".3mf")
    executable = Path(target["path"])
    result.update(method="stock_orca_native_face_placement", scope="saved_project_copy",
        requested_effects_verified=False, profile_source="saved_project", source_contract=SOURCE,
        executable_sha256=native._sha256(executable), requested={"mode": mode, "vector": vector},
        input_geometry=before, native_receipt_path=str(run / "receipt.json"),
        limitations=["Single saved object and instance; no active GUI selection or undo state.",
            "Native convex-hull faces exclude small/smooth faces; not a print-readiness certification.",
            "Point mode accepts a reported face center only; vectors are native object coordinates.",
            "Measured bounds, counts and face orientation do not establish full metadata/topology equivalence."])
    try:
        result["mesh"] = native.inspect_native(file_target, source, run, timeout=timeout)
        result["inspection_before"] = result["mesh"]
        if result["mesh"]["status"] != "verified":
            result["error"] = "Native input plane inspection failed"
            return result
        data_before = result["mesh"]["data"]
        input_comparison = _compare_mesh(data_before, before)
        result["input_bounds_comparison"] = input_comparison
        if input_comparison["status"] != "passed":
            raise native.NativeCliError("Input native bounds do not match the saved object frame")
        candidates = select_candidates(data_before, before, mode, vector)
        result["candidate_faces"] = candidates
        staged = run / "placed.3mf"
        args = native.build_export_args(file_target, source, staged, {}, datadir)
        flag = {"largest": "--ground-largest-face", "normal": "--ground-face-normal", "point": "--ground-face-point"}[mode]
        option = [flag] if mode == "largest" else [flag, ",".join(format(x, ".15g") for x in vector)]
        args[args.index("--export-3mf"):args.index("--export-3mf")] = option
        result["execution"] = native._execute(args, run, "face-export", timeout)
        if result["execution"]["status"] != "completed":
            result["error"] = "Native face placement/export failed"
            return result
        result["native_artifact"] = native._archive_evidence(staged)
        after = inspect_3mf(staged)
        result["mesh"] = native.inspect_native(file_target, staged, run, timeout=timeout)
        if result["mesh"]["status"] != "verified":
            result["error"] = "Native output plane inspection failed"
            return result
        result["effect_verification"] = verify_placement(data_before, candidates, result["mesh"]["data"], after)
        if result["effect_verification"]["status"] != "passed":
            result.update(status="effect_unverified", error="Saved native output did not establish the requested face placement")
            return result
        reopened = run / "reopened.3mf"
        result["readback"] = {"execution": native._execute(
            native.build_export_args(file_target, staged, reopened, {}, datadir), run, "face-reopen", timeout)}
        if result["readback"]["execution"]["status"] != "completed":
            result["error"] = "Native placed-project reopen failed"
            return result
        result["readback"]["artifact"] = native._archive_evidence(reopened)
        reopened_geometry = inspect_3mf(reopened)
        result["readback"]["geometry"] = reopened_geometry
        result["inspection_exported"] = result["mesh"]
        result["mesh"] = native.inspect_native(file_target, reopened, run, timeout=timeout)
        result["readback"]["inspection"] = result["mesh"]
        if result["mesh"]["status"] != "verified":
            result["error"] = "Reopened native plane inspection failed"
            return result
        result["readback"]["effect_verification"] = verify_placement(data_before, candidates, result["mesh"]["data"], reopened_geometry)
        result["readback"]["comparison"] = native._geometry_comparison(after, reopened_geometry)
        if (result["readback"]["effect_verification"]["status"] != "passed"
                or result["readback"]["comparison"]["status"] != "passed"):
            result.update(status="effect_unverified", error="Native reopen did not preserve the requested face placement")
            return result
        result["artifact"] = {**_publish(staged, destination), "geometry": after}
        result["orientation_changed"] = before["objects"][0]["build_transform"]["linear_3x3"] != after["objects"][0]["build_transform"]["linear_3x3"]
        result.update(status="verified", requested_effects_verified=True)
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        try:
            result["executable_unchanged"] = native._sha256(executable) == result["executable_sha256"]
        except OSError:
            result["executable_unchanged"] = False
        if not result["executable_unchanged"]:
            result.update(status="failed", requested_effects_verified=False, error="Native executable changed during face placement")
        _finish(result, source, run)
        if result["status"] != "verified" and result.get("requested_effects_verified"):
            result["requested_effects_verified"] = False
            (run / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
