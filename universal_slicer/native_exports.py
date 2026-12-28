"""Additional file exports by original slicer executables.

STL readback uses the shared native CLI and geometry adapter. Local slicing imports
the existing canonical gcode_tool.py builder/profile loader/validator; it does not
implement a second slicer command builder or choose a printer profile.
"""

from __future__ import annotations

import configparser
import copy
import importlib.util
import json
import math
import os
import tempfile
import re
import xml.etree.ElementTree as ET
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path
from typing import Any

from . import native_cli as native


def _prepare(target: dict[str, Any], input_path: str | Path, output_path: str | Path,
             workspace: str | Path, suffix: str) -> tuple[Path, Path, Path, Path, dict[str, Any]]:
    native._target_mode(target)
    executable = Path(str(target.get("path", ""))).expanduser().resolve()
    if not executable.is_file():
        raise native.NativeCliError("Selected installed slicer executable is unavailable")
    source, destination = Path(input_path).expanduser().resolve(), Path(output_path).expanduser().resolve()
    root = Path(workspace).expanduser().resolve()
    if not source.is_file() or source.stat().st_size == 0:
        raise native.NativeCliError("Input must be an existing, nonempty model/project")
    if source.suffix.lower() not in native._INPUT_EXTENSIONS:
        raise native.NativeCliError("Unsupported native input extension")
    if destination.suffix.lower() != suffix:
        raise native.NativeCliError(f"Destination must end in {suffix}")
    if destination.exists() or destination == source:
        raise native.NativeCliError("Output already exists; choose a new output path")
    if not destination.is_relative_to(root):
        raise native.NativeCliError("Output must be inside the task workspace")
    if source.suffix.lower() == ".3mf":
        native._archive_evidence(source)
    run_dir = root / "native-evidence" / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    datadir = run_dir / "datadir"
    datadir.mkdir()
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = {"status": "failed", "scope": "project_file", "gui_session_modified": False,
              "target": {k: target[k] for k in ("id", "name", "path", "version", "family") if k in target},
              "input": {"path": str(source), "sha256": native._sha256(source)},
              "evidence_directory": str(run_dir), "datadir_isolated": not native._is_qidi(target)}
    return source, destination, run_dir, datadir, result


def _base_args(target: dict[str, Any], datadir: Path) -> list[str]:
    argv = [str(target["path"])]
    if not native._is_qidi(target):
        argv += ["--datadir", str(datadir)]
    argv += native.profile_args(target)
    return argv


def _version_gate_compatibility(target: dict[str, Any], input_path: str | Path,
                                allow_newer_file: bool) -> dict[str, Any] | None:
    """Opt into the registered Snapmaker flag without changing input metadata."""
    if not isinstance(allow_newer_file, bool):
        raise native.NativeCliError("allow_newer_file must be boolean")
    if not allow_newer_file:
        return None
    if (str(target.get("name", "")).casefold() != "snapmaker orca"
            or str(target.get("version", "")) != "2.4.1"
            or native._target_mode(target) != "orca"):
        raise native.NativeCliError("allow_newer_file is supported only for Snapmaker Orca 2.4.1")
    if Path(input_path).suffix.lower() != ".3mf":
        raise native.NativeCliError("allow_newer_file requires a saved 3MF input")
    commit = "bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c"
    base = f"https://github.com/Snapmaker/OrcaSlicer/blob/{commit}/"
    return {
        "allow_newer_file": True, "flag": "--allow-newer-file",
        "scope": "native_cli_input_version_gate_only", "input_metadata_rewritten": False,
        "source_commit": commit,
        "sources": [
            {"url": base + "src/libslic3r/PrintConfig.cpp#L8919-L8923",
             "git_blob": "d41f4c0d8288f66b5cfff4af27863772401323da"},
            {"url": base + "src/Snapmaker_Orca.cpp#L1271-L1273",
             "git_blob": "0c2827ed863564a4ffc605085b7a2d4a5afefddb"},
            {"url": base + "src/Snapmaker_Orca.cpp#L1431-L1435",
             "git_blob": "0c2827ed863564a4ffc605085b7a2d4a5afefddb"},
        ],
        "limitations": ["Bypasses the native input version gate only; downstream compatibility and output still require verification."],
    }


def _publish(staged: Path, destination: Path) -> dict[str, Any]:
    if not staged.is_file() or staged.stat().st_size == 0:
        raise native.NativeCliError("The native application did not produce a nonempty output")
    expected_hash = native._sha256(staged)
    with destination.open("xb") as output, staged.open("rb") as source:
        shutil.copyfileobj(source, output)
    if native._sha256(destination) != expected_hash:
        raise native.NativeCliError("Published output hash differs from native staged output")
    return {"path": str(destination), "native_staged_path": str(staged),
            "sha256": expected_hash, "size_bytes": destination.stat().st_size}


def _publish_statistics_pair(gcode_source: Path, destination: Path,
                             statistics_source: Path, statistics_destination: Path):
    """Stage both files before exposing either, without deleting public names.

    A path identity check followed by unlink is not atomic. Once a link has
    been published, never unlink its public name on failure: another writer
    may have replaced it. The error reports potentially published paths.
    This is not a crash-atomic multi-file transaction. Filesystems without
    hard links fail closed; an existing destination is never replaced.
    """
    with tempfile.TemporaryDirectory(prefix=".vf-export-", dir=destination.parent) as directory:
        stage = Path(directory)
        entries = [(gcode_source, destination), (statistics_source, statistics_destination)]
        prepared = []
        published = []
        for i, (source, target) in enumerate(entries):
            if target.exists() or target.is_symlink():
                raise FileExistsError(f"Output already exists; choose a new output path: {target}")
            tmp = stage / str(i)
            receipt = _publish(source, tmp)
            receipt.update(path=str(target), native_staged_path=str(source))
            prepared.append((tmp, target, receipt))
        try:
            # Expose the validated sidecar first, then the G-code. A process
            # interruption can leave a sidecar alone, but never a new G-code
            # before its sidecar was linked.
            for tmp, target, receipt in reversed(prepared):
                os.link(tmp, target)
                published.append(str(target))
                if native._sha256(target) != receipt["sha256"]:
                    raise native.NativeCliError("Published output hash differs from staged output")
            # Observe both names again after the second publication. This
            # detects changes during publication, not future external writes.
            for _, target, receipt in prepared:
                if target.is_symlink() or native._sha256(target) != receipt["sha256"]:
                    raise native.NativeCliError("Published output pair changed during publication")
        except (OSError, RuntimeError, ValueError) as error:
            if published:
                raise native.NativeCliError(
                    f"Publication failed: {error}; public paths potentially retained: "
                    f"{'; '.join(published)}; no automatic deletion; choose a new output path") from error
            raise
        return tuple(receipt for _, _, receipt in prepared)


