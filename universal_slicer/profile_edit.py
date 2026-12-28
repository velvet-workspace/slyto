"""Edit selected resolved process profiles as task-owned native-validated copies.

Profile loading, typed setting normalization and effective native settings export
reuse the existing modules. No inheritance, slicing engine, project writer or
GUI integration is implemented here. Native export/readback owns acceptance.
"""
from __future__ import annotations

import copy
import json
import math
import uuid
from pathlib import Path

from . import native_cli as native
from . import native_configure as setting_types
from .native_exports import export_settings
from .profiles import _file, _write_json, load_selected_profile


_METADATA = {"name", "type", "from", "inherits", "version", "setting_id", "instantiation", "id",
             "base_id", "system_name", "description", "compatible_printers", "compatible_printers_condition",
             "compatible_prints", "compatible_prints_condition", "different_settings_to_system",
             "printer_model", "printer_variant", "printer_technology", "nozzle_diameter",
             "renamed_from", "alias", "aliases", "is_custom_defined"}


def _editable_key(key):
    return (isinstance(key, str) and key not in _METADATA and not key.endswith("_settings_id")
            and not key.endswith(("_compatible_printers", "_compatible_printers_condition"))
            and not key.startswith("__"))


def _context(target, profile_path):
    if native._target_mode(target) != "orca":
        raise native.NativeCliError("Native JSON process-profile editing currently supports the Orca family")
    path = Path(profile_path).expanduser().resolve()
    fields = load_selected_profile(path, target)
    wrapper = json.loads(path.read_text(encoding="utf-8-sig"))
    processes = []
    for setting in dict.fromkeys(fields["native_settings"]):
        setting_path = Path(setting).expanduser().resolve()
        document = json.loads(setting_path.read_text(encoding="utf-8-sig"))
        if isinstance(document, dict) and document.get("type") == "process":
            processes.append((setting_path, document))
    if len(processes) != 1:
        raise native.NativeCliError("Select a wrapper containing exactly one resolved native process file")
    process_path, process = processes[0]
    if process.get("inherits"):
        raise native.NativeCliError("Resolve process inheritance with the existing provider before editing")
    files = list(dict.fromkeys([str(path), fields["native_config"], *fields["native_settings"], *fields["native_filaments"]]))
    return {"path": path, "wrapper": wrapper, "fields": fields, "target": {**target, **fields},
            "process_path": process_path, "process": process, "source_files": [_file(p) for p in files],
            "candidate_keys": sorted(k for k in process if _editable_key(k))}


def _start(context, source, workspace, operation):
    source = Path(source).expanduser().resolve()
    if not source.is_file() or source.stat().st_size == 0:
        raise native.NativeCliError("Native process inspection requires an existing probe model")
    root = Path(workspace).expanduser().resolve()
    directory = root / "native-profile-edits" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    result = {"status": "failed", "method": operation, "scope": "selected_process_profile_copy",
              "gui_session_modified": False, "printer_sent": False,
              "target": {k: context["target"][k] for k in ("id", "name", "version", "family", "path") if k in context["target"]},
              "input": _file(source), "source_profile": _file(context["path"]),
              "source_process": _file(context["process_path"]), "source_files": context["source_files"],
              "process_name": context["process"].get("name"),
              "source_process_key_count": len(context["process"]),
              "excluded_metadata_keys": sorted(set(context["process"]) - set(context["candidate_keys"])),
              "evidence_directory": str(directory), "receipt_path": str(directory / "receipt.json"),
              "limitations": ["Edits apply to a new selected process wrapper; active GUI presets, original profiles and saved projects are unchanged.",
                              "Only existing resolved process keys exported by the native engine are eligible. Native parser/readback acceptance is target-version specific.",
                              "No G-code generation, printer upload or physical print occurs during settings readback."]}
    return source, root, directory, result


def _native_values(target, source, destination, workspace, timeout):
    exported = export_settings(target, source, destination, workspace, timeout=timeout)
    if exported.get("status") != "verified":
        return exported, None
    values = setting_types._read_settings(Path(exported["artifact"]["path"]), "orca")
    return exported, values


def _record_keys(result, context, values):
    keys = sorted(set(context["candidate_keys"]) & set(values))
    result.update(editable_keys=keys, setting_count=len(keys),
                  native_unrecognized_source_keys=sorted(set(context["candidate_keys"]) - set(values)),
                  source_values={k: context["process"][k] for k in keys},
                  effective_values={k: values[k] for k in keys})
    return keys


