"""Bounded adapter to Orca's supported, normally installed Python plugin.

The existing Universal MCP registry owns these requests. This module is not a
server or router. It only exchanges typed files with an installed plugin inside
an exact launcher-owned application/data directory and verifies responses.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .geometry import inspect_3mf
from .providers import digest
from . import windows_ui


PROTOCOL = "velvetos.universal_slicer.orca_live.v1"
PLUGIN = Path(__file__).with_name("plugins") / "velvetos_universal_control.py"
OPERATIONS = {"state": set(), "presets": set(), "assembly": set(), "export_copy": set(),
              "config": {"keys"}, "preset_config": {"collection", "name"},
              "mesh": {"object_index", "volume_index"},
              "configure_preset": {"category", "preset_name", "slot_number", "changes"}}
PRESET_CONFIGURATION_PROPERTIES = {
    "category": {"type": "string", "enum": ["process", "printer", "filament"]},
    "preset_name": {"type": "string", "default": "", "description": "Empty keeps the current preset; an explicit native dropdown name uses Orca's normal selection and unsaved-edit prompts."},
    "slot_number": {"type": ["integer", "null"], "minimum": 1, "default": None,
                    "description": "Required 1-based filament slot; null for process/printer. Shared presets affect every assigned slot."},
    "changes": {"type": "object", "minProperties": 1, "maxProperties": 200,
                "additionalProperties": {"type": "string"},
                "description": "Native serialized setting values. Orca validates the batch; values corrected by Orca are reported unverified unless readback equals the request."},
}


def validate_preset_arguments(arguments):
    if (not isinstance(arguments, dict) or set(arguments) != OPERATIONS["configure_preset"]
            or arguments["category"] not in {"process", "printer", "filament"}
            or not isinstance(arguments["preset_name"], str)):
        raise ValueError("Use category, preset_name, slot_number and serialized changes")
    slot = arguments["slot_number"]
    if ((arguments["category"] == "filament" and (type(slot) is not int or slot < 1))
            or (arguments["category"] != "filament" and slot is not None)):
        raise ValueError("Filament requires a 1-based slot; process/printer use null")
    changes = arguments["changes"]
    if (not isinstance(changes, dict) or not 1 <= len(changes) <= 200
            or any(not isinstance(key, str) or not key or not isinstance(value, str)
                   for key, value in changes.items())):
        raise ValueError("changes must contain 1 to 200 native setting names and serialized string values")


def _read(path, limit=8_000_000):
    if not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Missing or oversized live-control record")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Live-control record must be an object")
    return value


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".writing")
    pending.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    pending.replace(path)


def _process(binding):
    if os.name != "nt":
        raise ValueError("The current live plugin binding uses the existing Windows owned-session route")
    script = """[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$v=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$p=Get-Process -Id ([int]$v.pid) -ErrorAction Stop
@{pid=$p.Id;path=$p.Path;session=$p.SessionId;start_time_utc_ticks=$p.StartTime.ToUniversalTime().Ticks}|ConvertTo-Json -Compress
"""
    process = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps({"pid": binding["pid"]}), capture_output=True, text=True,
        encoding="utf-8", errors="strict", timeout=15, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    actual = json.loads(process.stdout)
    if (actual["pid"] != binding["pid"] or actual["start_time_utc_ticks"] != binding["start_time_utc_ticks"]
            or actual["path"].casefold() != binding["executable_path"].casefold()
            or actual["session"] != binding["session"]):
        raise ValueError("Owned live process identity changed")
    return actual


def connection(target, workspace, binding_path):
    root = Path(workspace).expanduser().resolve()
    normalized = windows_ui._target(target)
    if normalized["brand"] != "orca" or normalized["version"] != "2.5.2":
        raise ValueError("The supported Python plugin API is source-matched only to original OrcaSlicer 2.5.2")
    binding_file, binding = windows_ui._load_binding(binding_path, root, normalized)
    actual = _process(binding)
    datadir = windows_ui._inside(binding["data_directory"], root)
    candidates = list((datadir / "orca_plugins").glob("**/velvet_universal_io/hello.json"))
    if len(candidates) > 20:
        raise ValueError("Too many live plugin candidates in the owned data directory")
    matched = []
    for path in candidates:
        value = _read(path, 100_000)
        plugin_file = Path(value.get("plugin_file", "")).resolve()
        if (value.get("protocol") == PROTOCOL and value.get("pid") == binding["pid"]
                and value.get("panel_running") is True
                and isinstance(value.get("panel_epoch"), str) and len(value["panel_epoch"]) == 32
                and plugin_file.is_relative_to(datadir / "orca_plugins") and plugin_file.is_file()
                and digest(plugin_file) == value.get("plugin_sha256") == digest(PLUGIN)
                and Path(value.get("root", "")).resolve() == path.parent.resolve()):
            matched.append((path, value))
    if len(matched) != 1:
        raise ValueError("Install, activate and run the supplied plugin through Orca's normal Plugins UI in this owned instance; no matching live panel is ready")
    hello_path, hello = matched[0]
    return {"binding": {"path": str(binding_file), "sha256": digest(binding_file), "identity": binding},
            "process": actual, "hello": {"path": str(hello_path), "sha256": digest(hello_path), "value": hello},
            "plugin": {"path": hello["plugin_file"], "sha256": hello["plugin_sha256"]},
            "io_root": str(hello_path.parent), "target": {key: target[key] for key in ("id", "name", "version", "path")}}


def _validate_retained_paths(receipt_path, receipt):
    root = receipt_path.parent.parent.parent.resolve()
    identity = receipt.get("request_id")
    if (receipt_path.name != "request-receipt.json" or receipt_path.parent.name != identity
            or receipt_path.parent.parent != root / "live-requests"
            or not isinstance(identity, str) or len(identity) != 32
            or any(char not in "0123456789abcdef" for char in identity)):
        raise ValueError("Invalid retained live-request location")
    context = receipt["connection"]
    binding_path = windows_ui._inside(context["binding"]["path"], root)
    if (binding_path.name != "binding.json" or binding_path.parent.parent != root / "ui-sessions"
            or digest(binding_path) != context["binding"]["sha256"]):
        raise ValueError("Retained live request has no unchanged owned launch binding")
    binding = _read(binding_path, 100_000)
    if binding != context["binding"]["identity"]:
        raise ValueError("Retained live binding identity changed")
    datadir = windows_ui._inside(binding["data_directory"], root)
    io_root = windows_ui._inside(context["io_root"], datadir / "orca_plugins")
    if io_root.name != "velvet_universal_io":
        raise ValueError("Invalid retained plugin transport directory")
    expected_request = (io_root / "requests" / (identity + ".json")).resolve()
    expected_response = (io_root / "responses" / (identity + ".json")).resolve()
    if (Path(receipt["request"]["path"]).resolve() != expected_request
            or Path(receipt["response_path"]).resolve() != expected_response):
        raise ValueError("Retained request/response paths do not belong to this plugin request")
    if receipt["operation"] == "export_copy":
        output = windows_ui._inside(receipt.get("output") or "", root)
        if output.suffix.lower() != ".3mf":
            raise ValueError("Retained live export must remain a task-owned .3mf copy")
    elif receipt.get("output") is not None:
        raise ValueError("Only a live export request can publish an output")


def _finish(receipt_path, receipt):
    _validate_retained_paths(receipt_path, receipt)
    request_path, response_path = Path(receipt["request"]["path"]), Path(receipt["response_path"])
    if digest(request_path) != receipt["request"]["sha256"]:
        raise ValueError("Live request changed after submission")
    result = {"status": "pending", "method": "supported_native_plugin", "scope": "active_gui_project",
              "request_receipt": str(receipt_path), "request_id": receipt["request_id"],
              "target": receipt["connection"]["target"], "operation": receipt["operation"],
              "limitations": ["Owned original OrcaSlicer 2.5.2 instance with normal plugin installation/activation required.",
                              "Model inspection, native project-copy export and explicit native preset transactions; arbitrary model mutation and painting are not exposed by this adapter."]}
    if receipt["operation"] == "configure_preset":
        result["scope"] = "active_gui_presets"
        result["limitations"].extend([
            "Native preset selection can require normal unsaved-edit prompts; a pending request must be resumed, not submitted again.",
            "The edited preset remains unsaved. Filament changes apply to every slot sharing that preset; no preset file is saved by this command.",
            "Native callbacks and accepted selection decisions remain authoritative; commit failure does not undo a previously accepted preset/slot selection.",
        ])
    if not response_path.is_file():
        result["message"] = "Request retained; query its result without submitting another action."
        return result
    response = _read(response_path)
    if (response.get("protocol") != PROTOCOL or response.get("request_id") != receipt["request_id"]
            or response.get("pid") != receipt["connection"]["process"]["pid"]
            or response.get("panel_epoch") != receipt["connection"]["hello"]["value"]["panel_epoch"]
            or response.get("request_sha256") != receipt["request"]["sha256"]
            or response.get("operation") != receipt["operation"]):
        raise ValueError("Live response does not match the exact submitted request and process")
    result.update(status=response["status"], response={"path": str(response_path), "sha256": digest(response_path)},
                  connection=receipt["connection"], observed_at=response.get("at"), data=response.get("result"))
    if response["status"] != "verified":
        result.update(error=response.get("error"), error_type=response.get("error_type"))
        for key in ("native_phase", "native_action_may_have_completed", "selection_may_have_changed"):
            if key in response:
                result[key] = response[key]
        return result
    if receipt["operation"] == "configure_preset":
        requested = _read(request_path, 100_000)["arguments"]
        validate_preset_arguments(requested)
        data = response.get("result")
        required = {"target_matches", "category_matches", "committed_keys_match", "values_match"}
        if requested["category"] == "filament":
            required.update({"slot_matches", "slot_preset_matches", "shared_slots_match"})
        if (not isinstance(data, dict) or data.get("requested") != requested
                or data.get("native_effect_verified") is not True or not isinstance(data.get("checks"), dict)
                or set(data["checks"]) != required or any(value is not True for value in data["checks"].values())
                or data.get("after", {}).get("values") != requested["changes"]):
            raise ValueError("Native preset response does not prove the exact requested values and target/slot binding")
        result["readback"] = {"status": "verified", "scope": "current_native_edited_preset_and_slot_mapping",
                              "preset_file_saved": False, "threading": "native_script_worker_commit_then_ui_callback_readback"}
    if receipt["operation"] == "export_copy":
        artifact = response["result"]["artifact"]
        source = Path(artifact["path"]).resolve()
        expected = Path(receipt["connection"]["io_root"]) / "outputs" / (receipt["request_id"] + ".3mf")
        if (source != expected.resolve() or not source.is_file() or digest(source) != artifact["sha256"]
                or response["result"].get("project_identity_and_dirty_state_preserved") is not True):
            raise ValueError("Native live export lacks verified artifact/state preservation")
        destination = Path(receipt["output"])
        if destination.exists():
            if digest(destination) != artifact["sha256"]:
                raise ValueError("Live copy destination already exists outside this completed request")
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as out, source.open("rb") as inp:
                shutil.copyfileobj(inp, out)
        if digest(destination) != artifact["sha256"]:
            raise ValueError("Published live copy differs from native output")
        result["artifact"] = {"path": str(destination), "sha256": digest(destination),
                              "geometry": inspect_3mf(destination), "native_staged_path": str(source)}
        result["readback"] = {"status": "verified", "scope": "native_gui_copy_export_and_saved_3mf_geometry",
                              "same_native_binary_reopen": "not_performed_by_this_tool"}
        receipt["published_artifact"] = result["artifact"]
    receipt["result"] = result
    _write(receipt_path, receipt)
    return result


def submit_live(target, workspace, binding_path, operation, arguments, *, output=None, timeout=20):
    if operation not in OPERATIONS or not isinstance(arguments, dict) or set(arguments) != OPERATIONS[operation]:
        raise ValueError("Use one published live operation and its exact argument fields")
    if operation == "configure_preset":
        validate_preset_arguments(arguments)
    root = Path(workspace).expanduser().resolve()
    if operation == "export_copy":
        destination = windows_ui._inside(output or "", root)
        if destination.suffix.lower() != ".3mf" or destination.exists():
            raise ValueError("Live export requires a new .3mf path inside the task workspace")
    elif output is not None:
        raise ValueError("Only live export accepts an output path")
    context = connection(target, root, binding_path)
    request_id = uuid.uuid4().hex
    request = {"protocol": PROTOCOL, "request_id": request_id, "operation": operation, "arguments": arguments,
               "panel_epoch": context["hello"]["value"]["panel_epoch"], "expected_pid": context["process"]["pid"]}
    payload = json.dumps(request, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if len(payload.encode("utf-8")) > 100_000:
        raise ValueError("Live request exceeds the bounded payload size")
    io_root = Path(context["io_root"])
    request_path, response_path = io_root / "requests" / (request_id + ".json"), io_root / "responses" / (request_id + ".json")
    receipt_path = root / "live-requests" / request_id / "request-receipt.json"
    receipt = {"schema": "velvetos.universal_slicer.live_request.v1", "request_id": request_id,
               "at": datetime.now(timezone.utc).isoformat(), "operation": operation, "connection": context,
               "response_path": str(response_path), "output": str(destination) if output is not None else None}
    # Save the local identity before the atomic delivery to the plugin. A timeout
    # retains the exact request so a caller can resume reading its result.
    import hashlib
    receipt["request"] = {"path": str(request_path), "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest()}
    _write(receipt_path, receipt)
    temporary = request_path.with_suffix(".writing")
    temporary.write_bytes(payload.encode("utf-8"))
    temporary.replace(request_path)
    deadline = time.monotonic() + min(max(float(timeout), 0), 30)
    while not response_path.is_file() and time.monotonic() < deadline:
        time.sleep(0.1)
    return _finish(receipt_path, receipt)


def configure_live(target, workspace, binding_path, category, changes, *, preset_name="", slot_number=None, timeout=20):
    """Submit one native preset transaction; preserve pending native prompts."""
    return submit_live(target, workspace, binding_path, "configure_preset",
                       {"category": category, "preset_name": preset_name,
                        "slot_number": slot_number, "changes": changes}, timeout=timeout)


def read_live_result(target, workspace, request_receipt):
    root = Path(workspace).expanduser().resolve()
    path = windows_ui._inside(request_receipt, root)
    if path.name != "request-receipt.json" or path.parent.parent != root / "live-requests":
        raise ValueError("Use a retained live request receipt in this workspace")
    receipt = _read(path)
    if (receipt.get("schema") != "velvetos.universal_slicer.live_request.v1"
            or receipt.get("request_id") != path.parent.name
            or any(receipt["connection"]["target"][key] != target[key] for key in ("id", "version", "path"))):
        raise ValueError("Live result belongs to another exact slicer/request")
    return _finish(path, receipt)
