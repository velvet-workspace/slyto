"""One-shot, owned Windows GUI sessions for original slicer installations.

The worker reuses Core's cp057 LIMITED Interactive Task Scheduler pattern.
It accepts data, never a shell command, and never attaches to an arbitrary PID.
Exact Orca, Bambu and Snapmaker releases use an isolated --datadir whose
app.single_instance is false. Their CLI single-instance declaration is commented
out; Bambu's installed parser also rejected that flag in a read-only probe.
An owned-window snapshot proves process/window identity, not project contents.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import stat
import subprocess
import uuid
from pathlib import Path
from typing import Any

from .discovery import _windows_file_versions


SCHEMA = "velvetos.universal_slicer.windows_ui.v1"
IDLE_SECONDS = 120
_EXECUTABLES = {
    "bambu-studio.exe": ("bambu-studio-", "bambu"),
    "orca-slicer.exe": ("orcaslicer-", "orca"),
    "snapmaker-orca.exe": ("snapmaker-orca-", "snapmaker"),
}
_UI_ACTIONS = {"select_all", "undo", "redo", "delete_selected", "clone_selected", "save_as", "plugins_dialog",
               "clone_all_save_copy", "undo_save_copy", "redo_save_copy", "snap_setup_step"}
_COPY_ACTIONS = {"save_as", "clone_all_save_copy", "undo_save_copy", "redo_save_copy"}
_SNAP_SETUP_STEPS = {"get_started", "region_next", "skip_telemetry", "printer_next", "filament_finish"}
_ACTIONS = {"launch", "snapshot", "close_owned"} | _UI_ACTIONS
_INPUTS = {".3mf", ".stl", ".obj"}
_WORKER = Path(__file__).with_name("windows_ui_worker.ps1")
_LAUNCH_RECIPES = {
    ("bambu", "02.09.02.62"): "BambuStudio.conf",
    ("orca", "2.5.2"): "OrcaSlicer.conf",
    ("snapmaker", "2.4.1"): "Snapmaker_Orca.conf",
    # Same native datadir/instance contract, reviewed at Snapmaker e8f1aa06d688.
    # The separate Connect preference requires explicit preservation below.
    ("snapmaker", "2.4.2"): "Snapmaker_Orca.conf",
}


class WindowsUiError(ValueError):
    """The requested owned GUI action cannot be executed or verified."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _path(value: str | Path) -> Path:
    raw = str(value)
    if not raw or any(char in raw for char in ('"', "\r", "\n", "\0")):
        raise WindowsUiError("A local path cannot contain quotes or control characters")
    path = Path(raw).expanduser().absolute()
    for entry in (path, *path.parents):
        if entry.exists():
            attributes = getattr(entry.lstat(), "st_file_attributes", 0)
            if entry.is_symlink() or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
                raise WindowsUiError("Owned UI paths cannot traverse links or reparse points")
    return path.resolve()


def _inside(value: str | Path, workspace: Path) -> Path:
    path = _path(value)
    if path == workspace or not path.is_relative_to(workspace):
        raise WindowsUiError("The UI data, input and binding must be inside the task workspace")
    return path


def _check_snapmaker_pe_version(path: Path, selected_version: str, executable_sha256: str) -> None:
    """Reject stale discovery before version-specific seed/request preparation."""
    try:
        metadata = _windows_file_versions([str(path)]).get(str(path).casefold(), {})
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        raise WindowsUiError("Installed Snapmaker PE version could not be read; rediscover before preparing a GUI seed") from error
    # Both recorded 2.4.2 PE strings are exactly '2.4.2'. Only surrounding
    # whitespace is formatting here; build suffixes or extra components are not
    # evidence that a different release can use this version-specific recipe.
    if not isinstance(metadata, dict) or any(
            not isinstance(metadata.get(field), str) or metadata[field].strip() != selected_version
            for field in ("product_version", "file_version")):
        raise WindowsUiError("Installed Snapmaker PE version differs from the selected release; rediscover and prepare a fresh GUI seed")
    if _sha256(path) != executable_sha256:
        raise WindowsUiError("Snapmaker executable changed during its PE version read; rediscover before preparing a GUI seed")


