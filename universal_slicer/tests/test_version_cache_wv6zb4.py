from universal_slicer import version_cache as module

import io
import json
from pathlib import Path
import tempfile
import textwrap
import unittest
import zipfile


_SCHEMA = "velvetos.universal_slicer.application_version_evidence.v1"
_SOURCE = "native_export_3mf_OrcaSlicer_metadata"
_CANONICAL_MEMBER = "3D/3dmodel.model"
_MIXED_CASE_MEMBER = "3d/3DMODEL.MODEL"


def _model_xml(version):
    return textwrap.dedent(f"""\
        <?xml version="1.0" encoding="UTF-8"?>
        <model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
            <metadata name="OrcaSlicer">{version}</metadata>
        </model>
        """)


class MetadataMemberSpellingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.install = self.root / "OrcaSlicer"
        self.install.mkdir()
        self.app = self.install / "orca-slicer.exe"
        self.dll = self.install / "OrcaSlicer.dll"
        self.app.write_bytes(b"app")
        self.dll.write_bytes(b"dll")
        self.workspace = (self.root / "workspace").resolve()
        self.workspace.mkdir()
        self.target = {
            "id": "o1",
            "name": "OrcaSlicer",
            "version": "unknown",
            "path": str(self.app.resolve()),
            "installation_root": str(self.install.resolve()),
        }

    def _artifact(self, name, members, version="2.3.1"):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for member in members:
                archive.writestr(member, _model_xml(version))
        path = (self.workspace / name).resolve()
        path.write_bytes(buffer.getvalue())
        return path

    def _report(self, name, artifact, version="2.3.1"):
        path = (self.workspace / name).resolve()
        report = {
            "schema": _SCHEMA,
            "slicer_id": "o1",
            "status": "completed",
            "exit_code": 0,
            "input_unchanged": True,
            "binary_unchanged": True,
            "version": version,
            "version_source": _SOURCE,
            "argv": [str(self.app.resolve())],
            "binary_identity": [
                {"path": str(self.app.resolve()), "sha256": module._sha256(self.app)},
                {"path": str(self.dll.resolve()), "sha256": module._sha256(self.dll)},
            ],
            "artifact": {"path": str(artifact.resolve()), "sha256": module._sha256(artifact)},
        }
        path.write_text(json.dumps(report), encoding="utf-8")
        return path, report

    def _manifest(self, reports):
        manifest = {"reports": [str(path.resolve()) for path in reports]}
        (self.workspace / "version-evidence.json").write_text(json.dumps(manifest), encoding="utf-8")

    def _enrich(self):
        inventory = {"installations": [self.target]}
        module.enrich_native_version_evidence(inventory, self.workspace)
        return inventory

    def test_mixed_case_member_readback_records_exact_spelling(self):
        artifact = self._artifact("mixed.3mf", [_MIXED_CASE_MEMBER])
        report_path, report = self._report("report-mixed.json", artifact)
        self._manifest([report_path])

        version, validated_path, member = module._validate(report, self.target, self.workspace)
        self.assertEqual(version, "2.3.1")
        self.assertEqual(validated_path.resolve(), artifact.resolve())
        self.assertEqual(member, _MIXED_CASE_MEMBER)

        inventory = self._enrich()
        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(self.target["version_source"], _SOURCE)
        self.assertEqual(self.target["version_evidence"]["metadata_member"], _MIXED_CASE_MEMBER)
        self.assertEqual(self.target["version_evidence"]["metadata_key"], "OrcaSlicer")
        self.assertEqual(Path(self.target["version_evidence"]["artifact_path"]).resolve(), artifact.resolve())
        self.assertEqual(Path(self.target["version_evidence"]["report_path"]).resolve(), report_path.resolve())
        self.assertEqual(inventory.get("warnings", []), [])
        with zipfile.ZipFile(artifact) as archive:
            self.assertIn(_MIXED_CASE_MEMBER, archive.namelist())
            self.assertNotIn(_CANONICAL_MEMBER, archive.namelist())

    def test_canonical_member_keeps_canonical_spelling(self):
        artifact = self._artifact("canonical.3mf", [_CANONICAL_MEMBER])
        report_path, report = self._report("report-canonical.json", artifact)
        self._manifest([report_path])

        version, validated_path, member = module._validate(report, self.target, self.workspace)
        self.assertEqual(version, "2.3.1")
        self.assertEqual(validated_path.resolve(), artifact.resolve())
        self.assertEqual(member, _CANONICAL_MEMBER)

        inventory = self._enrich()
        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(self.target["version_evidence"]["metadata_member"], _CANONICAL_MEMBER)
        self.assertEqual(Path(self.target["version_evidence"]["artifact_path"]).resolve(), artifact.resolve())
        self.assertEqual(inventory.get("warnings", []), [])

    def test_ambiguous_matching_roots_still_warn(self):
        artifact = self._artifact("ambiguous.3mf", [_CANONICAL_MEMBER, _MIXED_CASE_MEMBER])
        report_path, _report = self._report("report-ambiguous.json", artifact)
        self._manifest([report_path])

        inventory = self._enrich()
        self.assertEqual(self.target["version"], "unknown")
        self.assertNotIn("version_evidence", self.target)
        self.assertEqual(len(inventory["warnings"]), 1)
        warning = inventory["warnings"][0]
        self.assertIn(str(report_path.resolve()), warning)
        self.assertIn("one root model", warning)
        self.assertIn("Native version evidence rejected", warning)
