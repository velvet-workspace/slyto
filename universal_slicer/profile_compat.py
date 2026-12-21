"""Explicit, version-scoped compatibility copies of selected native profiles.

The existing profile loader owns wrapper validation. No inheritance is resolved
here. The Snapmaker 2.4.1 process normalizer needs selected machine nozzle context
when a process file contains wipe_tower_filament; original files stay unchanged.
"""
from __future__ import annotations

import copy
import json
import math
import uuid
from pathlib import Path

from . import native_cli as native
from .profiles import _file, _write_json, load_selected_profile


_SOURCE = "https://github.com/Snapmaker/OrcaSlicer/blob/bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c/src/libslic3r/PrintConfig.cpp#L7892-L7897"


def prepare_snapmaker_cli_profile(target, profile_path, workspace, *, selected_machine):
    """Copy a selected wrapper/process only when the proven 2.4.1 bug applies.

    ``selected_machine`` is an explicit profile name, not a default. Return the
    existing wrapper path/hash shape and native target fields from the canonical
    loader. This is profile preparation, not a claim of native execution support.
    """
    identity = " ".join(str(target.get(k, "")) for k in ("id", "name", "path")).casefold()
    if ("snapmaker" not in identity or str(target.get("version")) != "2.4.1"
            or native._target_mode(target) != "orca"):
        raise native.NativeCliError("This compatibility copy is verified only for Snapmaker Orca 2.4.1")
    if not isinstance(selected_machine, str) or not selected_machine.strip():
        raise native.NativeCliError("The selected machine profile name must be explicit")
    original = Path(profile_path).expanduser().resolve()
    fields = load_selected_profile(original, target)
    if fields["selected_profile"]["machine_name"] != selected_machine:
        raise native.NativeCliError("Selected machine does not match the canonical wrapper")
    wrapper = json.loads(original.read_text(encoding="utf-8-sig"))
    files = list(dict.fromkeys([str(original), fields["native_config"],
                               *fields["native_settings"], *fields["native_filaments"]]))
    source_files = [_file(path) for path in files]
    settings = []
    for path in dict.fromkeys(fields["native_settings"]):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise native.NativeCliError("Native setting must be a JSON object")
        settings.append((path, data))
    machines = [(path, data) for path, data in settings if data.get("type") == "machine"]
    if len(machines) != 1 or machines[0][1].get("name") != selected_machine:
        raise native.NativeCliError("Compatibility copy requires the exact selected native machine")
    machine_path, machine = machines[0]
    candidates = [(path, data) for path, data in settings if data.get("type") == "process"
                  and "wipe_tower_filament" in data and "nozzle_diameter" not in data]
    provenance = {"method": "snapmaker_2_4_1_process_nozzle_context", "source": _SOURCE,
                  "selected_machine": selected_machine, "source_wrapper": _file(original),
                  "source_machine": _file(machine_path), "source_files": source_files,
                  "native_execution": "not_performed", "changes": []}
    if not candidates:
        return {"status": "not_required", "profile_path": str(original), "profile": _file(original),
                "selected_profile_fields": fields, "provenance": provenance,
                "source_profiles_unchanged": True}
    nozzle = machine.get("nozzle_diameter")
    if (not isinstance(nozzle, list) or not nozzle
            or any(isinstance(v, bool) or not isinstance(v, (str, int, float)) for v in nozzle)):
        raise native.NativeCliError("Selected machine lacks its nozzle diameter array")
    try:
        valid_nozzle = all(math.isfinite(float(v)) and float(v) > 0 for v in nozzle)
    except (ValueError, TypeError):
        valid_nozzle = False
    if not valid_nozzle:
        raise native.NativeCliError("Selected machine nozzle diameter must contain positive finite values")
    if any(data.get("inherits") for _, data in candidates) or machine.get("inherits"):
        raise native.NativeCliError("Resolve profile inheritance with the existing provider before compatibility preparation")
    directory = Path(workspace).expanduser().resolve() / "profile-compatibility" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    replacements = {}
    for index, (path, data) in enumerate(candidates):
        modified = copy.deepcopy(data)
        modified["nozzle_diameter"] = copy.deepcopy(nozzle)
        destination = directory / f"process-{index:03d}.json"
        _write_json(destination, modified)
        replacements[path] = str(destination)
        provenance["changes"].append({"source_process": _file(path), "process_copy": _file(destination),
                                      "added": {"nozzle_diameter": nozzle},
                                      "wipe_tower_filament_preserved": data["wipe_tower_filament"],
                                      "all_existing_process_values_preserved": True})
    copied = copy.deepcopy(wrapper)
    copied["native_settings"] = [replacements.get(path, path) for path in fields["native_settings"]]
    metadata = copied.setdefault("velvetos", {})
    if not isinstance(metadata, dict):
        raise native.NativeCliError("Canonical wrapper provenance must be an object")
    metadata["native_cli_compatibility"] = provenance
    destination = directory / "profile.json"
    _write_json(destination, copied)
    selected = load_selected_profile(destination, target)
    if any(native._sha256(Path(row["path"])) != row["sha256"] for row in source_files):
        raise native.NativeCliError("A source profile changed during compatibility preparation")
    result = {"status": "prepared", "profile_path": str(destination), "profile": _file(destination),
              "selected_profile_fields": selected, "provenance": provenance,
              "source_profiles_unchanged": True, "receipt_path": str(directory / "receipt.json")}
    _write_json(Path(result["receipt_path"]), result)
    return result