def _target(target: dict[str, Any]) -> dict[str, str]:
    if not isinstance(target, dict):
        raise WindowsUiError("target must be an installation object")
    path = _path(target.get("path", ""))
    entry = _EXECUTABLES.get(path.name.casefold())
    if entry is None or not str(target.get("id", "")).startswith(entry[0]):
        raise WindowsUiError("Only discovered original Orca, Bambu and Snapmaker executables are allowed")
    installation = _path(target.get("installation_root", ""))
    if not path.is_file() or path.parent != installation:
        raise WindowsUiError("Executable does not match the discovered installation root")
    version = str(target.get("version", ""))
    executable_sha256 = _sha256(path)
    if os.name == "nt" and entry[1] == "snapmaker" and (entry[1], version) in _LAUNCH_RECIPES:
        # Discovery can be cached in a long-lived MCP session while the installed
        # executable is updated in place. A fresh hash alone cannot refresh its
        # version label. Reuse discovery's exact-file PE reader; do not relabel.
        _check_snapmaker_pe_version(path, version, executable_sha256)
    return {"id": target["id"], "brand": entry[1], "path": str(path),
            "installation_root": str(installation), "version": version,
            "sha256": executable_sha256}


def _check_isolated_config(datadir: Path, selected: dict) -> dict[str, str]:
    config_name = _LAUNCH_RECIPES.get((selected["brand"], selected["version"]))
    if config_name is None:
        raise WindowsUiError("No verified isolation recipe for this slicer version")
    path = datadir / config_name
    if not path.is_file():
        raise WindowsUiError(f"Prepare the isolated {config_name} before GUI launch")
    # Native AppConfig permits an optional checksum after its JSON object.
    document, _ = json.JSONDecoder().raw_decode(path.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict) or set(document) - {"app", "firstguide", "models", "filaments"}:
        raise WindowsUiError("Launch configuration must contain only the prepared nonsecret sections")
    app = document.get("app", {})
    allowed_app = {"version", "language", "single_instance", "associate_3mf", "associate_stl",
                   "associate_step", "associate_gcode", "sync_system_preset", "sync_user_preset",
                   "backup_switch", "enable_webview_devtools"}
    snapmaker_242 = (selected["brand"], selected["version"]) == ("snapmaker", "2.4.2")
    if snapmaker_242:
        allowed_app.add("enable_model_station")
    if not isinstance(app, dict) or set(app) - allowed_app:
        raise WindowsUiError("Launch configuration contains unvalidated app preferences")
    # Native 2.4.2 pushes this setting to the shared Connect gateway on startup.
    # Seed the actually observed gateway value; do not guess its new default.
    if snapmaker_242 and not isinstance(app.get("enable_model_station"), bool):
        raise WindowsUiError("Snapmaker 2.4.2 requires the observed enable_model_station Boolean in its isolated configuration")
    for key in ("single_instance", "associate_3mf", "associate_stl", "associate_step",
                "associate_gcode", "sync_system_preset", "sync_user_preset"):
        if app.get(key) is not False:
            raise WindowsUiError(f"Isolated app.{key} must be false")
    return {"path": str(path), "sha256": _sha256(path)}


