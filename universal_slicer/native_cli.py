"""Thin, file-based operations in installed slicers, with native reopen evidence.

The slicer executable performs every geometry change. This module neither parses
3MF geometry nor embeds another slicing engine. ``geometry_reader`` should reuse
the deployed SliceCraft ``project_inspect`` adapter and return a JSON dictionary;
the normalized fields ``dimensions_mm``, ``object_count`` and ``instance_count``
are compared when supplied. File round trips are not active-GUI control.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable


GeometryReader = Callable[[str], dict[str, Any]]
_INPUT_EXTENSIONS = {".3mf", ".stl", ".obj", ".amf", ".step", ".stp"}
_OPERATIONS = {"rotate_deg", "scale", "arrange", "orient", "repetitions", "ensure_on_bed"}
_ORCA_FAMILY = {"orca", "orca-family", "orcaslicer", "bambu", "bambu-studio", "qidi",
                "qidistudio", "snapmaker", "snapmaker-orca", "flashforge", "orca-flashforge",
                "anycubic", "anycubicslicernext", "elegoo", "elegoo-slicer"}


class NativeCliError(ValueError):
    """An invalid or unsupported request; raised before a process is started."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _target_mode(target: dict[str, Any]) -> str:
    family = str(target.get("family", "")).lower().replace("_", "-")
    identity = str(target.get("id", "")).lower().replace("_", "-")
    if family in {"prusa", "prusa-slicer", "prusaslicer"} or identity in {"prusa", "prusa-slicer", "prusaslicer"}:
        return "prusa"
    if family in _ORCA_FAMILY or identity in _ORCA_FAMILY:
        return "orca"
    raise NativeCliError(f"No native project-export adapter for family {family!r}")


def _is_qidi(target: dict[str, Any]) -> bool:
    return "qidi" in (str(target.get("id", "")) + " " + str(target.get("path", ""))).lower()


def profile_args(target: dict[str, Any]) -> list[str]:
    """Use an explicitly selected profile resolved by the existing G-code loader.

    The service supplies typed native_settings/native_filaments/native_config
    paths after selecting a canonical wrapper. This adapter neither discovers nor
    invents defaults. Reusing the same arguments for reopen prevents empty printer
    configurations in older native family exporters.
    """
    def checked_file(value: Any, field: str) -> str:
        if not isinstance(value, (str, Path)) or not str(value) or ";" in str(value):
            raise NativeCliError(f"{field} must contain file paths without CLI list separators")
        path = Path(value).expanduser().resolve()
        if not path.is_file():
            raise NativeCliError(f"Selected native profile file does not exist: {path}")
        return str(path)

    def checked_files(field: str) -> list[str]:
        values = target.get(field, [])
        if values is None:
            return []
        if not isinstance(values, (list, tuple)):
            raise NativeCliError(f"{field} must be a list of paths")
        return [checked_file(value, field) for value in values]

    if _target_mode(target) == "prusa":
        config = target.get("native_config")
        return ["--load", checked_file(config, "native_config")] if config else []
    settings, filaments = checked_files("native_settings"), checked_files("native_filaments")
    argv: list[str] = []
    if settings:
        argv += ["--load-settings", ";".join(settings)]
    if filaments:
        argv += ["--load-filaments", ";".join(filaments)]
    from .model_profiles import overhang_args
    meta = target.get("selected_profile", {}).get("source_provenance", {})
    return argv + overhang_args(target, {"velvetos": meta})


