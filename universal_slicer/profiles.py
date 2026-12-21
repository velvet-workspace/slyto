"""Selected OEM profiles through the existing SliceCraft and fabrication loaders.

Inheritance and per-key provenance remain owned by SliceCraft. Wrapper validation
is owned by the canonical G-code helper, while scalar/bed parsing is reused from
vf_cad.py. Only new files beneath the task workspace are written here.
"""
from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path
import shutil
import sys
import uuid

from . import native_cli as native
from .native_exports import _load_gcode_tool


CORE = Path(__file__).resolve().parent


def _gcode_tool():
    path = CORE / "gcode_tool.py"
    return _load_gcode_tool(path), path


def _cad_helpers():
    path = CORE / "cad_profile_helpers.py"
    key = "_velvet_existing_profile_cad_" + native._sha256(path)[:16]
    if key not in sys.modules:
        spec = importlib.util.spec_from_file_location(key, path)
        if spec is None or spec.loader is None:
            raise native.NativeCliError("The canonical vf_cad.py profile helpers are unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not all(callable(getattr(module, name, None)) for name in ("bed_size", "scalar")):
            raise native.NativeCliError("The canonical vf_cad.py lacks profile helpers")
        sys.modules[key] = module
    return sys.modules[key], path


def _file(path):
    path = Path(path).expanduser().resolve()
    return {"path": str(path), "sha256": native._sha256(path)}


def load_selected_profile(profile_path, target) -> dict:
    """Return native target fields without mutating the target or source profiles."""
    helper, helper_path = _gcode_tool()
    path = Path(profile_path).expanduser().resolve()
    profile = helper.load_profile(path)
    expected_backend = "prusa-slicer" if native._target_mode(target) == "prusa" else "orcaslicer"
    if profile.backend != expected_backend:
        raise native.NativeCliError("Canonical profile backend does not match the selected native CLI family")
    fields = {"profile_path": str(path), "native_config": profile.native_config,
              "native_settings": list(profile.native_settings),
              "native_filaments": list(profile.native_filaments)}
    native.profile_args({**target, **fields})
    wrapper = json.loads(path.read_text(encoding="utf-8-sig"))
    files = dict.fromkeys((profile.native_config, *profile.native_settings, *profile.native_filaments))
    fields["selected_profile"] = {
        **_file(path), "backend": profile.backend, "machine_name": profile.machine_name,
        "bed_size_mm": list(profile.bed_size_mm), "z_height_mm": profile.z_height_mm,
        "filament_type": profile.filament_type, "nozzle_temp_c": profile.nozzle_temp_c,
        "bed_temp_c": profile.bed_temp_c, "native_files": [_file(p) for p in files],
        "source_provenance": wrapper.get("velvetos", {}),
        "implementation_reuse": {**_file(helper_path), "functions": ["load_profile"]},
    }
    return fields


def _resolved_default(row, label):
    if not isinstance(row, dict) or row.get("status") != "resolved" or row.get("error") is not None:
        raise native.NativeCliError(f"OEM {label} is not resolved: {json.dumps(row, ensure_ascii=False)}")
    resolution = row.get("resolution")
    if not isinstance(resolution, dict) or not isinstance(resolution.get("profile"), dict):
        raise native.NativeCliError(f"OEM {label} did not return a resolved profile")
    name = row.get("name")
    if not isinstance(name, str) or not name.strip() or resolution["profile"].get("name") != name:
        raise native.NativeCliError(f"OEM {label} has inconsistent profile identity")
    return resolution


def _resolve_selected(provider, manifest, category, name):
    resolution = provider.call("profiles_resolve", {"manifest": str(manifest), "category": category, "name": name})
    if not isinstance(resolution, dict) or not isinstance(resolution.get("profile"), dict):
        raise native.NativeCliError(f"SliceCraft did not return a resolved {category} profile")
    if resolution.get("name") != name or resolution["profile"].get("name") != name:
        raise native.NativeCliError(f"Resolved {category} does not match the explicit OEM selection")
    return resolution


def _write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _normalize_oem_manifest(manifest, workspace):
    """Copy an OEM tree only when identical repeated catalog rows need removal.

    This adapts a malformed catalog to the existing SliceCraft validator. It
    does not resolve or change profile inheritance, names, values or subpaths.
    Nonidentical rows sharing a name remain an explicit error.
    """
    original = _file(manifest)
    if manifest.stat().st_size > 8 * 1024 * 1024:
        raise native.NativeCliError("OEM manifest exceeds the existing SliceCraft 8 MiB limit")
    document = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict):
        raise native.NativeCliError("OEM manifest must be a JSON object")
    normalized = dict(document)
    removed = []
    for group in ("machine_model_list", "machine_list", "process_list", "filament_list"):
        entries = document.get(group)
        if not isinstance(entries, list):
            raise native.NativeCliError(f"OEM manifest {group} must be a catalog list")
        seen, kept = {}, []
        for index, row in enumerate(entries):
            if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip():
                raise native.NativeCliError(f"OEM manifest {group} contains an invalid profile name")
            name = row["name"]
            if name in seen:
                retained_index, retained = seen[name]
                if row != retained:
                    raise native.NativeCliError(f"OEM manifest has conflicting duplicate {group} name: {name}")
                removed.append({"group": group, "removed_index": index,
                                "retained_index": retained_index, "row": row})
            else:
                seen[name] = (index, row)
                kept.append(row)
        normalized[group] = kept
    if not removed:
        return manifest, {"applied": False, "original_manifest": original}, []

    source_root = manifest.with_suffix("")
    if not source_root.is_dir():
        raise native.NativeCliError("OEM vendor directory is missing beside its manifest")
    if source_root.is_symlink() or getattr(source_root, "is_junction", lambda: False)():
        raise native.NativeCliError("OEM overlay requires an ordinary vendor directory, not a link")
    files, total_bytes = [], 0
    for source in source_root.rglob("*"):
        if source.is_symlink() or getattr(source, "is_junction", lambda: False)():
            raise native.NativeCliError("OEM overlay does not copy linked files or directories")
        if source.is_file():
            files.append(source)
            total_bytes += source.stat().st_size
            if len(files) > 5000 or total_bytes > 300 * 1024 * 1024:
                raise native.NativeCliError("OEM overlay exceeds its bounded file/byte budget")
    overlay = Path(workspace).expanduser().resolve() / "profile-inputs" / uuid.uuid4().hex
    overlay.mkdir(parents=True)
    vendor = overlay / source_root.name
    vendor.mkdir()
    copied = []
    for source in sorted(files):
        relative = source.relative_to(source_root)
        destination = vendor / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        before = _file(source)
        shutil.copyfile(source, destination)
        if native._sha256(destination) != before["sha256"]:
            raise native.NativeCliError("OEM profile copy changed during overlay preparation")
        copied.append({**before, "relative_path": relative.as_posix(), "overlay_path": str(destination),
                       "bytes": destination.stat().st_size})
    output = overlay / manifest.name
    _write_json(output, normalized)
    summary = {"applied": True, "method": "exact_duplicate_catalog_row_overlay",
               "original_manifest": original, "normalized_manifest": _file(output),
               "native_oem_directory": str(source_root), "overlay_directory": str(overlay),
               "removed_rows": removed, "copied_file_count": len(copied),
               "copied_bytes": total_bytes, "inheritance_resolver": "unchanged_slicecraft"}
    receipt = overlay / "normalization.json"
    _write_json(receipt, {**summary, "source_files": copied})
    summary["source_file_provenance"] = _file(receipt)
    if native._sha256(manifest) != original["sha256"] or any(
            native._sha256(Path(row["path"])) != row["sha256"] for row in copied):
        raise native.NativeCliError("An installed OEM source changed during overlay preparation")
    return output, summary, copied