def _load_binding(path: str | Path, workspace: Path, target: dict) -> tuple[Path, dict]:
    binding_path = _inside(path, workspace)
    if binding_path.name != "binding.json" or binding_path.parent.parent != workspace / "ui-sessions":
        raise WindowsUiError("Use a binding written by the owned UI launcher")
    binding = json.loads(binding_path.read_text(encoding="utf-8-sig"))
    request_path = binding_path.with_name("request.json")
    launch = json.loads(request_path.read_text(encoding="utf-8-sig"))
    if (binding.get("schema") != SCHEMA or launch.get("schema") != SCHEMA
            or launch.get("action") != "launch"
            or binding.get("launch_request_sha256") != _sha256(request_path)
            or binding.get("attempt_id") != launch.get("attempt_id")
            or binding.get("target_id") != target["id"]
            or binding.get("executable_sha256") != target["sha256"]
            or binding.get("executable_path", "").casefold() != target["path"].casefold()
            or binding.get("data_directory") != launch.get("data_directory")
            or binding.get("input") != launch.get("input")
            or launch.get("target") != target):
        raise WindowsUiError("Binding does not match its original launch request and installation")
    if not isinstance(binding.get("pid"), int) or binding["pid"] < 1 or not binding.get("start_time_utc_ticks"):
        raise WindowsUiError("Binding has no exact process identity")
    return binding_path, binding


def _clone_resume(path, root: Path, selected: dict, binding_path, count: int, destination: Path):
    """Resume only a recorded refusal before any clone count/OK dispatch."""
    receipt_path = _inside(path, root)
    if receipt_path.name != "receipt.json" or receipt_path.parent.parent != root / "ui-sessions":
        raise WindowsUiError("Resume requires a retained owned UI receipt")
    previous = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
    request_path = receipt_path.with_name("request.json")
    original = json.loads(request_path.read_text(encoding="utf-8-sig"))
    binding_file, binding = _load_binding(binding_path, root, selected)
    details = previous.get("action_details") or {}
    steps = details.get("steps") or []
    last = steps[-1] if steps else {}
    leaf = last.get("action_details") or {}
    if (previous.get("status") != "failed" or previous.get("failure") != "REFUSED_CLONE_COUNT_FIELD_NOT_UNIQUE"
            or previous.get("request_sha256") != _sha256(request_path)
            or original.get("action") != "clone_all_save_copy" or original.get("target") != selected
            or original.get("count") != count or original.get("output_path") != str(destination)
            or original.get("binding", {}).get("path") != str(binding_file)
            or original.get("binding", {}).get("sha256") != _sha256(binding_file)
            or previous.get("binding") != binding
            or [step.get("action") for step in steps] != ["save_baseline_copy", "select_all", "clone_selected"]
            or any(step.get("status") != "dispatched" for step in steps[:2])
            or last.get("status") != "failed" or last.get("action") != "clone_selected"
            or not leaf.get("leaf_dispatched") or leaf.get("value_readback") is not None
            or leaf.get("steps") or leaf.get("artifact") is not None):
        raise WindowsUiError("Prior receipt does not prove an untouched clone count dialog")
    artifact = details.get("baseline_artifact") or {}
    baseline = _inside(artifact.get("path", ""), root)
    if (baseline != receipt_path.parent / "before-action.3mf" or not baseline.is_file()
            or artifact.get("sha256") != _sha256(baseline) or artifact.get("bytes") != baseline.stat().st_size):
        raise WindowsUiError("The original native clone baseline changed")
    return {"path": str(receipt_path), "sha256": _sha256(receipt_path),
            "request_path": str(request_path), "request_sha256": _sha256(request_path),
            "baseline_artifact": artifact}


