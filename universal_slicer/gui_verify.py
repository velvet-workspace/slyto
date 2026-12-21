"""Independent saved-state checks after a native GUI save.

The interactive worker reports dispatch and file creation. This adapter reads
that exact file with the existing 3MF reader and checks explicit postconditions.
It does not infer an edit from a key press or change the retained worker receipt.
"""
from __future__ import annotations

import math
from pathlib import Path

from .geometry import inspect_3mf
from .providers import digest
from .windows_ui import _inside


SAVE_ACTIONS = {"save_as", "clone_all_save_copy", "undo_save_copy", "redo_save_copy"}
STATE_PROPERTIES = {
    "object_count": {"type": "integer", "minimum": 0},
    "instance_count": {"type": "integer", "minimum": 0},
    "dimensions_mm": {"type": "array", "items": {"type": "number", "minimum": 0},
                      "minItems": 3, "maxItems": 3},
}


def validate_expected(action, expected):
    if expected is None:
        return
    if action not in SAVE_ACTIONS:
        raise ValueError("Saved-state postconditions require a GUI action that saves a new 3MF")
    if not isinstance(expected, dict) or not expected or set(expected) - set(STATE_PROPERTIES):
        raise ValueError("Supply explicit object_count, instance_count or dimensions_mm postconditions")
    if action == "clone_all_save_copy" and "instance_count" not in expected:
        raise ValueError("Cloning requires an explicit instance_count postcondition")
    for key, value in expected.items():
        if key.endswith("_count"):
            if type(value) is not int or value < 0:
                raise ValueError("Expected model counts must be nonnegative integers")
        elif (not isinstance(value, list) or len(value) != 3 or
              any(type(v) not in {int, float} or not math.isfinite(v) or v < 0 for v in value)):
            raise ValueError("Expected dimensions must contain three finite nonnegative numbers")


def verify_saved_action(result, workspace, output, expected):
    """Keep a dispatched action unverified unless its saved output proves intent."""
    validate_expected(result.get("action"), expected)
    if expected is None or result.get("status") != "dispatched":
        return result
    result = {**result, "expected_saved_state": dict(expected), "functional_effect_verified": False}
    checks = {}
    result["saved_state_readback"] = {"checks": checks, "tolerance_mm": .001,
        "scope": "Geometry and counts in the exact new GUI-saved 3MF, not a continuously observed live scene."}
    try:
        root = Path(workspace).resolve()
        destination = _inside(output, root)
        artifact = result["action_details"]["artifact"]
        if _inside(artifact["path"], root) != destination or destination.suffix.casefold() != ".3mf":
            raise ValueError("Native GUI artifact does not match the requested task-owned 3MF")
        checks["saved_bytes_unchanged"] = digest(destination) == artifact["sha256"]
        checks["saved_size_matches"] = destination.stat().st_size == artifact["bytes"] > 0
        if not all(checks.values()):
            raise ValueError("GUI-saved bytes changed before independent readback")
        observed = inspect_3mf(destination)
        result["saved_state_readback"]["geometry"] = observed
        checks["readback_bytes_match_artifact"] = (observed["sha256"] == artifact["sha256"] and
            observed["bytes"] == artifact["bytes"] and digest(destination) == artifact["sha256"])
        for key, value in expected.items():
            checks[key] = (all(math.isclose(a, b, rel_tol=1e-7, abs_tol=.001)
                               for a, b in zip(observed[key], value))
                           if key == "dimensions_mm" else observed[key] == value)
        if result["action"] != "save_as":
            baseline_artifact = result["action_details"]["baseline_artifact"]
            baseline_path = _inside(baseline_artifact["path"], root)
            if baseline_path == destination or baseline_path.suffix.casefold() != ".3mf":
                raise ValueError("Edit verification requires a separate native before-action save")
            before = inspect_3mf(baseline_path)
            checks["baseline_bytes_match_artifact"] = (before["sha256"] == baseline_artifact["sha256"] and
                before["bytes"] == baseline_artifact["bytes"] and digest(baseline_path) == baseline_artifact["sha256"])
            result["saved_state_readback"]["before_geometry"] = before
            if result["action"] == "clone_all_save_copy":
                count = result["action_details"]["clone_count"]
                checks["clone_count_is_positive_integer"] = type(count) is int and 1 <= count <= 1000
                checks["clone_instance_delta"] = (before["instance_count"] > 0 and
                    observed["instance_count"] == before["instance_count"] * (count + 1))
            else:
                checks["requested_state_changed"] = any(
                    not all(math.isclose(a, b, rel_tol=1e-7, abs_tol=.001)
                            for a, b in zip(before[key], observed[key]))
                    if key == "dimensions_mm" else before[key] != observed[key]
                    for key in expected)
        original = result.get("binding", {}).get("input")
        if original:
            source = _inside(original["path"], root)
            checks["launch_input_unchanged"] = digest(source) == original["sha256"]
        if not all(checks.values()):
            raise ValueError("Native GUI export did not match every requested saved-state postcondition")
        result.update(status="verified", functional_effect_verified=True,
            method="native_gui_export_with_geometry_readback", scope="owned_gui_saved_project",
            artifact={**artifact, "geometry_verified": True, "geometry": observed})
        result["limitations"] = [*result.get("limitations", []),
            "Verified only the reported GUI action and explicit saved geometry/count postconditions.",
            "This check does not prove complete paint/material equivalence or a same-engine CLI reopen.",
            "Save As changes the filename of this task-owned GUI project.",
        ]
    except (OSError, ValueError, KeyError, TypeError) as error:
        result.update(status="effect_unverified", error=str(error), functional_effect_verified=False)
    return result
