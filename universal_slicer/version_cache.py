"""Recover unknown native versions from retained, unchanged execution evidence.

This cache never runs an application. It checks the executable and main DLL,
then rereads OrcaSlicer's own version metadata from its retained native 3MF.
Registry/PE versions and version strings belonging to other products are never
replaced. A version receipt is not a capability-execution claim.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile

from .native_cli import _sha256


_UNKNOWN = {"", "unknown", "unavailable", "unverified", "not_detected"}


def _workspace_file(value, workspace):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("Evidence paths must be absolute")
    path = Path(value).resolve(strict=True)
    if not path.is_relative_to(workspace) or not path.is_file():
        raise ValueError("Retained report and artifact must be files inside the task workspace")
    return path


def _validate(report, target, workspace):
    if not isinstance(report, dict) or report.get("schema") != "velvetos.universal_slicer.application_version_evidence.v1":
        raise ValueError("Unrecognized native version evidence schema")
    if (report.get("status") != "completed" or type(report.get("exit_code")) is not int
            or report["exit_code"] != 0 or report.get("input_unchanged") is not True
            or report.get("binary_unchanged") is not True):
        raise ValueError("Version evidence must retain a completed native run with unchanged input and binaries")
    version = report.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){2,3}", version):
        raise ValueError("Native OrcaSlicer version must be numeric")
    if report.get("version_source") != "native_export_3mf_OrcaSlicer_metadata":
        raise ValueError("Native version must originate from OrcaSlicer's own 3MF metadata")

    executable = Path(target["path"]).resolve(strict=True)
    installation = Path(target["installation_root"]).resolve(strict=True)
    argv = report.get("argv")
    if not isinstance(argv, list) or not argv or Path(argv[0]).resolve(strict=True) != executable:
        raise ValueError("Version evidence does not identify the selected executable")
    if not executable.is_relative_to(installation):
        raise ValueError("Selected executable is outside its installation root")
    identities = report.get("binary_identity")
    if not isinstance(identities, list):
        raise ValueError("Native executable and main DLL identities are required")
    checked = {}
    for row in identities:
        path = Path(row["path"]).resolve(strict=True)
        if not path.is_relative_to(installation) or not path.is_file():
            raise ValueError("A retained binary identity is outside the selected installation")
        if _sha256(path) != row.get("sha256"):
            raise ValueError("Native executable or main DLL changed since version execution")
        checked[path] = row["sha256"]
    main_dlls = [path for path in checked if path.name.casefold() == "orcaslicer.dll" and path.parent == executable.parent]
    if executable not in checked or len(main_dlls) != 1:
        raise ValueError("Exact selected executable and its sibling OrcaSlicer.dll must both be retained")

    artifact = report["artifact"]
    path = _workspace_file(artifact["path"], workspace)
    if _sha256(path) != artifact.get("sha256"):
        raise ValueError("Retained native 3MF artifact hash no longer matches")
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.casefold() == "3d/3dmodel.model"]
        if len(members) != 1:
            raise ValueError("Retained native 3MF must contain one root model")
        try:
            data = archive.read(members[0])
        except RuntimeError as error:
            raise ValueError(f"Retained native 3MF member {members[0]} cannot be read (encrypted or unsupported)") from error
        model = ET.fromstring(data)
    own_versions = {node.text for node in model if node.tag.rsplit("}", 1)[-1] == "metadata"
                    and node.get("name") == "OrcaSlicer"}
    if own_versions != {version}:
        raise ValueError("Retained 3MF OrcaSlicer metadata does not match the reported version")
    return version, path, members[0]


def enrich_native_version_evidence(inventory: dict, workspace: str | Path) -> dict:
    """Mutate/return inventory; optional cache failures become discovery warnings."""
    root = Path(workspace).expanduser().resolve()
    targets = {row.get("id", row.get("slicer_id")): row for row in inventory.get("installations", [])
               if str(row.get("name", "")).casefold() == "orcaslicer"
               and str(row.get("version") or "").casefold() in _UNKNOWN}
    manifest = root / "version-evidence.json"
    if not targets or not manifest.is_file():
        return inventory
    warnings = inventory.setdefault("warnings", [])
    try:
        manifest = _workspace_file(str(manifest), root)
        document = json.loads(manifest.read_text(encoding="utf-8-sig"))
        reports = document.get("reports")
        if not isinstance(reports, list):
            raise ValueError("version-evidence.json requires a reports list")
    except (OSError, ValueError, TypeError, AttributeError) as error:
        warnings.append("Native version evidence manifest rejected: " + str(error))
        return inventory
    for location in reports:
        try:
            report_path = _workspace_file(location, root)
            report = json.loads(report_path.read_text(encoding="utf-8-sig"))
            target = targets.get(report.get("slicer_id"))
            if target is None or str(target.get("version") or "").casefold() not in _UNKNOWN:
                continue
            version, artifact, metadata_member = _validate(report, target, root)
            target.update(version=version, version_source="native_export_3mf_OrcaSlicer_metadata",
                          version_evidence={"report_path": str(report_path), "report_sha256": _sha256(report_path),
                                            "artifact_path": str(artifact), "artifact_sha256": report["artifact"]["sha256"],
                                            "metadata_member": metadata_member, "metadata_key": "OrcaSlicer",
                                            "binary_identity": report["binary_identity"]})
        except (OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError, zipfile.BadZipFile) as error:
            warnings.append(f"Native version evidence rejected ({location}): {error}")
    return inventory