def _finish(result: dict[str, Any], source: Path, run_dir: Path) -> None:
    try:
        result["input_unchanged"] = source.is_file() and native._sha256(source) == result["input"]["sha256"]
    except OSError:
        result["input_unchanged"] = False
    if not result["input_unchanged"]:
        result["status"] = "failed"
        result["error"] = "Source hash changed or could not be checked after native execution"
    (run_dir / "receipt.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def export_stl(target: dict[str, Any], input_path: str | Path, output_path: str | Path,
               workspace: str | Path, timeout: float = 120,
               geometry_reader: native.GeometryReader | None = None) -> dict[str, Any]:
    """Export a single-object project as STL and reimport it with the same slicer.

    Some Orca-family exporters produce one STL per object even for --export-stl.
    Multiple files are retained and reported, never silently reduced to the first.
    STL has no project settings or colors; the verification concerns mesh bounds.
    """
    timeout = native._number(timeout, "timeout", positive=True)
    if Path(input_path).suffix.lower() != ".3mf":
        raise native.NativeCliError("Verified STL export currently takes a saved 3MF project")
    source, destination, run_dir, datadir, result = _prepare(target, input_path, output_path, workspace, ".stl")
    result.update(method="native_cli_stl_export", verification_scope="native_stl_reimport_bounds",
                  format_limitations=["STL contains mesh geometry; project settings, colors and paint are not stored."])
    try:
        if geometry_reader is not None:
            result["input"]["geometry"] = geometry_reader(str(source))
        mesh_dir = run_dir / "stl"
        mesh_dir.mkdir()
        argv = _base_args(target, datadir)
        if native._target_mode(target) == "prusa":
            staged = mesh_dir / "exported.stl"
            argv += ["--dont-arrange", "--no-ensure-on-bed", "--export-stl", "--output", str(staged), str(source)]
        else:
            argv += ["--arrange", "0", "--orient", "0", "--export-stls", str(mesh_dir), str(source)]
        result["execution"] = native._execute(argv, run_dir, "stl-export", timeout)
        if result["execution"]["status"] != "completed":
            result["error"] = "Native STL export failed"
            return result
        # Older fork code can omit .stl on generated names ending in t/l/s. This
        # initially empty folder is exclusively the native STL action's output.
        candidates = sorted(p for p in mesh_dir.rglob("*") if p.is_file())
        if len(candidates) != 1:
            result["status"] = "multiple_outputs" if len(candidates) > 1 else "failed"
            result["error"] = "Native single-file export produced multiple object files" if candidates else "Native STL export produced no file"
            result["native_artifacts"] = [{"path": str(p), "size_bytes": p.stat().st_size, "sha256": native._sha256(p)} for p in candidates]
            return result
        result["artifact"] = _publish(candidates[0], destination)
        if (str(target.get("name", "")).casefold() == "snapmaker orca"
                and str(target.get("version", "")) == "2.4.2"
                and native._target_mode(target) == "orca"):
            # Exact 2.4.2 has a working native --info mesh reader. Reuse it
            # without the raw-STL -> 3MF thumbnail-rendering dependency.
            # Import here because native_mesh also imports this module.
            from .native_mesh import inspect_mesh_info
            result["verification_scope"] = "native_stl_import_info_dimensions"
            result["format_limitations"].append(
                "Readback measures one imported mesh's dimensions; project grouping, placement, colors, paint and previews are not verified.")
            expected_hash = result["artifact"]["sha256"]
            if native._sha256(destination) != expected_hash:
                result["error"] = "Published STL changed before native readback"
                return result
            inspection = inspect_mesh_info(target, destination, workspace, timeout=timeout)
            result["readback"] = {"status": "failed", "method": "native_cli_mesh_info",
                                  "inspection": inspection}
            if "execution" in inspection:
                result["readback"]["execution"] = inspection["execution"]
            unchanged = destination.is_file() and native._sha256(destination) == expected_hash
            result["readback"]["artifact_unchanged"] = unchanged
            if (not unchanged or inspection.get("input", {}).get("sha256") != expected_hash
                    or not inspection.get("input_unchanged")):
                result["error"] = "Published STL changed during native readback"
                return result
            if inspection.get("status") != "verified":
                result["error"] = "Selected slicer could not inspect its exported STL"
                return result
            info = inspection.get("info", {})
            objects = info.get("objects", []) if isinstance(info, dict) else []
            if (not isinstance(info, dict) or info.get("object_count") != 1
                    or not isinstance(objects, list) or len(objects) != 1 or not isinstance(objects[0], dict)):
                result["error"] = "Native STL readback must report exactly one mesh"
                return result
            comparison = native._geometry_comparison(
                {"dimensions_mm": result["input"].get("geometry", {}).get("dimensions_mm")},
                {"dimensions_mm": objects[0].get("dimensions_mm")})
            result["readback"]["comparison"] = comparison
            if comparison["status"] != "passed":
                result["error"] = "Native STL dimensions do not match independently measured source geometry"
                return result
            result["readback"]["status"] = "native_mesh_info_passed"
            result["status"] = "verified"
            return result
        reopened = run_dir / "stl-reopened.3mf"
        args = native.build_export_args(target, destination, reopened, {}, datadir)
        execution = native._execute(args, run_dir, "stl-reopen", timeout)
        result["readback"] = {"execution": execution, "status": "failed"}
        if execution["status"] != "completed":
            result["error"] = "Selected slicer could not reimport its STL output"
            return result
        result["readback"]["artifact"] = native._archive_evidence(reopened)
        result["readback"]["status"] = "native_reopen_passed"
        result["status"] = "exported_and_reopened_unmeasured"
        if geometry_reader is not None:
            after = geometry_reader(str(reopened))
            result["readback"]["artifact"]["geometry"] = after
            # STL flattens parts/instances, so compare spatial dimensions, not
            # project object grouping or instance count.
            comparison = native._geometry_comparison(
                {"dimensions_mm": result["input"]["geometry"].get("dimensions_mm")},
                {"dimensions_mm": after.get("dimensions_mm")})
            result["readback"]["comparison"] = comparison
            if comparison["status"] == "passed":
                result["status"] = "verified"
            elif comparison["status"] == "failed":
                result["status"] = "failed"
                result["error"] = "Native STL reimport changed the measured dimensions"
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        _finish(result, source, run_dir)