def create_oem_profile(provider, manifest, machine, workspace, process=None, filaments=None) -> dict:
    """Materialize explicitly selected OEM profiles through unchanged SliceCraft.

    The service checks that the manifest belongs to the selected installation.
    Omitted process/filament selections require resolved declared defaults. An
    explicit filament list is the entire ordered slot selection. No alternate
    machine, process, material or temperature is chosen when resolution fails.
    """
    if not isinstance(machine, str) or not machine.strip():
        raise native.NativeCliError("An explicit OEM machine profile name is required")
    if process is not None and (not isinstance(process, str) or not process.strip()):
        raise native.NativeCliError("An explicit OEM process selection must be a nonempty profile name")
    if filaments is not None and (not isinstance(filaments, list) or not filaments
            or any(not isinstance(name, str) or not name.strip() for name in filaments)):
        raise native.NativeCliError("Explicit OEM filaments must be a nonempty ordered list of profile names")
    explicit_overrides = {"process": process, "filaments": list(filaments) if filaments is not None else None}
    manifest = Path(manifest).expanduser().resolve()
    manifest_evidence = _file(manifest)
    helper, helper_path = _gcode_tool()
    cad, cad_path = _cad_helpers()
    resolver_manifest, normalization, original_files = _normalize_oem_manifest(manifest, workspace)
    resolved = _resolve_selected(provider, resolver_manifest, "machine", machine)
    defaults = provider.call("profiles_defaults", {"manifest": str(resolver_manifest), "machine": machine})
    machine_data = resolved["profile"]
    if not isinstance(defaults, dict) or defaults.get("machine") != machine:
        raise native.NativeCliError("OEM defaults do not match the explicit machine selection")
    process_resolution = (_resolve_selected(provider, resolver_manifest, "process", process) if process is not None
                          else _resolved_default(defaults.get("process"), "process default"))
    filament_block = defaults.get("filaments")
    if filaments is None:
        if (not isinstance(filament_block, dict) or filament_block.get("status") != "declared"
                or not isinstance(filament_block.get("slots"), list) or not filament_block["slots"]):
            raise native.NativeCliError("OEM machine does not declare a resolved filament list")
        slots = filament_block["slots"]
        filament_resolutions = []
        for index, slot in enumerate(slots):
            resolution = _resolved_default(slot, f"filament slot {index}")
            if slot.get("index") != index:
                raise native.NativeCliError("OEM filament slot order is inconsistent")
            filament_resolutions.append(resolution)
    else:
        # Repeated names are distinct requested slots, but need one resolution.
        by_name = {}
        for name in filaments:
            if name not in by_name:
                by_name[name] = _resolve_selected(provider, resolver_manifest, "filament", name)
        filament_resolutions = [by_name[name] for name in filaments]
        slots = [{"index": index, "name": name, "status": "resolved", "resolution": resolution}
                 for index, (name, resolution) in enumerate(zip(filaments, filament_resolutions))]

    def declared_row(row):
        return {key: row[key] for key in ("index", "name", "status", "error") if key in row} if isinstance(row, dict) else row

    declared_defaults = {"process": declared_row(defaults.get("process")),
                         "filaments": ({"status": filament_block.get("status"),
                                        "slots": [declared_row(slot) for slot in filament_block.get("slots", [])]}
                                       if isinstance(filament_block, dict) and isinstance(filament_block.get("slots"), list)
                                       else filament_block)}
    selected_process = process_resolution["profile"]["name"]
    selected_filaments = [slot["name"] for slot in slots]

    def positive(value, label):
        value = cad.scalar(value)
        try:
            number = float(value) if not isinstance(value, bool) else math.nan
        except (TypeError, ValueError) as error:
            raise native.NativeCliError(f"OEM profile lacks a numeric {label}") from error
        if not math.isfinite(number) or number <= 0:
            raise native.NativeCliError(f"OEM {label} must be a positive finite number")
        return number

    width, depth = cad.bed_size(machine_data)
    bed = [positive(width, "bed width"), positive(depth, "bed depth")]
    height = positive(machine_data.get("printable_height"), "printable height")
    first_filament = filament_resolutions[0]["profile"]
    material = cad.scalar(first_filament.get("filament_type"))
    if not isinstance(material, str) or not material.strip():
        raise native.NativeCliError("OEM first filament lacks its declared material type")
    nozzle = positive(first_filament.get("nozzle_temperature"), "nozzle temperature")
    # Match the existing vf_cad.make_profiles selection, without inventing values.
    bed_temp = positive(cad.scalar(first_filament.get("hot_plate_temp"),
                                  cad.scalar(first_filament.get("textured_plate_temp"))), "bed temperature")

    resolutions = [resolved, process_resolution, *filament_resolutions]
    source_paths = dict.fromkeys([str(manifest), *[
        entry["path"] for resolution in resolutions for entry in resolution.get("chain", [])
        if isinstance(entry, dict) and isinstance(entry.get("path"), str)]])
    source_files = [_file(path) for path in source_paths]
    provenance = {"source": "installed_oem_profiles", "manifest": manifest_evidence,
                  "resolver_manifest": _file(resolver_manifest),
                  "manifest_normalization": normalization,
                  "machine_selection": machine, "provider": provider.provenance(),
                  "declared_defaults": declared_defaults,
                  "explicit_overrides": explicit_overrides,
                  "effective_selection": {"process": selected_process, "filaments": selected_filaments},
                  "commands": ["profiles_resolve", "profiles_defaults"],
                  "source_files": source_files,
                  "implementation_reuse": [
                      {**_file(helper_path), "functions": ["load_profile"]},
                      {**_file(cad_path), "functions": ["bed_size", "scalar"]}],
                  "compatibility": "not_evaluated", "native_execution": "not_tested"}
    directory = Path(workspace).expanduser().resolve() / "profiles" / uuid.uuid4().hex
    directory.mkdir(parents=True)
    machine_path, process_path = directory / "machine.json", directory / "process.json"
    filament_paths = [directory / f"filament-{index:03d}.json" for index in range(len(filament_resolutions))]
    _write_json(machine_path, machine_data)
    _write_json(process_path, process_resolution["profile"])
    for path, resolution in zip(filament_paths, filament_resolutions):
        _write_json(path, resolution["profile"])
    # SliceCraft already flattens inheritance and removes the inherits key while
    # retaining the complete chain and per-key source indices in these receipts.
    resolution_path = directory / "oem-resolution.json"
    _write_json(resolution_path, {"machine": resolved, "defaults": defaults,
                                 "explicit_overrides": explicit_overrides,
                                 "selected": {"process": process_resolution, "filaments": slots},
                                 "provenance": provenance})
    provenance["resolution_receipt"] = _file(resolution_path)
    provenance["filament_slots"] = [{"index": index, "name": slot["name"], "path": str(path)}
                                      for index, (slot, path) in enumerate(zip(slots, filament_paths))]
    provenance["validator_filament_slot"] = 0
    wrapper = {
        "backend": "orcaslicer", "native_config": str(machine_path),
        "native_settings": [str(machine_path), str(process_path)],
        "native_filaments": [str(path) for path in filament_paths],
        "machine": {"name": machine, "bed_size_mm": bed, "z_height_mm": height},
        "filament": {"type": material, "nozzle_temp_c": nozzle, "bed_temp_c": bed_temp},
        "velvetos": provenance,
    }
    wrapper_path = directory / "profile.json"
    _write_json(wrapper_path, wrapper)
    helper.load_profile(wrapper_path)
    if any(native._sha256(Path(row["path"])) != row["sha256"] for row in source_files):
        raise native.NativeCliError("An OEM source profile changed while its wrapper was being created")
    if native._sha256(manifest) != manifest_evidence["sha256"]:
        raise native.NativeCliError("OEM manifest changed during resolution")
    if any(native._sha256(Path(row["path"])) != row["sha256"] for row in original_files):
        raise native.NativeCliError("An installed OEM source changed during wrapper creation")
    return {"status": "created", "profile_path": str(wrapper_path), "profile": _file(wrapper_path),
            "machine": machine, "process": selected_process,
            "filaments": selected_filaments, "provenance": provenance,
            "source_profiles_unchanged": True}