def _number(value: Any, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise NativeCliError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or (positive and result <= 0):
        raise NativeCliError(f"{name} must be {'positive and ' if positive else ''}finite")
    return result


def _validate_operations(operations: dict[str, Any], mode: str) -> dict[str, Any]:
    if not isinstance(operations, dict):
        raise NativeCliError("operations must be an object")
    unknown = set(operations) - _OPERATIONS
    if unknown:
        raise NativeCliError("Unsupported native operations: " + ", ".join(sorted(unknown)))
    result = dict(operations)
    if "rotate_deg" in result:
        rotation = result["rotate_deg"]
        if not isinstance(rotation, (list, tuple)) or len(rotation) != 3:
            raise NativeCliError("rotate_deg must contain X, Y and Z angles")
        result["rotate_deg"] = [_number(v, "rotate_deg") for v in rotation]
    if "scale" in result:
        result["scale"] = _number(result["scale"], "scale", positive=True)
    for name in ("arrange", "orient", "ensure_on_bed"):
        if name in result and not isinstance(result[name], bool):
            raise NativeCliError(f"{name} must be a boolean")
    if mode == "prusa" and result.get("orient"):
        raise NativeCliError("Prusa CLI does not expose Orca's automatic orientation")
    if "repetitions" in result:
        count = result["repetitions"]
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
            raise NativeCliError("repetitions must be an integer from 1 to 1000")
    return result


def build_export_args(target: dict[str, Any], source: str | Path, destination: str | Path,
                      operations: dict[str, Any], datadir: str | Path) -> list[str]:
    """Create only known local-project arguments; no arbitrary extra arguments."""
    mode = _target_mode(target)
    ops = _validate_operations(operations, mode)
    argv = [str(target["path"])]
    if not _is_qidi(target):
        argv += ["--datadir", str(datadir)]
    argv += profile_args(target)
    # A deterministic order: uniform scale, X/Y/Z rotation, layout, bed placement.
    if "scale" in ops:
        argv += ["--scale", format(ops["scale"], ".15g")]
    for flag, degrees in zip(("--rotate-x", "--rotate-y", "--rotate"), ops.get("rotate_deg", (0, 0, 0))):
        if degrees:
            argv += [flag, format(degrees, ".15g")]
    if mode == "prusa":
        if not ops.get("arrange", False):
            argv.append("--dont-arrange")
        argv.append("--ensure-on-bed" if ops.get("ensure_on_bed", False) else "--no-ensure-on-bed")
        if ops.get("repetitions", 1) != 1:
            argv += ["--duplicate", str(ops["repetitions"])]
        argv += ["--export-3mf", "--output", str(destination)]
    else:
        argv += ["--arrange", str(int(ops.get("arrange", False))),
                 "--orient", str(int(ops.get("orient", False)))]
        if ops.get("ensure_on_bed", False):
            argv.append("--ensure-on-bed")
        if ops.get("repetitions", 1) != 1:
            argv += ["--repetitions", str(ops["repetitions"])]
        argv += ["--export-3mf", str(destination)]
    argv.append(str(source))
    return argv


def _validate_paths(target: dict[str, Any], input_path: str | Path,
                    output_path: str | Path, workspace: str | Path) -> tuple[Path, Path, Path]:
    _target_mode(target)
    binary = Path(str(target.get("path", ""))).expanduser().resolve()
    if not binary.is_file():
        raise NativeCliError(f"Installed slicer executable does not exist: {binary}")
    source = Path(input_path).expanduser().resolve()
    if not source.is_file() or source.stat().st_size == 0:
        raise NativeCliError("Input must be a nonempty existing model or project")
    if source.suffix.lower() not in _INPUT_EXTENSIONS:
        raise NativeCliError(f"Unsupported native input type: {source.suffix}")
    destination = Path(output_path).expanduser().resolve()
    root = Path(workspace).expanduser().resolve()
    if destination.suffix.lower() != ".3mf":
        raise NativeCliError("Project export destination must end in .3mf")
    if destination == source or destination.exists():
        raise NativeCliError("Destination already exists; provide a new project-copy path")
    if not destination.is_relative_to(root):
        raise NativeCliError("Destination must be inside the supplied job workspace")
    if source.suffix.lower() == ".3mf":
        _archive_evidence(source)
    return source, destination, root


def _archive_evidence(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.stat().st_size == 0:
        raise NativeCliError("Native slicer did not create a nonempty project")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if not any(name.lower().endswith(".model") for name in names):
                raise NativeCliError("Output archive contains no 3MF model document")
            corrupt = archive.testzip()
            if corrupt:
                raise NativeCliError(f"3MF archive failed CRC validation: {corrupt}")
    except zipfile.BadZipFile as error:
        raise NativeCliError("Output is not a valid 3MF ZIP archive") from error
    return {"path": str(path), "sha256": _sha256(path), "size_bytes": path.stat().st_size,
            "archive_members": len(names), "model_members": [n for n in names if n.lower().endswith(".model")],
            "archive_integrity": "passed"}


def _execute(argv: list[str], run_dir: Path, label: str, timeout: float) -> dict[str, Any]:
    stdout_path, stderr_path = run_dir / f"{label}.stdout.txt", run_dir / f"{label}.stderr.txt"
    started = time.monotonic()
    receipt: dict[str, Any] = {"argv": argv, "cwd": str(run_dir), "stdout_path": str(stdout_path),
                              "stderr_path": str(stderr_path), "timeout_seconds": timeout}
    with stdout_path.open("xb") as stdout, stderr_path.open("xb") as stderr:
        try:
            process = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                     cwd=run_dir, shell=False, check=False, timeout=timeout,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            receipt.update(exit_code=process.returncode, status="completed" if process.returncode == 0 else "failed")
        except subprocess.TimeoutExpired:
            receipt.update(exit_code=None, status="timed_out",
                           error="Native process exceeded its deadline; subprocess.run stopped that process.")
        except OSError as error:
            receipt.update(exit_code=None, status="launch_failed", error=str(error))
    receipt["duration_seconds"] = round(time.monotonic() - started, 3)
    receipt["stdout_tail"] = stdout_path.read_text(encoding="utf-8", errors="replace")[-4000:]
    receipt["stderr_tail"] = stderr_path.read_text(encoding="utf-8", errors="replace")[-4000:]
    return receipt


def _geometry_comparison(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    a, b = before.get("dimensions_mm"), after.get("dimensions_mm")
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b) == 3:
        checks["dimensions_mm"] = all(math.isclose(_number(x, "dimensions_mm"), _number(y, "dimensions_mm"),
                                                  rel_tol=1e-7, abs_tol=0.001) for x, y in zip(a, b))
    for key in ("object_count", "instance_count"):
        if key in before and key in after:
            checks[key] = isinstance(before[key], int) and before[key] > 0 and before[key] == after[key]
    measured = "dimensions_mm" in checks
    return {"status": "passed" if measured and all(checks.values()) else "failed" if any(not v for v in checks.values()) else "unmeasured",
            "checks": checks, "absolute_tolerance_mm": 0.001,
            "scope": "Bounds and counts only; this does not establish full geometry, paint or metadata equivalence."}


def run_native(target: dict[str, Any], input_path: str | Path, output_path: str | Path,
               operations: dict[str, Any], workspace: str | Path, timeout: float = 120,
               geometry_reader: GeometryReader | None = None) -> dict[str, Any]:
    """Export a new project in the installed slicer, then reopen/export that file.

    Validation errors raise NativeCliError before execution. Runtime failures return
    structured evidence. ``status=verified`` requires a native round trip and a
    matching geometry-reader check; it does not mean a pre-existing GUI was edited.
    """
    timeout = _number(timeout, "timeout", positive=True)
    source, destination, root = _validate_paths(target, input_path, output_path, workspace)
    ops = _validate_operations(operations, _target_mode(target))
    # Flash 1.7.26 can crash on bare geometry export
    # (Windows 0xc0000005). Do not substitute an STL for a requested project.
    if (target.get("name"), target.get("version")) == ("Flash Studio Desktop", "1.7.26"):
        if source.suffix.lower() != ".3mf":
            raise NativeCliError("Flash 1.7.26 requires a saved project for 3MF export. "
                                 "Use mesh_transform_copy with a new .stl path for a mesh.")
        with zipfile.ZipFile(source) as archive:
            required = {"Metadata/model_settings.config", "Metadata/project_settings.config",
                        "Metadata/plate_1.png", "Metadata/plate_no_light_1.png", "Metadata/top_1.png", "Metadata/pick_1.png"}
            if not required <= set(archive.namelist()):
                raise NativeCliError("Flash 1.7.26 needs a saved 3MF project with plate previews and process metadata")
    source_hash = _sha256(source)
    run_dir = root / "native-evidence" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    datadir = run_dir / "datadir"
    datadir.mkdir()
    destination.parent.mkdir(parents=True, exist_ok=True)
    staged_path = run_dir / "exported.3mf"
    roundtrip_path = run_dir / "reopened.3mf"
    result: dict[str, Any] = {
        "status": "failed", "method": "native_cli_project_copy", "scope": "project_file",
        "verification_scope": "native_export_and_reopen_bounds_counts",
        "requested_effects_verified": False,
        "target": {k: target[k] for k in ("id", "name", "path", "version", "family") if k in target},
        "input": {"path": str(source), "sha256": source_hash}, "requested_operations": ops,
        "evidence_directory": str(run_dir), "gui_session_modified": False,
        "datadir_isolated": not _is_qidi(target),
        "readback": {"status": "not_run"},
    }
    try:
        argv = build_export_args(target, source, staged_path, ops, datadir)
        # Validate again just before launching: no intentional overwrite if another request won the path.
        if destination.exists():
            raise NativeCliError("Destination was created by another operation before export")
        result["execution"] = _execute(argv, run_dir, "export", timeout)
        if result["execution"]["status"] != "completed":
            result["error"] = "Native project export did not complete successfully"
            return result
        staged_artifact = _archive_evidence(staged_path)
        # The native app writes only to our unique directory. Publish with exclusive
        # creation so even a competing request cannot make the app overwrite a file.
        with destination.open("xb") as output, staged_path.open("rb") as staged:
            shutil.copyfileobj(staged, output)
        result["artifact"] = {**staged_artifact, "path": str(destination), "native_staged_path": str(staged_path)}
        if _sha256(destination) != staged_artifact["sha256"]:
            raise NativeCliError("Project copy does not match the native output hash")
        if geometry_reader is not None:
            result["artifact"]["geometry"] = geometry_reader(str(destination))
        reopen_args = build_export_args(target, destination, roundtrip_path, {}, datadir)
        result["readback"]["execution"] = _execute(reopen_args, run_dir, "reopen", timeout)
        if result["readback"]["execution"]["status"] != "completed":
            result["readback"]["status"] = "failed"
            result["error"] = "Native re-open/export did not complete successfully"
            return result
        result["readback"]["artifact"] = _archive_evidence(roundtrip_path)
        result["readback"]["status"] = "native_reopen_passed"
        result["status"] = "exported_and_reopened_unmeasured"
        if geometry_reader is not None:
            after = geometry_reader(str(roundtrip_path))
            result["readback"]["artifact"]["geometry"] = after
            comparison = _geometry_comparison(result["artifact"]["geometry"], after)
            result["readback"]["comparison"] = comparison
            if comparison["status"] == "passed":
                result["status"] = "verified"
            elif comparison["status"] == "failed":
                result["status"] = "failed"
                result["error"] = "Native reopen changed measured dimensions or object/instance counts"
        return result
    except (NativeCliError, OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        result["status"] = "failed"
        result["error"] = str(error)
        return result
    finally:
        try:
            result["input_unchanged"] = source.is_file() and _sha256(source) == source_hash
            if not result["input_unchanged"]:
                result["status"] = "failed"
                result["error"] = "Source hash changed during native execution"
        except OSError as error:
            result["input_unchanged"] = False
            result["status"] = "failed"
            result["error"] = f"Could not verify source after execution: {error}"
        (run_dir / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def inspect_native(target: dict[str, Any], input_path: str | Path, workspace: str | Path,
                   timeout: float = 60, *, inspect_paint: bool = False) -> dict[str, Any]:
    """Use stock Orca's JSON inspect action; return unsupported/failure honestly.

    Call only when the selected version has been probed or source-matched. These
    inspect actions are present in Orca 2.5.2; source presence is not runtime proof.
    """
    identity = str(target.get("id", "")).lower().replace("_", "-")
    name = str(target.get("name", "")).casefold()
    if identity not in {"orca", "orcaslicer", "orca-slicer"} and name != "orcaslicer":
        raise NativeCliError("JSON mesh/paint inspection is specific to verified stock Orca versions")
    source = Path(input_path).expanduser().resolve()
    if not source.is_file() or source.suffix.lower() not in _INPUT_EXTENSIONS:
        raise NativeCliError("Inspection needs an existing model/project input")
    timeout = _number(timeout, "timeout", positive=True)
    run_dir = Path(workspace).expanduser().resolve() / "native-evidence" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    datadir = run_dir / "datadir"
    datadir.mkdir()
    before_hash = _sha256(source)
    action = "--inspect-paint" if inspect_paint else "--inspect-mesh"
    argv = [str(target["path"]), "--datadir", str(datadir), *profile_args(target), action, str(source)]
    execution = _execute(argv, run_dir, "inspect", timeout)
    result: dict[str, Any] = {"method": "native_cli", "scope": "project_file", "target_id": target.get("id"),
                              "action": action, "execution": execution, "status": "failed"}
    if execution["status"] == "completed":
        try:
            result["data"] = json.loads(Path(execution["stdout_path"]).read_text(encoding="utf-8-sig"))
            result["status"] = "verified"
        except (UnicodeError, json.JSONDecodeError) as error:
            result["error"] = f"Native inspection did not return usable JSON: {error}"
    result["input_unchanged"] = source.is_file() and _sha256(source) == before_hash
    if not result["input_unchanged"]:
        result["status"] = "failed"
        result["error"] = "Source hash changed during native inspection"
    (run_dir / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result