def export_settings(target: dict[str, Any], input_path: str | Path, output_path: str | Path,
                    workspace: str | Path, timeout: float = 60, *,
                    allow_newer_file: bool = False) -> dict[str, Any]:
    """Export settings from a saved project using its selected native application.

    Orca-family returns native JSON; Prusa returns native INI. The readback is a
    format/entry check of the emitted file, not a live GUI state or import claim.
    """
    timeout = native._number(timeout, "timeout", positive=True)
    compatibility = _version_gate_compatibility(target, input_path, allow_newer_file)
    mode = native._target_mode(target)
    suffix = ".ini" if mode == "prusa" else ".json"
    source, destination, run_dir, datadir, result = _prepare(target, input_path, output_path, workspace, suffix)
    result.update(method="native_cli_settings_export", verification_scope="native_file_export_and_format_readback")
    if compatibility is not None:
        result["version_compatibility"] = compatibility
    try:
        staged = run_dir / ("settings" + suffix)
        argv = _base_args(target, datadir)
        if allow_newer_file:
            argv.append("--allow-newer-file")
        argv += (["--save", str(staged)] if mode == "prusa" else ["--export-settings", str(staged)])
        argv.append(str(source))
        result["execution"] = native._execute(argv, run_dir, "settings-export", timeout)
        if result["execution"]["status"] != "completed":
            result["error"] = "Native settings export failed"
            return result
        text = staged.read_text(encoding="utf-8-sig")
        if mode == "prusa":
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.read_string("[native_profile]\n" + text)
            count = sum(len(parser[section]) for section in parser.sections())
            format_name = "prusa_ini"
        else:
            payload = json.loads(text)
            if not isinstance(payload, dict):
                raise native.NativeCliError("Native settings output must be a JSON object")
            count = len(payload)
            format_name = "orca_family_json"
        if count == 0:
            raise native.NativeCliError("Native settings export has no entries")
        result["artifact"] = _publish(staged, destination)
        result["readback"] = {"status": "passed", "format": format_name, "entry_count": count,
                              "scope": "file_format", "values_included_in_receipt": False}
        result["status"] = "verified"
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, configparser.Error, subprocess.SubprocessError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        _finish(result, source, run_dir)


def _load_gcode_tool(path: str | Path) -> Any:
    """Load the configured canonical module; this path is service configuration."""
    location = Path(path).expanduser().resolve()
    if location.name != "gcode_tool.py" or not location.is_file():
        raise native.NativeCliError("The existing canonical gcode_tool.py must be configured")
    key = "_velvet_existing_gcode_" + native._sha256(location)[:16]
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, location)
    if spec is None or spec.loader is None:
        raise native.NativeCliError("Could not load existing gcode_tool.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module  # dataclasses resolves the owning module during import
    try:
        spec.loader.exec_module(module)
        for name in ("load_profile", "inspect_input", "build_backend_command", "generated_gcode_candidate", "validate_gcode_file"):
            if not callable(getattr(module, name, None)):
                raise native.NativeCliError(f"Existing G-code helper is missing {name}")
    except Exception:
        sys.modules.pop(key, None)
        raise
    return module


def _recognize_startup_clearance(result: dict[str, Any], profile_path: Path,
                                 gcode_path: Path) -> None:
    """Reuse the canonical, exact H2D startup rule after strict validation fails.

    An explicit canonical wrapper printer key is required. The existing CAD
    helper owns every recognition condition; this adapter neither changes the
    motion bounds nor edits the generated G-code. Failure to load or match that
    helper leaves the original validation failure in place.
    """
    validation = result.get("validation")
    if not isinstance(validation, dict) or validation.get("ok") is not False:
        return
    result["raw_validation"] = copy.deepcopy(validation)
    recognition = {"status": "not_applicable", "raw_validator_ok": False}
    result["startup_recognition"] = recognition
    try:
        wrapper = json.loads(profile_path.read_text(encoding="utf-8-sig"))
        metadata = wrapper.get("velvetos", {}) if isinstance(wrapper, dict) else {}
        printer_key = metadata.get("printer_key") if isinstance(metadata, dict) else None
        recognition["printer_key"] = printer_key
        if printer_key != "h2d":
            return
        # Runtime import avoids profiles.py -> native_exports.py import cycle.
        from .profiles import _cad_helpers

        cad, cad_path = _cad_helpers()
        function_name = "recognize_h2d_native_startup_clearance"
        recognize = getattr(cad, function_name, None)
        recognition["implementation_reuse"] = {"function": function_name, "path": str(cad_path),
                                               "sha256": native._sha256(cad_path)}
        if not callable(recognize):
            raise native.NativeCliError("The canonical CAD helper lacks startup-clearance recognition")
        recognized = recognize(copy.deepcopy(validation), printer=printer_key,
                               profile_path=profile_path, gcode_path=gcode_path)
        if isinstance(recognized, dict) and recognized.get("ok") is True:
            result["validation"] = recognized
            recognition.update(status="recognized", recognized_validator_ok=True)
        else:
            recognition.update(status="not_matched", recognized_validator_ok=False)
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, RuntimeError, ImportError) as error:
        recognition.update(status="unavailable", error=str(error))


