"""Enrich existing SliceCraft discovery with actual executables and versions.

Profile catalog versions are never treated as application versions. Unknown
applications remain visible with an unknown execution family.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
from pathlib import Path

from .providers import SliceCraft

APP_PATTERN = re.compile(r"orca|bambu|qidi|snapmaker|flash.?studio|flashprint|flashforge|prusa.?slicer|anycubic.*slicer|elegoo.*slicer|ultimaker|creality.?print|chitubox|lychee|ideamaker|superslicer|simplify3d", re.I)

EXECUTABLES = {
    "orca-slicer.exe": ("OrcaSlicer", "orca"),
    "bambu-studio.exe": ("Bambu Studio", "orca"),
    "qidi-studio.exe": ("QIDI Studio", "orca"),
    "qidistudio.exe": ("QIDI Studio", "orca"),
    "snapmaker-orca.exe": ("Snapmaker Orca", "orca"),
    "anycubicslicernext.exe": ("Anycubic Slicer Next", "orca"),
    "elegoo-slicer.exe": ("ElegooSlicer", "orca"),
    "orca-flashforge.exe": ("Orca-Flashforge", "orca"),
    "prusa-slicer-console.exe": ("PrusaSlicer", "prusa"),
    "prusa-slicer.exe": ("PrusaSlicer", "prusa"),
    "flash studio.exe": ("Flash Studio Desktop", "orca"),
    "flashprint.exe": ("FlashPrint", "unknown"),
}


def _windows_registry() -> list[dict]:
    import winreg
    records = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for key_name in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            try:
                key = winreg.OpenKey(hive, key_name)
            except OSError:
                continue
            with key:
                for index in range(winreg.QueryInfoKey(key)[0]):
                    try:
                        with winreg.OpenKey(key, winreg.EnumKey(key, index)) as entry:
                            data = {}
                            for field in ("DisplayName", "DisplayVersion", "InstallLocation", "DisplayIcon"):
                                try:
                                    data[field] = winreg.QueryValueEx(entry, field)[0]
                                except OSError:
                                    pass
                            if APP_PATTERN.search(data.get("DisplayName", "")):
                                records.append(data)
                    except OSError:
                        continue
    return records


def _normal(path: str) -> Path:
    if path.startswith("\\\\?\\"):
        path = path[4:]
    return Path(path).expanduser().resolve()


def _windows_file_versions(paths: list[str]) -> dict:
    """Read actual PE metadata once for portable apps missing registry versions."""
    if not paths:
        return {}
    command = """[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$paths = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$rows = foreach ($p in $paths) {
  $v = (Get-Item -LiteralPath $p -ErrorAction Stop).VersionInfo
  [pscustomobject]@{path=$p;product_version=$v.ProductVersion;file_version=$v.FileVersion;product_name=$v.ProductName}
}
ConvertTo-Json -InputObject @($rows) -Compress"""
    cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        input=json.dumps(paths), capture_output=True, text=True, encoding="utf-8", errors="strict", timeout=15, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return {str(_normal(row["path"])).casefold(): row for row in json.loads(cp.stdout or "[]")}


def discover(provider: SliceCraft, roots: list[str] | None = None) -> dict:
    warnings = []
    profile_result = {}
    if provider.available:
        try:
            provider_roots = list(roots or [])
            if os.name == "nt" and provider_roots:
                provider_roots += [os.environ.get("ProgramFiles", r"C:\Program Files"),
                                   os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                                   str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs")]
            profile_result = provider.call("slicers_discover", {"roots": provider_roots})
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            warnings.append(str(exc))
    candidates: dict[str, dict] = {}
    parents: set[Path] = set()
    for item in profile_result.get("installations", []):
        folder = _normal(item["installation_root"])
        parents.add(folder)
        candidates[str(folder).casefold()] = {"profile_root": item.get("profile_root"),
            "profile_manifests": [{"path": p["path"], "vendor": p["vendor"], "catalog_version": p.get("version"), "counts": p.get("counts")} for p in item.get("manifests", [])]}
    registry = _windows_registry() if os.name == "nt" else []
    for entry in registry:
        folder = entry.get("InstallLocation", "").strip('"')
        if not folder and entry.get("DisplayIcon"):
            icon = re.sub(r",-?\d+$", "", entry["DisplayIcon"]).strip('"')
            folder = str(Path(icon).parent)
        if folder and Path(folder).is_dir():
            p = Path(folder).resolve()
            parents.add(p)
            candidates.setdefault(str(p).casefold(), {}).update({
                "version": entry.get("DisplayVersion"), "name": entry.get("DisplayName"), "version_source": "windows_uninstall_registry"})
    standard = [Path(x) for x in (roots or [])]
    explicit = {p.resolve() for p in standard}
    if os.name == "nt":
        standard += [Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
                     Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                     Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs",
                     Path.home() / "Documents/VelvetPrintLab/tools"]
    elif platform.system() == "Darwin":
        standard += [Path("/Applications"), Path.home() / "Applications"]
    for parent in standard:
        if not parent.is_dir():
            continue
        if APP_PATTERN.search(parent.name) or (parent.resolve() in explicit and any((parent / name).is_file() for name in EXECUTABLES)):
            parents.add(parent.resolve())
        for child in parent.iterdir():
            if child.is_dir() and APP_PATTERN.search(child.name):
                parents.add(child.resolve())
                # Prusa3D and Flashforge have a single enclosing vendor folder.
                for nested in child.iterdir():
                    if nested.is_dir() and APP_PATTERN.search(nested.name):
                        parents.add(nested.resolve())
    installations = []
    seen = set()
    for folder in sorted(parents, key=str):
        files = list(folder.glob("*.exe"))
        if folder.suffix == ".app":
            files += list((folder / "Contents/MacOS").glob("*"))
        if any(p.name.casefold() == "prusa-slicer-console.exe" for p in files):
            files = [p for p in files if p.name.casefold() != "prusa-slicer.exe"]
        for exe in files:
            key = str(exe.resolve()).casefold()
            low = exe.name.casefold()
            if key in seen or not exe.is_file() or "uninst" in low or "crash" in low:
                continue
            known = EXECUTABLES.get(low)
            if not known and not APP_PATTERN.search(exe.stem):
                continue
            if "gcodeviewer" in low or "control_windows" in low:
                continue
            seen.add(key)
            meta = candidates.get(str(folder).casefold(), {})
            name, family = known or (folder.stem, "unknown")
            version = meta.get("version")
            version_source = meta.get("version_source", "not_verified")
            if folder.suffix == ".app":
                try:
                    info = plistlib.loads((folder / "Contents/Info.plist").read_bytes())
                    version = info.get("CFBundleShortVersionString") or info.get("CFBundleVersion")
                    version_source = "installed_bundle_info"
                except (OSError, ValueError):
                    pass
            installation_id = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-") + "-" + hashlib.sha256(key.encode()).hexdigest()[:8]
            installations.append({**meta, "id": installation_id, "slicer_id": installation_id,
                "name": name, "family": family, "path": str(exe.resolve()),
                "installation_root": str(folder), "version": version or "unknown",
                "version_source": version_source, "host": platform.node(),
                "process_paths": [str(exe.resolve())] + ([str(folder / "prusa-slicer.exe")] if low == "prusa-slicer-console.exe" and (folder / "prusa-slicer.exe").is_file() else []),
                "execution_verified": False, "state_scope": "discovery_only"})
    if os.name == "nt":
        try:
            versions = _windows_file_versions([i["path"] for i in installations if i["version"] == "unknown"])
            for item in installations:
                metadata = versions.get(item["path"].casefold(), {})
                value = metadata.get("product_version") or metadata.get("file_version")
                if value and re.fullmatch(r"\d+(?:[.,]\s*\d+){1,3}(?:[-+][A-Za-z0-9.]+)?", value.strip()):
                    item.update(version=value.strip().replace(", ", ".").replace(",", "."),
                                version_source="windows_file_version_resource", version_metadata=metadata)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            warnings.append("Portable executable version read failed: " + str(exc))
    return {"installations": installations, "warnings": warnings,
        "discovery_provider": "SliceCraft + native application metadata",
        "roots_searched": [str(p) for p in standard],
        "rejected_profile_manifests": profile_result.get("rejected_manifests", []),
        "discovery_is_execution_proof": False}


def instances(installations: list[dict]) -> list[dict]:
    if os.name != "nt":
        raise NotImplementedError("Process inspection is not implemented on this platform; absence has not been verified")
    command = "Get-Process | Where-Object { $_.Path } | Select-Object Id,Path,MainWindowTitle | ConvertTo-Json -Compress"
    cp = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    rows = json.loads(cp.stdout or "[]")
    if isinstance(rows, dict):
        rows = [rows]
    by_path = {str(Path(p).resolve()).casefold(): i for i in installations for p in i.get("process_paths", [i["path"]])}
    result = []
    for row in rows:
        target = by_path.get(str(Path(row.get("Path", "")).resolve()).casefold())
        if target:
            result.append({"pid": row["Id"], "slicer_id": target["id"], "path": row["Path"],
                "window_title": row.get("MainWindowTitle"), "owned_by_session": False,
                "project_state": "unavailable_without_live_interface"})
    return result
