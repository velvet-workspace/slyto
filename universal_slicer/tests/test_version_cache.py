"""Retained version evidence contracts; no native program is executed."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer.version_cache import enrich_native_version_evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VersionEvidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="slicer-version-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "task"
        self.workspace.mkdir()
        self.install = self.root / "installed-meaningless-folder-name"
        self.install.mkdir()
        self.exe, self.dll = self.install / "orca-slicer.exe", self.install / "OrcaSlicer.dll"
        self.exe.write_bytes(b"fake native launcher identity, never executed")
        self.dll.write_bytes(b"fake native DLL identity, never executed")
        self.artifact = self.workspace / "native-result.3mf"
        self.write_model('''<metadata name="Application">BambuStudio-02.06.00.51</metadata>
                           <metadata name="OrcaSlicer">2.4.2</metadata>''')
        self.target = {"id": "fixture-orca", "slicer_id": "fixture-orca", "name": "OrcaSlicer",
                       "version": "unknown", "version_source": "not_verified", "family": "orca",
                       "path": str(self.exe), "installation_root": str(self.install)}
        self.inventory = {"installations": [self.target], "warnings": []}
        self.report_path = self.workspace / "version.json"
        self.report = {"schema": "velvetos.universal_slicer.application_version_evidence.v1",
                       "slicer_id": "fixture-orca", "status": "completed", "exit_code": 0,
                       "input_unchanged": True, "binary_unchanged": True,
                       "version": "2.4.2", "version_source": "native_export_3mf_OrcaSlicer_metadata",
                       "argv": [str(self.exe), "--export-3mf", str(self.artifact)],
                       "binary_identity": [{"path": str(path), "sha256": sha(path)} for path in (self.exe, self.dll)],
                       "artifact": {"path": str(self.artifact), "sha256": sha(self.artifact)}}
        self.save_report()
        (self.workspace / "version-evidence.json").write_text(json.dumps({"reports": [str(self.report_path)]}), encoding="utf-8")

    def write_model(self, metadata):
        with zipfile.ZipFile(self.artifact, "w") as archive:
            archive.writestr("3D/3dmodel.model", '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                             + metadata + "</model>")

    def save_report(self):
        self.report_path.write_text(json.dumps(self.report), encoding="utf-8")

    def assert_rejected(self):
        enrich_native_version_evidence(self.inventory, self.workspace)
        self.assertEqual(self.target["version"], "unknown")
        self.assertNotIn("version_evidence", self.target)
        self.assertTrue(self.inventory["warnings"])

    def test_unknown_version_uses_own_metadata_and_matching_binary_identity(self):
        result = enrich_native_version_evidence(self.inventory, self.workspace)
        self.assertIs(result, self.inventory)
        self.assertEqual(self.target["version"], "2.4.2")
        self.assertEqual(self.target["version_source"], "native_export_3mf_OrcaSlicer_metadata")
        self.assertEqual(self.target["version_evidence"]["metadata_key"], "OrcaSlicer")
        self.assertEqual(Path(self.target["version_evidence"]["report_path"]).resolve(), self.report_path.resolve())
        self.assertEqual(self.inventory["warnings"], [])
        self.assertNotIn("execution_verified", self.target)

    def test_changed_main_dll_invalidates_old_version_evidence(self):
        self.dll.write_bytes(b"different native DLL after an application update")
        self.assert_rejected()
        self.assertIn("changed", self.inventory["warnings"][0])

    def test_changed_retained_artifact_invalidates_evidence(self):
        self.artifact.write_bytes(self.artifact.read_bytes() + b"modified")
        self.assert_rejected()
        self.assertIn("artifact hash", self.inventory["warnings"][0])

    def test_bambu_base_metadata_cannot_supply_an_orca_version(self):
        self.write_model('<metadata name="Application">BambuStudio-02.06.00.51</metadata>')
        self.report["artifact"]["sha256"] = sha(self.artifact)
        self.save_report()
        self.assert_rejected()
        self.assertIn("OrcaSlicer metadata", self.inventory["warnings"][0])

    def test_known_registry_or_pe_version_is_never_replaced(self):
        for source in ("windows_uninstall_registry", "windows_pe_file_version"):
            with self.subTest(source=source):
                self.target.update(version="2.5.2", version_source=source)
                before = copy.deepcopy(self.target)
                enrich_native_version_evidence(self.inventory, self.workspace)
                self.assertEqual(self.target, before)
        self.assertEqual(self.inventory["warnings"], [])

    def test_other_orca_family_brand_is_not_enriched(self):
        self.target["name"] = "Snapmaker Orca"
        before = copy.deepcopy(self.target)
        enrich_native_version_evidence(self.inventory, self.workspace)
        self.assertEqual(self.target, before)

    def test_outside_workspace_report_is_not_loaded(self):
        outside = self.root / "outside-version.json"
        outside.write_bytes(self.report_path.read_bytes())
        (self.workspace / "version-evidence.json").write_text(json.dumps({"reports": [str(outside)]}), encoding="utf-8")
        self.assert_rejected()
        self.assertIn("inside the task workspace", self.inventory["warnings"][0])

    def test_outside_workspace_artifact_is_not_accepted(self):
        outside = self.root / "outside-native.3mf"
        outside.write_bytes(self.artifact.read_bytes())
        self.report["artifact"]["path"] = str(outside)
        self.save_report()
        self.assert_rejected()
        self.assertIn("inside the task workspace", self.inventory["warnings"][0])


if __name__ == "__main__":
    unittest.main()