def _read_native_statistics(path: Path) -> dict[str, Any]:
    """Validate the source-matched Orca v1 document without replacing its schema."""
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise native.NativeCliError("Duplicate JSON key in native statistics")
            obj[key] = value
        return obj

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    units = {"time": "s", "length": "mm", "volume": "mm3", "weight": "g"}
    if (not isinstance(data, dict) or type(data.get("version")) is not int
            or data["version"] != 1 or data.get("units") != units
            or not isinstance(data.get("generator"), str) or not data["generator"]):
        raise native.NativeCliError("Native statistics format/version/units are not the verified Orca v1 schema")

    def numeric_fields(row: Any, fields: tuple[str, ...]) -> None:
        if not isinstance(row, dict):
            raise native.NativeCliError("Native statistics entries must be JSON objects")
        for field in fields:
            value = row.get(field)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise native.NativeCliError(f"Native statistics {field} must be finite and nonnegative")

    summary = data.get("summary")
    numeric_fields(summary, ("time", "prepare_time", "travel_time", "travel_distance", "volume", "weight", "filament_cost"))
    for field in ("layer_count", "filament_changes"):
        if type(summary.get(field)) is not int or summary[field] < 0:
            raise native.NativeCliError(f"Native statistics {field} must be a nonnegative integer")
    if not isinstance(summary.get("filaments"), list) or not isinstance(summary.get("features"), dict):
        raise native.NativeCliError("Native statistics filament and feature collections are invalid")
    for filament in summary["filaments"]:
        numeric_fields(filament, ("length", "volume", "weight", "cost"))
        if type(filament.get("id")) is not int or filament["id"] < 1:
            raise native.NativeCliError("Native statistics filament ID must be a positive integer")
        for section in ("model", "support", "prime_tower", "flush"):
            numeric_fields(filament.get(section), ("volume", "weight"))
    filaments = summary["filaments"]
    if len({row["id"] for row in filaments}) != len(filaments):
        raise native.NativeCliError("Duplicate native statistics filament ID")

    # Exact Orca v2.5.2 GCodeStatistics.cpp:106-136: summary aggregates
    # use the same per-slot raw values, rounded independently for JSON.
    # Do not equate separate model/support/tower/flush maps or move totals.
    for total_key, slot_key, step in (("volume", "volume", 0.001),
                                     ("weight", "weight", 0.0001),
                                     ("filament_cost", "cost", 0.01)):
        total = summary[total_key]
        try:
            parts = math.fsum(row[slot_key] for row in filaments)
            # Half quantum per independently rounded term and total;
            # allow binary floating point accumulation error proportional
            # to number of slots and representable spacing at this scale.
            tolerance = step * (len(filaments) + 1) / 2 + 16 * math.ulp(max(total, parts, 1.0)) * (len(filaments) + 1)
        except (OverflowError, ValueError) as exc:
            raise native.NativeCliError("Invalid native statistics aggregate") from exc
        if not math.isfinite(tolerance) or abs(total - parts) > tolerance:
            raise native.NativeCliError(f"Native statistics {total_key} disagrees with filament totals")
    for feature in summary["features"].values():
        numeric_fields(feature, ("time", "volume", "weight"))
    layers, objects = data.get("layers"), data.get("objects")
    if not isinstance(layers, list) or len(layers) != summary["layer_count"] or not isinstance(objects, list):
        raise native.NativeCliError("Native statistics layer/object collections do not match their declared counts")
    for layer in layers:
        numeric_fields(layer, ("time", "travel_time", "volume", "weight"))
        if type(layer.get("z")) not in (int, float) or not math.isfinite(layer["z"]):
            raise native.NativeCliError("Native statistics layer Z must be finite")
        if not isinstance(layer.get("features"), dict):
            raise native.NativeCliError("Native statistics layer features must be an object")
        for feature in layer["features"].values():
            numeric_fields(feature, ("time", "volume", "weight"))
    # Orca v2.5.2 GCodeStatistics.cpp: layer and feature usage is
    # accumulated from the same extrusion moves; travel from the same
    # travel moves. Filament totals use a different, flush-inclusive map.
    def check_sum(total, terms, quantum, label):
        try:
            terms = list(terms)
            parts = math.fsum(terms)
            tolerance = quantum * (len(terms) + 1) / 2 + 16 * math.ulp(max(total, parts, 1.0)) * (len(terms) + 1)
        except (OverflowError, ValueError) as exc:
            raise native.NativeCliError("Invalid native statistics aggregate") from exc
        if not math.isfinite(tolerance) or abs(total - parts) > tolerance:
            raise native.NativeCliError(f"Native statistics {label} disagrees with same-source totals")

    feature_names = set()
    for index, layer in enumerate(layers):
        feature_names.update(layer["features"])
        if layer["travel_time"] - layer["time"] > 0.001 + 16 * math.ulp(max(layer["time"], layer["travel_time"], 1.0)):
            raise native.NativeCliError(f"Native statistics layer {index} travel exceeds move time")
        for field, step in (("volume", 0.001), ("weight", 0.0001)):
            check_sum(layer[field], (f[field] for f in layer["features"].values()), step, f"layer {index} {field}")
    if feature_names != set(summary["features"]):
        raise native.NativeCliError("Native statistics layer/summary feature inventory differs")
    for name, feature in summary["features"].items():
        for field, step in (("time", 0.001), ("volume", 0.001), ("weight", 0.0001)):
            check_sum(feature[field], (l["features"][name][field] for l in layers if name in l["features"]), step, f"feature {name} {field}")
    check_sum(summary["travel_time"], (l["travel_time"] for l in layers), 0.001, "travel time")
    for obj in objects:
        numeric_fields(obj, ("volume", "weight", "support_volume", "support_weight"))
        if not isinstance(obj.get("name"), str) or type(obj.get("instance")) is not int or obj["instance"] < 0:
            raise native.NativeCliError("Native statistics object identity is invalid")
    return data


def _bambu_empty_nozzle_copy(target: dict[str, Any], source: Path, run_dir: Path,
                             profile: Any) -> tuple[Path, dict[str, Any] | None]:
    """Stage the exact observed CLI empty-nozzle defect; never modify a source project.

    Qualification is intentionally limited to stock Bambu 02.09.02.65 and
    matching H2D 0.4 source/profile identity. Other targets and populated or
    conflicting nozzle metadata are not normalized.
    """
    if (str(target.get("name", "")).casefold() != "bambu studio"
            or str(target.get("version", "")) != "02.09.02.65"
            or source.suffix.lower() != ".3mf"
            or profile.machine_name != "Bambu Lab H2D"):
        return source, None
    key = "Metadata/project_settings.config"
    nozzle_key = "extruder_nozzle_stats"
    expected_diameters = ["0.4", "0.4"]
    expected_machine = "Bambu Lab H2D 0.4 nozzle"

    def strict_object(pairs):
        result = {}
        for k, v in pairs:
            if k in result:
                raise native.NativeCliError("Duplicate JSON key in Bambu nozzle compatibility input")
            result[k] = v
        return result

    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if key not in names:
            return source, None
        if len(names) != len(set(names)):
            raise native.NativeCliError("Duplicate 3MF members prevent Bambu nozzle compatibility")
        settings = json.loads(archive.read(key), object_pairs_hook=strict_object)
        if (not isinstance(settings, dict) or settings.get(nozzle_key) != []
                or "extruder_nozzle_stats_new" in settings
                or settings.get("printer_model") != "Bambu Lab H2D"
                or settings.get("printer_settings_id") != expected_machine
                or settings.get("nozzle_diameter") != expected_diameters):
            return source, None
        # The reused builder loads native_settings, not native_config alone.
        # Require the actual first settings file to be the qualified machine,
        # and the second to be a process file, not a second machine.
        native_settings = tuple(Path(p).resolve() for p in profile.native_settings)
        machine_path = Path(profile.native_config).resolve()
        if len(native_settings) != 2 or native_settings[0] != machine_path:
            return source, None
        process = json.loads(native_settings[1].read_text(encoding="utf-8-sig"),
                             object_pairs_hook=strict_object)
        if not isinstance(process, dict) or process.get("type") != "process":
            return source, None
        machine = json.loads(machine_path.read_text(encoding="utf-8-sig"),
                             object_pairs_hook=strict_object)
        if (not isinstance(machine, dict) or machine.get("type") != "machine"
                or machine.get("printer_model") != "Bambu Lab H2D"
                or machine.get("name") != expected_machine
                or machine.get("nozzle_diameter") != expected_diameters):
            return source, None
        del settings[nozzle_key]
        staging = run_dir / "bambu-nozzle-compatibility"
        staging.mkdir()
        staged = staging / source.name
        with zipfile.ZipFile(staged, "x") as output:
            output.comment = archive.comment
            for member in archive.infolist():
                info = copy.copy(member)
                if member.filename == key:
                    output.writestr(info, json.dumps(settings, ensure_ascii=False).encode("utf-8"))
                else:
                    with archive.open(member) as reader, output.open(info, "w", force_zip64=True) as writer:
                        shutil.copyfileobj(reader, writer)
    proof = native._archive_evidence(staged)
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(staged) as derived:
        if original.namelist() != derived.namelist():
            raise native.NativeCliError("Bambu nozzle compatibility changed archive membership")
        before = json.loads(original.read(key), object_pairs_hook=strict_object)
        after = json.loads(derived.read(key), object_pairs_hook=strict_object)
        if before.pop(nozzle_key) != [] or before != after:
            raise native.NativeCliError("Bambu nozzle compatibility changed unrelated project settings")
        for member in original.infolist():
            if member.filename == key:
                continue
            with original.open(member) as a, derived.open(member.filename) as b:
                while True:
                    chunk = a.read(1024 * 1024)
                    if chunk != b.read(1024 * 1024):
                        raise native.NativeCliError("Bambu nozzle compatibility changed an unrelated member")
                    if not chunk:
                        break
    return staged, {"method": "bambu_cli_empty_nozzle_stats_copy",
                    "scope": "same_machine_h2d_0.4_exact_version",
                    "upstream_issue": "https://github.com/bambulab/BambuStudio/issues/12956",
                    "removed_empty_key": nozzle_key, "changed_member": key,
                    "all_other_members_byte_identical": True,
                    "source_sha256": native._sha256(source),
                    "staged_artifact": proof}