def prepare_request(target: dict[str, Any], workspace: str | Path, action: str, *,
                    data_directory: str | Path | None = None,
                    input_path: str | Path | None = None,
                    binding_path: str | Path | None = None,
                    screenshot: bool = False, max_nodes: int = 300,
                    max_depth: int = 7, count: int | None = None,
                    output_path: str | Path | None = None,
                    setup_step: str | None = None,
                    diagnostic_webview_accessibility: bool = False,
                    resume_ui_receipt: str | Path | None = None,
                    discard_owned_fixture: bool = False,
                    fixture_path: str | Path | None = None) -> dict[str, Any]:
    """Validate a typed request without launching a process or creating files."""
    if action not in _ACTIONS:
        raise WindowsUiError("Supported actions: " + ", ".join(sorted(_ACTIONS)))
    if not isinstance(screenshot, bool):
        raise WindowsUiError("screenshot must be a boolean")
    if isinstance(max_nodes, bool) or not isinstance(max_nodes, int) or not 1 <= max_nodes <= 500:
        raise WindowsUiError("max_nodes must be an integer from 1 to 500")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or not 1 <= max_depth <= 12:
        raise WindowsUiError("max_depth must be an integer from 1 to 12")
    root = _path(workspace)
    if not root.is_dir():
        raise WindowsUiError("The task workspace must already exist")
    selected = _target(target)
    if not isinstance(discard_owned_fixture, bool):
        raise WindowsUiError("discard_owned_fixture must be a boolean")
    if discard_owned_fixture and (action != "close_owned" or (selected["brand"], selected["version"]) != ("orca", "2.5.2")):
        raise WindowsUiError("Fixture discard is limited to explicit owned Orca2.5.2 cleanup")
    if not discard_owned_fixture and fixture_path is not None:
        raise WindowsUiError("fixture_path requires explicit discard_owned_fixture")
    if not isinstance(diagnostic_webview_accessibility, bool):
        raise WindowsUiError("diagnostic_webview_accessibility must be a boolean")
    if diagnostic_webview_accessibility and (action != "launch" or (selected["brand"], selected["version"]) != ("orca", "2.5.2")):
        raise WindowsUiError("The WebView accessibility diagnostic is limited to a fresh Orca2.5.2 launch")
    if action in {"clone_selected", "clone_all_save_copy"}:
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
            raise WindowsUiError(f"{action} count must be an integer from 1 to 1000")
    elif count is not None:
        raise WindowsUiError("Only clone_selected or clone_all_save_copy accepts count")
    if action in _COPY_ACTIONS:
        if output_path is None:
            raise WindowsUiError(f"{action} requires a new output_path")
        destination = _inside(output_path, root)
        if destination.suffix.casefold() != ".3mf" or destination.exists() or not destination.parent.is_dir():
            raise WindowsUiError("save_as requires a new .3mf path in an existing task directory")
    elif output_path is not None:
        raise WindowsUiError("Only save_as or a fixed edit/save composition accepts output_path")
    if resume_ui_receipt is not None and action != "clone_all_save_copy":
        raise WindowsUiError("Only clone_all_save_copy accepts resume_ui_receipt")
    if action in _UI_ACTIONS and (selected["brand"], selected["version"]) not in _LAUNCH_RECIPES:
        raise WindowsUiError("No source-verified menu map for this slicer version")
    if action == "plugins_dialog" and selected["brand"] != "orca":
        raise WindowsUiError("plugins_dialog is exposed only by the verified Orca release")
    if action == "snap_setup_step":
        if selected["brand"] != "snapmaker" or not isinstance(setup_step, str) or setup_step not in _SNAP_SETUP_STEPS:
            raise WindowsUiError("snap_setup_step requires Snapmaker and an explicitly supported setup step")
    elif setup_step is not None:
        raise WindowsUiError("Only snap_setup_step accepts setup_step")
    result: dict[str, Any] = {
        "schema": SCHEMA, "attempt_id": uuid.uuid4().hex, "action": action,
        "host": platform.node(), "workspace": str(root), "target": selected,
        "idle_seconds_required": IDLE_SECONDS, "screenshot": screenshot,
        "max_nodes": max_nodes, "max_depth": max_depth,
    }
    if action in {"clone_selected", "clone_all_save_copy"}:
        result["count"] = count
    if action in _COPY_ACTIONS:
        result["output_path"] = str(destination)
    if action == "snap_setup_step":
        result["setup_step"] = setup_step
    if resume_ui_receipt is not None:
        result["resume_clone"] = _clone_resume(resume_ui_receipt, root, selected, binding_path, count, destination)
    if action == "launch":
        result["diagnostic_webview_accessibility"] = diagnostic_webview_accessibility
        if binding_path is not None or data_directory is None:
            raise WindowsUiError("Launch requires an isolated data directory and no existing binding")
        if (selected["brand"], selected["version"]) not in _LAUNCH_RECIPES:
            raise WindowsUiError("No verified isolation recipe for this slicer version")
        datadir = _inside(data_directory, root)
        if not datadir.is_dir():
            raise WindowsUiError("The isolated data directory must already exist")
        result["data_directory"] = str(datadir)
        result["configuration"] = _check_isolated_config(datadir, selected)
        if input_path is not None:
            source = _inside(input_path, root)
            if not source.is_file() or source.suffix.casefold() not in _INPUTS:
                raise WindowsUiError("GUI input must be a task-owned 3MF, STL or OBJ file")
            result["input"] = {"path": str(source), "sha256": _sha256(source)}
        else:
            result["input"] = None
    else:
        if binding_path is None or data_directory is not None or input_path is not None:
            raise WindowsUiError("An owned GUI operation requires only a previously recorded binding")
        binding_file, binding = _load_binding(binding_path, root, selected)
        result["binding"] = {"path": str(binding_file), "sha256": _sha256(binding_file), "identity": binding}
        if action == "close_owned":
            result["discard_owned_fixture"] = discard_owned_fixture
        if discard_owned_fixture:
            if fixture_path is None:
                raise WindowsUiError("Explicit cleanup requires the original fixture_path")
            fixture = _inside(fixture_path, root)
            original = binding.get("input") or {}
            if (not fixture.is_file() or fixture.suffix.casefold() != ".stl"
                    or str(fixture).casefold() != str(original.get("path", "")).casefold()
                    or _sha256(fixture) != original.get("sha256")):
                raise WindowsUiError("Cleanup fixture must match the unchanged original task STL")
            result["fixture"] = {"path": str(fixture), "sha256": original["sha256"]}
    return result