def _finish(result, context, source, directory):
    try:
        result["source_profiles_unchanged"] = all(Path(row["path"]).is_file() and native._sha256(Path(row["path"])) == row["sha256"]
                                                  for row in context["source_files"])
        result["input_unchanged"] = source.is_file() and native._sha256(source) == result["input"]["sha256"]
    except OSError:
        result["source_profiles_unchanged"] = result["input_unchanged"] = False
    if not result["source_profiles_unchanged"] or not result["input_unchanged"]:
        result.update(status="failed", requested_effects_verified=False, error="A source profile or probe model changed during native verification")
    _write_json(directory / "receipt.json", result)


def inspect_process_profile(target, profile_path, source, workspace, timeout=60):
    """List existing native process fields and their actual effective values."""
    timeout = native._number(timeout, "timeout", positive=True)
    context = _context(target, profile_path)
    source, root, directory, result = _start(context, source, workspace, "native_process_profile_inspect")
    try:
        exported, values = _native_values(context["target"], source, directory / "effective.json", root, timeout)
        result.update(settings_export=exported, execution=exported.get("execution"))
        if values is None:
            raise native.NativeCliError("Native selected-profile settings export failed")
        _record_keys(result, context, values)
        result["status"] = "verified"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result.update(status="failed", error=str(error))
    finally:
        _finish(result, context, source, directory)
    return result


def _native_literal(value, existing):
    """Preserve native JSON scalar/array representation for additional fields."""
    if isinstance(existing, list):
        if not isinstance(value, list) or not value:
            raise native.NativeCliError("A native array setting requires an explicit nonempty value array")
        exemplar = existing[0] if existing else ""
        return [_native_literal(v, exemplar) for v in value]
    if isinstance(value, (list, dict)) or value is None:
        raise native.NativeCliError("Native scalar settings accept strings, booleans or finite numbers")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            finite = math.isfinite(float(value))
        except OverflowError:
            finite = False
        if not finite:
            raise native.NativeCliError("Native setting numbers must be finite")
    if isinstance(existing, str):
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, (int, float)):
            return format(value, ".15g") + ("%" if existing.strip().endswith("%") else "")
        if isinstance(value, str):
            return value
    if isinstance(existing, (bool, int, float)) and isinstance(value, (bool, int, float, str)):
        return value
    raise native.NativeCliError("Unsupported existing native setting representation")


def _specifications(changes, context):
    if not isinstance(changes, dict) or not changes:
        raise native.NativeCliError("changes must be a nonempty object of existing native process settings")
    invalid = set(changes) - set(context["candidate_keys"])
    if invalid:
        raise native.NativeCliError("Unknown process keys or protected metadata: " + ", ".join(sorted(map(str, invalid))))
    typed = {k: v for k, v in changes.items() if k in setting_types.CHANGE_PROPERTIES}
    specifications = setting_types.normalize_changes(typed, mode="orca", scope="process", target=context["target"]) if typed else {}
    for key, value in changes.items():
        if key not in typed:
            existing = context["process"][key]
            spec = {"kind": "native_literal", "requested_key": key, "requested_value": value}
            if isinstance(value, list) and not isinstance(existing, list):
                # Some OEM presets store a scalar where this engine exports a vector.
                # Only the original native export can establish the required shape.
                spec["requires_native_vector"] = True
            else:
                spec["native_json_value"] = _native_literal(value, existing)
            specifications[key] = spec
    if set(specifications) != set(changes):
        raise native.NativeCliError("Use existing native process key names, not aliases for a different profile key")
    return specifications