def _selected_bambu_plate(slice_dir: Path, plate_index: int) -> tuple[Path, dict[str, Any]]:
    """Fail closed unless the native result and sole G-code agree on identity."""
    report = slice_dir / "result.json"
    if not report.is_file() or report.is_symlink():
        raise native.NativeCliError("Selected plate native result.json is missing or redirected")
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise native.NativeCliError("Duplicate JSON key in selected plate native result")
            result[key] = value
        return result
    try:
        data = json.loads(report.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise native.NativeCliError("Invalid selected plate native result.json") from exc
    if not isinstance(data, dict):
        raise native.NativeCliError("Selected plate native result must be an object")
    plates = data.get("sliced_plates")
    if (type(data.get("return_code")) is not int or data["return_code"] != 0
            or type(data.get("plate_index")) is not int or data["plate_index"] != plate_index
            or not isinstance(plates, list) or len(plates) != 1
            or not isinstance(plates[0], dict)
            or type(plates[0].get("id")) is not int or plates[0]["id"] != plate_index):
        raise native.NativeCliError("Selected plate native result does not prove requested plate identity")
    candidate = slice_dir / f"plate_{plate_index}.gcode"
    files = list(slice_dir.glob("*.gcode"))
    if (len(files) != 1 or files[0] != candidate or not candidate.is_file()
            or candidate.is_symlink() or candidate.stat().st_size == 0):
        raise native.NativeCliError("Selected plate did not produce exactly its expected G-code")
    return candidate, {"requested_index": plate_index, "native_plate_id": plates[0]["id"],
                       "native_result_sha256": native._sha256(report),
                       "native_result_path": str(report), "native_gcode_name": candidate.name}


def _selected_orca_plate(slice_dir: Path, source: Path, plate_index: int) -> tuple[Path, dict[str, Any]]:
    """Windows Orca 2.5.2 has no result.json. Require filename AND exact saved instance labels."""
    candidate = slice_dir / f"plate_{plate_index}.gcode"
    files = list(slice_dir.glob("*.gcode"))
    if (files != [candidate] or not candidate.is_file() or candidate.is_symlink()
            or candidate.stat().st_size == 0):
        raise native.NativeCliError("Selected Orca plate did not produce exactly its expected G-code")
    try:
        with zipfile.ZipFile(source) as archive:
            members = [info for info in archive.infolist()
                       if info.filename == "Metadata/model_settings.config"]
            if len(members) != 1:
                raise native.NativeCliError("Missing or ambiguous selected Orca plate metadata")
            info = members[0]
            if info.file_size > 16 * 1024 * 1024:
                raise native.NativeCliError("Selected Orca plate metadata exceeds verification bound")
            raw = archive.read(info)
            if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
                raise native.NativeCliError("Unsupported selected Orca plate metadata")
            # XML parsing detects declarations after decoding the stream,
            # including UTF-16; the byte guard above alone cannot do so.
            class NoDTDTreeBuilder(ET.TreeBuilder):
                def doctype(self, name, pubid, system):
                    raise native.NativeCliError("Unsupported selected Orca plate metadata DTD")
            root = ET.fromstring(raw, parser=ET.XMLParser(target=NoDTDTreeBuilder()))
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError, ET.ParseError) as exc:
        raise native.NativeCliError("Invalid selected Orca plate metadata") from exc
    def numeric_metadata(node: ET.Element, key: str) -> int:
        values = [m.get("value", "") for m in node.findall("metadata") if m.get("key") == key]
        if len(values) != 1 or not re.fullmatch(r"[1-9][0-9]{0,9}", values[0]):
            raise native.NativeCliError(f"Missing or ambiguous Orca {key}")
        return int(values[0])
    mapping = {}
    all_labels = set()
    for plate in root.findall("plate"):
        idx = numeric_metadata(plate, "plater_id")
        labels = [numeric_metadata(inst, "identify_id") for inst in plate.findall("model_instance")]
        if idx in mapping or len(set(labels)) != len(labels) or all_labels.intersection(labels):
            raise native.NativeCliError("Ambiguous saved Orca plate identity")
        mapping[idx] = sorted(labels)
        all_labels.update(labels)
    expected = mapping.get(plate_index)
    if not expected:
        raise native.NativeCliError("Missing saved Orca plate instance identity")
    # Native 2.5.2 emits this header for BBL printer, non-calibration jobs.
    # Other cases are deliberately not credited or accepted by this contract.
    with candidate.open("rb") as handle:
        header = handle.read(65536).split(b"; HEADER_BLOCK_END", 1)
    if len(header) != 2 or not header[0].startswith(b"; HEADER_BLOCK_START"):
        raise native.NativeCliError("Missing native Orca header")
    match = re.findall(rb"^; model label id: ([0-9]+(?:,[0-9]+)*)\r?$", header[0], re.MULTILINE)
    if len(match) != 1 or sorted(int(v) for v in match[0].split(b",")) != expected:
        raise native.NativeCliError("Selected Orca native instance labels do not prove requested plate")
    return candidate, {"requested_index": plate_index, "native_gcode_name": candidate.name,
                       "identity_method": "saved_instance_labels_and_native_gcode_header",
                       "saved_instance_labels": expected, "native_instance_labels": expected}


def statistics_capability(target):
    """Share the exact runtime eligibility decision with capability discovery."""
    identity = (str(target.get("name", "")).casefold(), str(target.get("version", "")))
    if identity in {("orcaslicer", "2.5.2"), ("orcaslicer", "2.5.5")}:
        return {"supported": True, "format": "orca_gcode_statistics_v1", "requires_plate_index": False}
    if identity in {("bambu studio", "02.09.02.65"), ("snapmaker orca", "2.4.2")}:
        return {"supported": True, "format": "vf-native-material-statistics.v1",
                "requires_plate_index": identity[0] == "bambu studio"}
    return {"supported": False, "format": None, "requires_plate_index": False}