def _check_receipt(receipt: dict, request: dict, request_sha: str, worker_sha: str) -> None:
    if (receipt.get("schema") != SCHEMA or receipt.get("attempt_id") != request["attempt_id"]
            or receipt.get("action") != request["action"]
            or receipt.get("request_sha256") != request_sha
            or receipt.get("source_sha256") != worker_sha):
        raise WindowsUiError("Worker receipt does not match the exact request and source")
    if receipt.get("status") in {"verified", "dispatched"}:
        who = receipt.get("identity", {})
        context = receipt.get("console", {})
        if (who.get("system") is not False or who.get("elevated") is not False
                or who.get("session") != context.get("session")
                or not isinstance(who.get("session"), int) or who["session"] < 1
                or not who.get("sid") or who.get("sid") != context.get("sid")
                or (request["action"] != "snapshot" and float(receipt.get("idle_seconds", 0)) < IDLE_SECONDS)):
            raise WindowsUiError("Worker receipt has no verified LIMITED interactive identity")
    if request["action"] in _UI_ACTIONS and receipt.get("status") in {"verified", "dispatched"}:
        if receipt.get("status") != "dispatched" or receipt.get("functional_effect_verified") is not False:
            raise WindowsUiError("Typed GUI dispatch cannot claim a verified model effect")