def configure_process_profile_copy(target, profile_path, source, changes, workspace, timeout=60):
    """Copy selected process settings; prove each requested value by native reload."""
    timeout = native._number(timeout, "timeout", positive=True)
    context = _context(target, profile_path)
    specifications = _specifications(changes, context)
    source, root, directory, result = _start(context, source, workspace, "native_process_profile_configure_copy")
    result.update(requested_changes=changes, applied_settings=specifications, requested_effects_verified=False)
    try:
        exported, before = _native_values(context["target"], source, directory / "before.json", root, timeout)
        result.update(settings_before=exported, execution=exported.get("execution"))
        if before is None:
            raise native.NativeCliError("Native original profile settings export failed")
        keys = _record_keys(result, context, before)
        if set(changes) - set(keys):
            raise native.NativeCliError("Native engine does not export every requested source process key")
        modified = copy.deepcopy(context["process"])
        native_values = {}
        for key, spec in specifications.items():
            if spec.get("requires_native_vector"):
                vector = before[key]
                requested = spec["requested_value"]
                if not isinstance(vector, list) or not vector or len(requested) != len(vector):
                    raise native.NativeCliError(f"{key} requires the exact exported vector length")
                spec["native_json_value"] = [_native_literal(v, template) for v, template in zip(requested, vector)]
            elif (spec["kind"] == "native_literal"
                  and target.get("name") == "Snapmaker Orca" and target.get("version") == "2.4.3"
                  and not isinstance(context["process"][key], list)
                  and isinstance(before[key], list) and len(before[key]) == 1
                  and isinstance(before[key][0], (str, int, float))):
                # Some scalar OEM presets are exported as one flow variant.
                # Preserve the original literal and units. Never broadcast a
                # request to multiple variants or relax the reload comparison.
                spec["native_json_value"] = [spec["native_json_value"]]
            native_values[key] = (spec["native_json_value"] if spec["kind"] == "native_literal"
                                  else setting_types.native_setting_value(spec, context["process"][key]))
            modified[key] = native_values[key]
        process_path = directory / "process.json"
        _write_json(process_path, modified)
        wrapper = copy.deepcopy(context["wrapper"])
        wrapper["native_settings"] = [str(process_path) if Path(p).resolve() == context["process_path"] else p
                                       for p in context["fields"]["native_settings"]]
        provenance = {"method": "native_process_profile_copy", "source_wrapper": _file(context["path"]),
                      "source_process": _file(context["process_path"]), "requested_changes": changes,
                      "all_unrequested_process_values_preserved": True}
        metadata = wrapper.setdefault("velvetos", {})
        if not isinstance(metadata, dict):
            raise native.NativeCliError("Canonical wrapper provenance must be an object")
        metadata["native_process_edit"] = provenance
        if (target.get("name"), target.get("version")) == ("Snapmaker Orca", "2.4.3") and "overhang_totally_speed" in native_values:
            speed = native_values["overhang_totally_speed"]
            if not isinstance(speed, list) or len(speed) != 1 or not isinstance(before["overhang_totally_speed"], list) or len(before["overhang_totally_speed"]) != 1:
                raise native.NativeCliError("Expected one exported and requested overhang speed")
            metadata["snap243_overhang"] = str(speed[0])
        if "snap243_overhang" in metadata:
            from .model_profiles import overhang_args
            result["native_cli_override"] = overhang_args(target, wrapper)
            result["requires_slyto_wrapper"] = True
        wrapper_path = directory / "profile.json"
        _write_json(wrapper_path, wrapper)
        fields = load_selected_profile(wrapper_path, target)
        result.update(profile_path=str(wrapper_path), profile=_file(wrapper_path), process_copy=_file(process_path),
                      provenance=provenance, selected_profile_fields=fields)
        exported, after = _native_values({**target, **fields}, source, directory / "after.json", root, timeout)
        result.update(settings_after=exported, execution=exported.get("execution"))
        if after is None:
            raise native.NativeCliError("Native parser rejected the copied process profile")
        checks = {}
        for key, spec in specifications.items():
            verified = (setting_types.native_values_equal(after.get(key), native_values[key])
                        if spec["kind"] == "native_literal" else setting_types.setting_matches(after.get(key), spec))
            checks[key] = {"requested": changes[key], "native_value": native_values[key],
                           "before": before.get(key), "readback": after.get(key), "verified": verified}
        unexpected = {k: {"before": before[k], "after": after.get(k)} for k in keys if k not in changes
                      and not setting_types.native_values_equal(before[k], after.get(k))}
        # A process edit can change printer or filament settings outside the
        # selected preset (e.g. spiral mode disables layer-change retraction).
        # Report only key names for those additional fields.
        extra = sorted(k for k in (before.keys() | after.keys()) - set(keys) - set(changes)
                       if k not in before or k not in after
                       or not setting_types.native_values_equal(before[k], after[k]))
        result.update(value_verification=checks, unrequested_effective_changes=unexpected,
                      unrequested_export_changes=extra,
                      effective_values={k: after.get(k) for k in keys})
        result["requested_effects_verified"] = (all(check["verified"] for check in checks.values())
                                                and not unexpected and not extra)
        if not result["requested_effects_verified"]:
            raise native.NativeCliError("Native readback did not preserve exactly the requested process changes")
        result["status"] = "verified"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
        result.update(status="failed", error=str(error))
    finally:
        _finish(result, context, source, directory)
    return result