def slice_local(target: dict[str, Any], input_path: str | Path, output_path: str | Path,
                workspace: str | Path, *, profile_path: str | Path, gcode_tool_path: str | Path,
                timeout: float = 300, plan_only: bool = False,
                include_statistics: bool = False,
                local_profile_mode: str | None = None,
                allow_newer_file: bool = False,
                plate_index: int | None = None) -> dict[str, Any]:
    """Delegate local slicing/validation to the existing G-code helper and profile.

    The profile must already be selected through the canonical fabrication route.
    No machine, nozzle, material, profile or replacement engine is invented here.
    ``gcode_tool_path`` is trusted service configuration, not a client-supplied
    module to execute. No upload or printer-control operation exists in this API.
    """
    timeout = native._number(timeout, "timeout", positive=True)
    compatibility = _version_gate_compatibility(target, input_path, allow_newer_file)
    identity = (str(target.get("name", "")).casefold(), str(target.get("version", "")))
    if plate_index is not None:
        if type(plate_index) is not int or plate_index < 1:
            raise native.NativeCliError("plate_index must be a positive 1-based integer")
        identity = (str(target.get("name", "")).casefold(), str(target.get("version", "")))
        if (identity not in {("bambu studio", "02.09.02.65"), ("orcaslicer", "2.5.2")}
                or native._target_mode(target) != "orca"
                or Path(input_path).suffix.lower() != ".3mf"):
            raise native.NativeCliError("plate_index is verified only for saved 3MF in Bambu Studio 02.09.02.65 or OrcaSlicer 2.5.2 with native instance labels")
    if not isinstance(plan_only, bool):
        raise native.NativeCliError("plan_only must be boolean")
    if not isinstance(include_statistics, bool):
        raise native.NativeCliError("include_statistics must be boolean")
    # Statistics support and labelled plate selection are independent.
    capability = statistics_capability(target)
    orca_statistics = capability["format"] == "orca_gcode_statistics_v1"
    material_statistics = capability["format"] == "vf-native-material-statistics.v1"
    if include_statistics and not capability["supported"]:
        raise native.NativeCliError("Native statistics unavailable for this exact version")
    if include_statistics and capability["requires_plate_index"] and plate_index is None:
        raise native.NativeCliError("Bambu material statistics require explicit plate_index")
    source, destination, run_dir, datadir, result = _prepare(target, input_path, output_path, workspace, ".gcode")
    result.update(method="existing_gcode_tool_native_slice", verification_scope="native_gcode_generation_and_existing_validator",
                  printer_sent=False, plan_only=plan_only)
    if compatibility is not None:
        result["version_compatibility"] = compatibility
    if plate_index is not None:
        result["plate_selection"] = {"requested_index": plate_index}
    try:
        statistics_destination = destination.with_suffix(".statistics.json")
        if include_statistics:
            if statistics_destination.exists():
                raise native.NativeCliError("Statistics output already exists; choose a new output path")
            result["statistics"] = {"status": "requested", "format": capability["format"]}
        helper_path = Path(gcode_tool_path).expanduser().resolve()
        helper = _load_gcode_tool(helper_path)
        profile_file = Path(profile_path).expanduser().resolve()
        profile = helper.load_profile(profile_file)
        expected_backend = "prusa-slicer" if native._target_mode(target) == "prusa" else "orcaslicer"
        if profile.backend != expected_backend:
            raise native.NativeCliError("Canonical profile backend does not match the selected native CLI family")
        inspection = helper.inspect_input(source)
        if include_statistics and identity == ("snapmaker orca", "2.4.2") and source.suffix.lower() == ".3mf":
            # Do not broadcast profiles: uncovered slots with unresolved saved density
            # produced zero mass despite positive extrusion in this exact native build.
            with zipfile.ZipFile(source) as archive:
                if "Metadata/project_settings.config" in archive.namelist():
                    saved = json.loads(archive.read("Metadata/project_settings.config"))
                    colors = saved.get("filament_colour")
                    densities = saved.get("filament_density")
                    if isinstance(colors, list) and colors:
                        count = len(colors)
                        explicit = len(profile.native_filaments)
                        unresolved = []
                        for index in range(explicit, count):
                            try:
                                density = float(densities[index])
                                valid = math.isfinite(density) and density > 0
                            except (TypeError, ValueError, IndexError, KeyError):
                                valid = False
                            if not valid:
                                unresolved.append(index + 1)
                        result["material_profile_preflight"] = {
                            "saved_slot_count": count, "explicit_profile_count": explicit,
                            "uncovered_unresolved_density_slots": unresolved,
                            "scope": "saved_project", "effective_density_verified": False}
                        if unresolved:
                            raise native.NativeCliError(
                                f"Snapmaker Orca 2.4.2: explicit positional filament profiles required "
                                f"for unresolved saved density slots {unresolved}; no automatic substitution")
        if inspection.already_sliced_bambu:
            raise native.NativeCliError("Existing G-code helper rejects an already-sliced G-code 3MF input")
        if inspection.needs_stl_conversion:
            raise native.NativeCliError("Use the existing fabrication conversion route before native slicing")
        result["implementation_reuse"] = {"path": str(helper_path), "sha256": native._sha256(helper_path),
            "functions": ["load_profile", "inspect_input", "build_backend_command", "generated_gcode_candidate", "validate_gcode_file"]}
        native_files = sorted(set((profile.native_config, *profile.native_settings, *profile.native_filaments)))
        result["profile"] = {"path": str(profile_file), "sha256": native._sha256(profile_file),
            "backend": profile.backend, "machine_name": profile.machine_name,
            "native_files": [{"path": p, "sha256": native._sha256(Path(p))} for p in native_files]}
        slice_dir = run_dir / "slice"
        slice_dir.mkdir()
        staged = slice_dir / "output.gcode"
        # Only a qualified empty-nozzle project gets a verified task-owned copy.
        slicer_input, nozzle_compatibility = _bambu_empty_nozzle_copy(target, source, run_dir, profile)
        if nozzle_compatibility is not None:
            result["bambu_nozzle_compatibility"] = nozzle_compatibility
        if identity == ("orcaslicer", "2.5.5") and not plan_only:
            from . import xplus5
            profile, compatibility = xplus5.prepare(profile, run_dir)
            if compatibility:
                result["xplus5_compatibility"] = compatibility
        from . import model_profiles
        if local_profile_mode is not None:
            if source.suffix.lower() != ".stl":
                raise native.NativeCliError("Local machine compatibility requires an explicit STL")
            profile, result["local_profile"] = model_profiles.prepare(target, profile, run_dir, local_profile_mode)
        if local_profile_mode == "ecc2_prime_in_bounds":
            from .stl_compat import stage
            slicer_input, result["stl_staging"] = stage(source, run_dir)
        # Reuse the real existing builder while binding the exact selected binary.
        argv = helper.build_backend_command(backend=profile.backend, executable=str(target["path"]),
                                             slicer_input=slicer_input, output=staged, profile=profile)
        override = []
        if identity == ("snapmaker orca", "2.4.3"):
            wrapper = json.loads(profile_file.read_text(encoding="utf-8-sig"))
            override = model_profiles.overhang_args(target, wrapper)
        if override:
            argv[1:1] = override
            result["native_cli_override"] = override
        if plate_index is not None:
            if argv.count("--slice") != 1 or argv[argv.index("--slice") + 1] != "0":
                raise native.NativeCliError("Existing native builder did not produce expected --slice 0 contract")
            argv[argv.index("--slice") + 1] = str(plate_index)
        if allow_newer_file:
            argv[1:1] = ["--allow-newer-file"]
        if not native._is_qidi(target):
            argv[1:1] = ["--datadir", str(datadir)]
        # Local-file export must not run a profile's optional external scripts
        # (which can send jobs elsewhere). This is a per-run native option only.
        argv[1:1] = ["--post-process", ""]
        result["post_processing"] = "disabled_for_this_local_export"
        if include_statistics and orca_statistics:
            argv[1:1] = ["--export-statistics"]
        if plan_only:
            result.update(status="planned", command=argv)
            return result
        result["execution"] = native._execute(argv, run_dir, "slice", timeout)
        if nozzle_compatibility is not None:
            nozzle_compatibility["staged_input_unchanged"] = (
                slicer_input.is_file() and native._sha256(slicer_input) ==
                nozzle_compatibility["staged_artifact"]["sha256"])
            if not nozzle_compatibility["staged_input_unchanged"]:
                raise native.NativeCliError("Bambu nozzle compatibility copy changed during slicing")
        if result["execution"]["status"] != "completed":
            result["error"] = "Native local slicing failed"
            return result
        if plate_index is not None:
            if identity[0] == "bambu studio":
                candidate, selection = _selected_bambu_plate(slice_dir, plate_index)
            else:
                candidate, selection = _selected_orca_plate(slice_dir, source, plate_index)
            result["plate_selection"].update(selection)
        else:
            candidate = staged if staged.is_file() else helper.generated_gcode_candidate(staged, slicer_input, set())
        if candidate is None:
            result["error"] = "Native slicer produced no unambiguous plain G-code output"
            result["native_artifacts"] = [str(p) for p in slice_dir.iterdir() if p.is_file()]
            return result
        if result.get("stl_staging") and native._sha256(slicer_input) != result["stl_staging"]["sha256"]:
            raise native.NativeCliError("Staged STL changed during slicing")
        if "local_profile" in result:
            staged_machine = result["local_profile"]
            if native._sha256(Path(staged_machine["path"])) != staged_machine["sha256"]:
                raise native.NativeCliError("Local machine copy changed during slicing")
        if override:
            with candidate.open("rb") as handle:
                handle.seek(max(0, candidate.stat().st_size - 1024 * 1024))
                lines = handle.read().splitlines()
            expected = ("; overhang_totally_speed = " + override[1]).encode("ascii")
            if [line for line in lines if line.startswith(b"; overhang_totally_speed = ")] != [expected]:
                raise native.NativeCliError("Snapmaker G-code did not confirm the explicit overhang speed")
        result["validation"] = helper.validate_gcode_file(candidate, profile)
        _recognize_startup_clearance(result, profile_file, candidate)
        if "xplus5_compatibility" in result:
            info = result["xplus5_compatibility"]
            if info["copied"] and native._sha256(Path(info["path"])) != info["sha256"]:
                raise native.NativeCliError("Staged X-Plus 5 profile changed during slicing")
            xplus5.recognize(result, candidate)
        if include_statistics and material_statistics:
            files = list(slice_dir.glob("*.gcode"))
            if len(files) != 1 or files[0] != candidate or candidate.is_symlink():
                raise native.NativeCliError("Material statistics require one unambiguous native G-code output")
            if not result["validation"].get("ok"):
                raise native.NativeCliError("Material statistics require validated G-code")
            report = slice_dir / "result.json" if identity[0] == "bambu studio" else None
            statistics = _read_material_statistics(target, candidate, native_result_path=report, plate_index=plate_index)
            statistics_source = slice_dir / "normalized-material.statistics.json"
            statistics_source.write_text(json.dumps(statistics, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")
            result["statistics"].update(version=statistics["version"], generator=statistics["generator"],
                summary=statistics, source_gcode_sha256=native._sha256(candidate),
                native_result_sha256=native._sha256(report) if report is not None else None)
        if include_statistics and orca_statistics:
            if not result["validation"].get("ok"):
                raise native.NativeCliError("Native statistics require validated G-code")
            # Validate the native sidecar before publishing either output.
            statistics_source = candidate.with_suffix(".statistics.json")
            statistics = _read_native_statistics(statistics_source)
            if identity == ("orcaslicer", "2.5.5") and statistics["generator"] != "OrcaSlicer 2.5.5":
                raise native.NativeCliError("Native statistics generator differs from selected OrcaSlicer")
        if include_statistics:
            # Do not expose validated outputs if their recorded inputs have
            # already changed during native execution or statistics parsing.
            if not source.is_file() or native._sha256(source) != result["input"]["sha256"]:
                raise native.NativeCliError("Source hash changed before statistics publication")
            result["profile_unchanged"] = (
                profile_file.is_file() and native._sha256(profile_file) == result["profile"]["sha256"]
                and all(Path(p["path"]).is_file() and native._sha256(Path(p["path"])) == p["sha256"]
                        for p in result["profile"]["native_files"]))
            if not result["profile_unchanged"]:
                raise native.NativeCliError("Profile files changed before statistics publication")
            result["artifact"], statistics_artifact = _publish_statistics_pair(
                candidate, destination, statistics_source, statistics_destination)
        else:
            result["artifact"] = _publish(candidate, destination)
        result["status"] = "verified" if result["validation"].get("ok") else "validation_failed"
        if include_statistics and material_statistics:
            result["statistics"].update(status="verified", artifact=statistics_artifact,
                limitations=["Material estimates from native artifacts, not measured print consumption.",
                             "Unknown material partitions remain null; no inferred purge/tower mass."])
        if include_statistics and orca_statistics:
            # Native gcode_statistics_path replaces the emitted G-code extension.
            # Retain the exact native JSON bytes; summary fields keep native names.
            result["statistics"].update(
                status="verified", artifact=statistics_artifact,
                version=statistics["version"], generator=statistics["generator"],
                units=statistics["units"], summary=statistics["summary"],
                layer_record_count=len(statistics["layers"]), object_record_count=len(statistics["objects"]),
                limitations=["Native estimated time/material metrics; no physical print was executed.",
                             "Native layer and feature meanings are preserved; this is not the full OrcaMCP get_print_estimate contract."])
        result["profile_unchanged"] = native._sha256(profile_file) == result["profile"]["sha256"] and all(
            Path(p["path"]).is_file() and native._sha256(Path(p["path"])) == p["sha256"] for p in result["profile"]["native_files"])
        if not result["profile_unchanged"]:
            result.update(status="failed", error="Profile files changed during slicing")
        return result
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        result.update(status="failed", error=str(error))
        return result
    finally:
        _finish(result, source, run_dir)


def _material_require(ok, msg):
    if not ok:
        raise ValueError(msg)

def _material_number(x):
    _material_require(type(x) in (int, float) and math.isfinite(x) and (x >= 0), 'invalid numeric metric')
    return x

def _material_bambu(n, plate, expected_weight):
    _material_require(n['return_code'] == 0 and n['plate_index'] == plate and (len(n['sliced_plates']) == 1), 'native plate mismatch')
    a = n['sliced_plates'][0]
    _material_require(a['id'] == plate, 'native plate id mismatch')
    rows = []
    ids = set()
    for x in a['filaments']:
        i = x['id']
        _material_require(type(i) is int and i > 0 and (i not in ids), 'invalid or duplicate slot')
        ids.add(i)
        total = _material_number(x['total_used_g'])
        main = _material_number(x['main_used_g'])
        _material_require(main <= total + 1e-05, 'main mass exceeds total')
        rows.append(dict(slot=i, profile_id=x['filament_id'], total_g=total, model_plus_support_g=main, other_g=max(0, total - main), model_g=None, support_g=None, flush_g=None, prime_tower_g=None))
    _material_require(bool(rows) and abs(sum((x['total_g'] for x in rows)) - expected_weight) <= 0.015, 'aggregate mass mismatch')
    times = {k: _material_number(v) for k, v in a.get('feature_type_times', {}).items()}
    count = a['filament_change_times']
    _material_require(type(count) is int and count >= 0, 'invalid change count')
    return dict(filaments=sorted(rows, key=lambda x: x['slot']), feature_time_s=times, native_flush_change_count=count, layer_count=None)

def _material_vector(t, k):
    m = re.findall('^;\\s*' + re.escape(k) + '\\s*=\\s*([^\\r\\n]+)$', t, re.M)
    _material_require(len(m) == 1, 'missing/ambiguous ' + k)
    values = []
    for x in m[0].split(','):
        _material_require(bool(re.fullmatch('\\s*(?:\\d+(?:\\.\\d*)?|\\.\\d+)\\s*', x)), 'malformed vector ' + k)
        values.append(_material_number(float(x)))
    return values

def _material_snap(t):
    l = _material_vector(t, 'filament used [mm]')
    v = _material_vector(t, 'filament used [cm3]')
    w = _material_vector(t, 'filament used [g]')
    _material_require(len(l) == len(v) and 0 < len(w) <= len(l), 'vector length mismatch')
    _material_require(all((x == 0 and y == 0 for x, y in zip(l[len(w):], v[len(w):]))), 'missing active weight')
    w = w + [0.0] * (len(l) - len(w))
    a = t.split('; CONFIG_BLOCK_START')
    _material_require(len(a) == 2 and a[1].count('; CONFIG_BLOCK_END') == 1, 'missing/ambiguous config')
    c = a[1].split('; CONFIG_BLOCK_END')[0]
    d = _material_vector(c, 'filament_diameter')
    rho = _material_vector(c, 'filament_density')
    _material_require(len(d) == len(rho) and len(d) >= len(l), 'missing slot profile')
    rows = []
    for i, (ll, vv, ww) in enumerate(zip(l, v, w)):
        _material_require(d[i] > 0 and rho[i] > 0, 'invalid material profile')
        volume = vv * 1000
        _material_require(abs(volume - ll * math.pi * (d[i] / 2) ** 2) <= 5.05, 'length/volume mismatch')
        _material_require(abs(ww - volume * rho[i] / 1000) <= 0.0051 + 5.05 * rho[i] / 1000, 'mass/volume mismatch')
        rows.append(dict(slot=i + 1, length_mm=ll, volume_mm3=volume, total_g=ww, model_plus_support_g=None, flush_g=None, prime_tower_g=None))
    total = _material_vector(t, 'total filament used [g]')
    _material_require(len(total) == 1 and abs(sum(w) - total[0]) <= 0.0051 * (len(w) + 1), 'aggregate mass mismatch')
    return dict(filaments=rows, weight_g=total[0], volume_precision_mm3=10)

def _read_material_statistics(target, gcode_path, *, native_result_path=None, plate_index=None):
    """Normalize version-pinned native material metrics; no unsupported partition inference."""
    identity=(str(target.get("name","")).casefold(),str(target.get("version","")))
    text=Path(gcode_path).read_text(encoding="utf-8")
    if identity==("snapmaker orca","2.4.2"):
        data=_material_snap(text)
        return dict(schema="vf-native-material-statistics.v1", generator=identity[0],
                    version=identity[1], **data)
    if identity!=("bambu studio","02.09.02.65"):
        raise ValueError("Unverified material statistics generator/version")
    if type(plate_index) is not int or plate_index<1 or native_result_path is None:
        raise ValueError("Bambu material statistics require explicit plate and native result")
    def no_duplicates(pairs):
        result={}
        for k,v in pairs:
            _material_require(k not in result,"Duplicate JSON key in native result")
            result[k]=v
        return result
    raw=json.loads(Path(native_result_path).read_text(encoding="utf-8-sig"),object_pairs_hook=no_duplicates)
    def header(key):
        matches=re.findall(r"^;\s*"+re.escape(key)+r"\s*:\s*([^\r\n]+)$",text,re.M)
        _material_require(len(matches)==1,"Missing/ambiguous Bambu "+key)
        return [_material_number(float(v.strip())) for v in matches[0].split(",")]
    lengths=header("total filament length [mm]")
    volumes=header("total filament volume [cm^3]") # this pinned writer emits mm3
    weights=header("total filament weight [g]")
    _material_require(len(lengths)==len(volumes)==len(weights)>0,"Bambu vector length mismatch")
    data=_material_bambu(raw,plate_index,sum(weights))
    seen=set()
    for row in data["filaments"]:
        i=row["slot"]-1
        _material_require(i<len(weights),"Bambu slot outside header")
        _material_require(abs(row["total_g"]-weights[i])<=0.0051,"Bambu per-slot weight mismatch")
        seen.add(i)
        row.update(length_mm=lengths[i],volume_mm3=volumes[i])
    _material_require(all(i in seen or (lengths[i]==volumes[i]==weights[i]==0)
                          for i in range(len(weights))),"Bambu active slot missing from result")
    return dict(schema="vf-native-material-statistics.v1",generator=identity[0],
                version=identity[1],plate_index=plate_index,
                weight_g=sum(row["total_g"] for row in data["filaments"]),**data)
