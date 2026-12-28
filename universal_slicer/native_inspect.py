"""Saved-project inspection through the original Orca CLI's existing JSON reader.

This wrapper reuses native_cli.inspect_native and geometry.inspect_3mf. It does
not parse 3MF again or reproduce the native mesh/paint inspectors. The native
CLI interprets planes in object coordinates and paint in mesh-local coordinates;
these frames are returned unchanged, with a separate saved-file bounds check.
"""
from __future__ import annotations

import json
import math
import uuid
from pathlib import Path

from . import native_cli as native
from .geometry import inspect_3mf


def _vector(value, label):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise native.NativeCliError(f"Native inspection lacks {label}")
    return [native._number(item, label) for item in value]


def _compare_mesh(data, saved):
    if not isinstance(data, dict) or not isinstance(data.get("objects"), list) or not data["objects"]:
        raise native.NativeCliError("Native mesh inspection lacks its documented objects array")
    objects = data["objects"]
    for item in objects:
        if not isinstance(item, dict) or not isinstance(item.get("bbox_world"), dict):
            raise native.NativeCliError("Native mesh inspection lacks instance-0 world bounds")
        for field in ("min", "max", "size"):
            _vector(item["bbox_world"].get(field), "bbox_world." + field)
        count = item.get("instance_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise native.NativeCliError("Native mesh inspection has invalid instance_count")
    checks = {"logical_object_count": len(objects) == saved["object_count"],
              "instance_count": sum(item["instance_count"] for item in objects) == saved["instance_count"]}
    result = {"status": "partial", "checks": checks, "absolute_tolerance_mm": .001,
              "scope": "Single logical object and single instance; native bbox_world versus saved build bounds."}
    if not all(checks.values()):
        result.update(status="failed", reason="Native import changed object or instance counts")
        return result
    if saved["object_count"] != 1 or saved["instance_count"] != 1:
        result["reason"] = "Native instance-0 rows are not mapped to every saved build instance"
        return result
    native_box = objects[0]["bbox_world"]
    result["native_bbox_world_mm"] = native_box
    result["saved_bbox_mm"] = saved["bbox_mm"]
    result["dimensions"] = native._geometry_comparison(
        {"dimensions_mm": saved["dimensions_mm"]}, {"dimensions_mm": native_box["size"]})
    checks["dimensions_mm"] = result["dimensions"]["status"] == "passed"
    for field in ("min", "max"):
        checks["bbox_" + field] = all(math.isclose(a, b, rel_tol=1e-7, abs_tol=.001)
            for a, b in zip(_vector(native_box[field], "bbox_world." + field), saved["bbox_mm"][field]))
    result["status"] = "passed" if all(checks.values()) else "failed"
    if result["status"] == "failed":
        result["reason"] = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
    return result


def _paint_summary(data):
    if (not isinstance(data, dict) or data.get("frame") != "mesh_local"
            or not isinstance(data.get("objects"), list)
            or not isinstance(data.get("summary"), dict)):
        raise native.NativeCliError("Native paint inspection lacks its documented mesh-local summary")
    summary = data["summary"]
    for key in ("objects", "volumes", "volumes_with_paint", "painted_facets_total"):
        value = summary.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise native.NativeCliError("Native paint summary has invalid " + key)
    if summary["objects"] != len(data["objects"]):
        raise native.NativeCliError("Native paint summary object count is inconsistent")
    return summary


def inspect_project_native(target: dict, input_path: str | Path, workspace: str | Path,
                           *, include_paint: bool = False, timeout: float = 60) -> dict:
    """Inspect a saved 3MF using its own settings, with no session profile override.

    Stock Orca 2.5.2 is execution-proven. Other related slicers are not inferred
    to support these actions. Each action has a timeout of at most 120 seconds.
    ``verified`` requires native JSON and matching saved single-instance bounds;
    unmapped multi-instance geometry returns partial, mismatched bounds failed.
    Native paint reports are summaries, not the full OrcaMCP painting contract.
    """
    if not isinstance(include_paint, bool):
        raise native.NativeCliError("include_paint must be boolean")
    timeout = native._number(timeout, "timeout", positive=True)
    if timeout > 120:
        raise native.NativeCliError("Native inspection timeout must not exceed 120 seconds per action")
    identity = str(target.get("id", "")).lower().replace("_", "-")
    if str(target.get("name", "")).casefold() != "orcaslicer" and identity not in {"orca", "orcaslicer", "orca-slicer"}:
        raise native.NativeCliError("Native JSON mesh/paint inspection is not verified for this slicer")
    source = Path(input_path).expanduser().resolve()
    input_error = None
    try:
        saved = inspect_3mf(source)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        # geometry.inspect_3mf raises GeometryError, a ValueError, for a missing
        # or non-3MF path, and converts zipfile.BadZipFile the same way.
        input_error = error
    except Exception as error:
        # Catch a raw zipfile.BadZipFile if a reader ever surfaces it unwrapped.
        if type(error).__name__ != "BadZipFile":
            raise
        input_error = error
    if input_error is not None:
        error = input_error
        failed = {"status": "failed", "method": "stock_orca_native_json_inspection",
                  "scope": "saved_project", "profile_source": "saved_project",
                  "verification_scope": "native_structured_readback_and_saved_single_instance_bounds",
                  "target": {key: target[key] for key in ("id", "name", "path", "version", "family") if key in target},
                  "input": {"path": str(source), "sha256": None, "size_bytes": None},
                  "saved_geometry": None, "include_paint": include_paint,
                  "gui_session_modified": False, "evidence_directory": None,
                  "receipt_path": None,
                  "coordinate_frames": {"mesh_bbox_world": "native instance 0 in plate coordinates",
                      "planes": "object coordinates; plane areas include instance-0 scale",
                      "paint": "mesh_local; each volume's untransformed mesh"},
                  "limitations": ["Saved project only; no unsaved GUI state or selection.",
                      "Native planes and paint retain their reported coordinate frames.",
                      "Bounds/counts are not a manifold, repair-history or print-readiness certification.",
                      "Paint summary does not implement texture, painted-modifier, brim-ear or brush-editing contracts."],
                  "mesh": {"status": "skipped"},
                  "input_unchanged": source.is_file(),
                  "error": f"Saved project input could not be read: {source}: {error}"}
        if include_paint:
            failed["paint"] = {"status": "skipped"}
        return failed
    run_dir = Path(workspace).expanduser().resolve() / "native-inspections" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    # Loading a different printer profile can recenter a 3MF when its bed size
    # changes, even with arrange disabled. Read its saved settings instead.
    file_target = {key: value for key, value in target.items()
                   if key not in {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"}}
    result = {"status": "failed", "method": "stock_orca_native_json_inspection",
              "scope": "saved_project", "profile_source": "saved_project",
              "verification_scope": "native_structured_readback_and_saved_single_instance_bounds",
              "target": {key: target[key] for key in ("id", "name", "path", "version", "family") if key in target},
              "input": {"path": str(source), "sha256": saved["sha256"], "size_bytes": saved["bytes"]},
              "saved_geometry": saved, "include_paint": include_paint,
              "gui_session_modified": False, "evidence_directory": str(run_dir),
              "receipt_path": str(run_dir / "receipt.json"),
              "coordinate_frames": {"mesh_bbox_world": "native instance 0 in plate coordinates",
                  "planes": "object coordinates; plane areas include instance-0 scale",
                  "paint": "mesh_local; each volume's untransformed mesh"},
              "limitations": ["Saved project only; no unsaved GUI state or selection.",
                  "Native planes and paint retain their reported coordinate frames.",
                  "Bounds/counts are not a manifold, repair-history or print-readiness certification.",
                  "Paint summary does not implement texture, painted-modifier, brim-ear or brush-editing contracts."]}
    try:
        result["mesh"] = native.inspect_native(file_target, source, run_dir, timeout=timeout)
        if result["mesh"]["status"] == "verified":
            result["comparison"] = _compare_mesh(result["mesh"]["data"], saved)
            result["status"] = {"passed": "verified", "partial": "partial", "failed": "failed"}[result["comparison"]["status"]]
            if result["status"] != "verified":
                result["error"] = result["comparison"].get("reason", "Native mesh readback is incomplete")
        else:
            result["error"] = "Native mesh inspection did not return verified JSON"
        if include_paint:
            try:
                result["paint"] = native.inspect_native(file_target, source, run_dir, timeout=timeout, inspect_paint=True)
            except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
                # The mesh passed independently. A runtime failure of the optional
                # paint call cannot certify paint or invalidate that mesh evidence.
                if result["status"] == "verified" and isinstance(error, RuntimeError):
                    result.update(status="partial", error=str(error))
                    return result
                # Keep a recorded bounds mismatch and append the paint exception text.
                bounds_reason = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
                if result.get("error") == bounds_reason:
                    result.update(status="failed", error=f"{bounds_reason}; {error}")
                    return result
                raise
            if result["paint"]["status"] == "verified":
                result["paint_summary"] = _paint_summary(result["paint"]["data"])
            else:
                # Keep the earlier reason (for example the bounds mismatch) and append the paint reason.
                paint_error = "Requested native paint inspection did not return verified JSON"
                result["error"] = f"{result['error']}; {paint_error}" if result.get("error") else paint_error
                if result["status"] == "verified":
                    result["status"] = "partial"
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        try:
            result["input_unchanged"] = source.is_file() and native._sha256(source) == saved["sha256"]
        except OSError:
            result["input_unchanged"] = False
        if not result["input_unchanged"]:
            result.update(status="failed", error="Input changed during native inspection")
        (run_dir / "receipt.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