def _run(request: dict[str, Any]) -> dict[str, Any]:
    if os.name != "nt":
        raise WindowsUiError("Windows owned UI execution is available only on Windows")
    root = Path(request["workspace"])
    directory = root / "ui-sessions" / request["attempt_id"]
    directory.mkdir(parents=True, exist_ok=False)
    request_path = directory / "request.json"
    worker_sha = _sha256(_WORKER)
    request_path.write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
    request_sha = _sha256(request_path)
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-MTA", "-File", str(_WORKER),
               "-Mode", "Controller", "-RequestPath", str(request_path),
               "-RequestSha256", request_sha, "-SourceSha256", worker_sha]
    stdout_path, stderr_path = directory / "controller.stdout.log", directory / "controller.stderr.log"
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        try:
            completed = subprocess.run(command, stdout=stdout, stderr=stderr, timeout=110, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise WindowsUiError(f"Controller timed out; inspect the actual state and receipt directory: {directory}") from exc
    controller_path, receipt_path = directory / "controller.json", directory / "receipt.json"
    if not controller_path.is_file() or not receipt_path.is_file():
        raise WindowsUiError(f"No complete UI receipt (exit {completed.returncode}); inspect {directory}")
    controller = json.loads(controller_path.read_text(encoding="utf-8-sig"))
    receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
    _check_receipt(receipt, request, request_sha, worker_sha)
    if (controller.get("task_removed") is not True or controller.get("child_receipt_verified") is not True
            or controller.get("attempt_id") != request["attempt_id"]
            or controller.get("request_sha256") != request_sha
            or controller.get("source_sha256") != worker_sha):
        raise WindowsUiError(f"Controller cleanup or receipt verification failed; inspect {directory}")
    receipt.update(receipt_path=str(receipt_path), controller_path=str(controller_path),
                   receipt_sha256=_sha256(receipt_path), controller_exit_code=completed.returncode)
    return receipt


def launch_owned(target: dict, workspace: str | Path, data_directory: str | Path,
                 input_path: str | Path | None = None, *, screenshot: bool = False,
                 diagnostic_webview_accessibility: bool = False) -> dict:
    """Launch a new isolated original application; leave its owned PID running."""
    return _run(prepare_request(target, workspace, "launch", data_directory=data_directory,
                                input_path=input_path, screenshot=screenshot,
                                diagnostic_webview_accessibility=diagnostic_webview_accessibility))


def snapshot_owned(target: dict, workspace: str | Path, binding_path: str | Path, *,
                   screenshot: bool = False, max_nodes: int = 300, max_depth: int = 7) -> dict:
    """Read a bounded UIA tree belonging to the recorded live process only."""
    return _run(prepare_request(target, workspace, "snapshot", binding_path=binding_path,
                                screenshot=screenshot, max_nodes=max_nodes, max_depth=max_depth))


def close_owned(target: dict, workspace: str | Path, binding_path: str | Path, *,
                discard_owned_fixture: bool = False,
                fixture_path: str | Path | None = None) -> dict:
    """Request normal close of the exact owned process; never force termination."""
    return _run(prepare_request(target, workspace, "close_owned", binding_path=binding_path,
                               discard_owned_fixture=discard_owned_fixture, fixture_path=fixture_path))


def action_owned(target: dict, workspace: str | Path, binding_path: str | Path,
                 action: str, *, count: int | None = None,
                 output_path: str | Path | None = None, screenshot: bool = False,
                 setup_step: str | None = None, resume_ui_receipt: str | Path | None = None) -> dict:
    """Dispatch a typed, observed menu action; geometry effects need independent readback."""
    if action not in _UI_ACTIONS:
        raise WindowsUiError("Unsupported typed GUI action")
    return _run(prepare_request(target, workspace, action, binding_path=binding_path,
                                count=count, output_path=output_path, screenshot=screenshot, setup_step=setup_step, resume_ui_receipt=resume_ui_receipt,
                                max_nodes=500, max_depth=12))


def prepare_owned_data(target: dict, workspace: str | Path, seed_path: str | Path) -> dict:
    """Copy an explicit, hash-pinned prepared seed into a new isolated directory.

    Seed schema: ``velvetos.universal_slicer.owned_data_seed.v1``, exact ``target``
    as returned by this module's request preparation, ``configuration`` with
    path/sha256, and ``oem_files`` with path/sha256/relative_path. OEM destinations
    must lie under system/. This does not scan user preferences, select profiles,
    resolve inheritance, copy plugin code or launch an application.
    """
    selected = _target(target)
    root = _path(workspace)
    if not root.is_dir():
        raise WindowsUiError("The task workspace must already exist")
    seed_file = _inside(seed_path, root)
    if seed_file.stat().st_size > 8 * 1024 * 1024:
        raise WindowsUiError("Prepared seed receipt is too large")
    seed_sha = _sha256(seed_file)
    seed = json.loads(seed_file.read_text(encoding="utf-8-sig"))
    if seed.get("schema") != "velvetos.universal_slicer.owned_data_seed.v1" or seed.get("target") != selected:
        raise WindowsUiError("Prepared seed does not match the exact installation and version")
    config = seed.get("configuration", {})
    source_config = _inside(config.get("path", ""), root)
    checked = _check_isolated_config(source_config.parent, selected)
    if checked["path"] != str(source_config) or checked["sha256"] != config.get("sha256"):
        raise WindowsUiError("Prepared configuration changed")
    files = seed.get("oem_files")
    if not isinstance(files, list) or not files or len(files) > 5000:
        raise WindowsUiError("Prepared seed must provide a bounded explicit OEM file list")
    planned = [(source_config, Path(source_config.name), checked["sha256"])]
    seen = {source_config.name.casefold()}
    total = source_config.stat().st_size
    for item in files:
        if not isinstance(item, dict):
            raise WindowsUiError("Invalid OEM file record")
        relative_text = str(item.get("relative_path", "")).replace("\\", "/")
        relative = Path(relative_text)
        if (relative.is_absolute() or not relative.parts or relative.parts[0] != "system"
                or ":" in relative_text or any(part in {".", ".."} for part in relative.parts)
                or relative.suffix.casefold() not in {".json", ".opc"}):
            raise WindowsUiError("Prepared OEM destinations must be JSON/OPC files under system/")
        if relative.as_posix().casefold() in seen:
            raise WindowsUiError("Duplicate prepared OEM destination")
        seen.add(relative.as_posix().casefold())
        source = _inside(item.get("path", ""), root)
        if not source.is_file() or _sha256(source) != item.get("sha256"):
            raise WindowsUiError("Prepared OEM file changed")
        total += source.stat().st_size
        if total > 300 * 1024 * 1024:
            raise WindowsUiError("Prepared OEM files exceed the bounded copy budget")
        planned.append((source, relative, item["sha256"]))
    destination_root = _inside(root / "gui-data" / uuid.uuid4().hex, root)
    data = destination_root / "data"
    data.mkdir(parents=True, exist_ok=False)
    copied = []
    for source, relative, expected in planned:
        destination = data / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as reader, destination.open("xb") as writer:
            for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                writer.write(chunk)
        if _sha256(destination) != expected or _sha256(source) != expected:
            raise WindowsUiError(f"Prepared file changed while copying; inspect {destination_root}")
        copied.append({"source_path": str(source), "path": str(destination), "sha256": expected,
                       "relative_path": relative.as_posix(), "bytes": destination.stat().st_size})
    if _sha256(seed_file) != seed_sha:
        raise WindowsUiError("Prepared seed changed during the copy")
    result = {"schema": "velvetos.universal_slicer.owned_data_preparation.v1", "status": "verified",
              "state_scope": "task_owned_configuration_copy", "gui_executed": False,
              "seed_path": str(seed_file), "seed_sha256": seed_sha, "target": selected,
              "data_directory": str(data), "configuration": _check_isolated_config(data, selected),
              "oem_file_count": len(files), "copied_files": copied,
              "inheritance_resolution_executed": False,
              "profile_reader_on_launch": "unchanged_native_application"}
    receipt = destination_root / "preparation.json"
    receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    result.update(preparation_path=str(receipt), preparation_sha256=_sha256(receipt))
    return result
