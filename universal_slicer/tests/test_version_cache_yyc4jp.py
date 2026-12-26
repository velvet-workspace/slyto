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
_CANONICAL = "3D/3dmodel.model"
_GAP_MEMBER = "3d/3DMODEL.MODEL"
_MIXED_MEMBER = "3D/3DMODEL.MODEL"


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
        self.workspace = (self.root / "workspace")
        self.workspace.mkdir()
        self.target = {"id": "o1", "name": "OrcaSlicer", "version": "unknown",
                       "path": str(self.app), "installation_root": str(self.install)}

    def _artifact(self, name, members, version="2.3.1"):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for member in members:
                archive.writestr(member, _model_xml(version))
        path = (self.workspace / name)
        path.write_bytes(buffer.getvalue())
        return path.resolve()

    def _report_dict(self, artifact, version="2.3.1"):
        return {
            "schema": _SCHEMA,
            "slicer_id": "o1",
            "status": "completed",
            "exit_code": 0,
            "input_unchanged": True,
            "binary_unchanged": True,
            "version": version,
            "version_source": _SOURCE,
            "argv": [str(self.app)],
            "binary_identity": [
                {"path": str(self.app), "sha256": module._sha256(self.app)},
                {"path": str(self.dll), "sha256": module._sha256(self.dll)},
            ],
            "artifact": {"path": str(artifact), "sha256": module._sha256(artifact)},
        }

    def _write_report(self, name, artifact, version="2.3.1"):
        path = (self.workspace / name).resolve()
        path.write_text(json.dumps(self._report_dict(artifact, version)), encoding="utf-8")
        return path

    def _manifest(self, reports):
        manifest = {"reports": [str(path) for path in reports]}
        (self.workspace / "version-evidence.json").write_text(json.dumps(manifest), encoding="utf-8")

    def _enrich(self):
        inventory = {"installations": [self.target], "warnings": []}
        module.enrich_native_version_evidence(inventory, self.workspace)
        return inventory

    def _recorded_member_is_readable(self, artifact, recorded):
        with zipfile.ZipFile(artifact) as archive:
            names = archive.namelist()
            self.assertIn(recorded, names)
            self.assertEqual(archive.read(recorded), _model_xml("2.3.1").encode("utf-8"))
            return names

    def test_mixed_case_member_readback_records_exact_spelling(self):
        artifact = self._artifact("mixed.3mf", [_GAP_MEMBER])
        report = self._write_report("report.json", artifact)
        self._manifest([report])

        inventory = self._enrich()

        recorded = self.target["version_evidence"]["metadata_member"]
        names = self._recorded_member_is_readable(artifact, recorded)
        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(recorded, _GAP_MEMBER)
        self.assertNotEqual(recorded, _CANONICAL)
        self.assertNotIn(_CANONICAL, names)
        self.assertEqual(inventory["warnings"], [])

    def test_mixed_case_member_distinct_from_casefold_and_canonical(self):
        artifact = self._artifact("mixed-upper.3mf", [_MIXED_MEMBER])
        report = self._write_report("report.json", artifact)
        self._manifest([report])
        folded = _MIXED_MEMBER.casefold()

        version, path, member = module._validate(
            self._report_dict(artifact), self.target, self.workspace)
        inventory = self._enrich()

        recorded = self.target["version_evidence"]["metadata_member"]
        names = self._recorded_member_is_readable(artifact, recorded)
        self.assertEqual(version, "2.3.1")
        self.assertEqual(path.resolve(), artifact)
        self.assertEqual(member, _MIXED_MEMBER)
        self.assertEqual(recorded, _MIXED_MEMBER)
        self.assertNotEqual(recorded, folded)
        self.assertNotEqual(recorded, _CANONICAL)
        self.assertNotIn(_CANONICAL, names)
        self.assertNotIn(folded, names)
        self.assertEqual(inventory["warnings"], [])

    def test_canonical_spelling_is_unchanged(self):
        artifact = self._artifact("canonical.3mf", [_CANONICAL])
        report = self._write_report("report.json", artifact)
        self._manifest([report])

        version, path, member = module._validate(
            self._report_dict(artifact), self.target, self.workspace)
        inventory = self._enrich()

        recorded = self.target["version_evidence"]["metadata_member"]
        self._recorded_member_is_readable(artifact, recorded)
        self.assertEqual(version, "2.3.1")
        self.assertEqual(path.resolve(), artifact)
        self.assertEqual(member, _CANONICAL)
        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(recorded, _CANONICAL)
        self.assertEqual(inventory["warnings"], [])

    def test_ambiguous_root_members_still_warn(self):
        artifact = self._artifact("ambiguous.3mf", [_CANONICAL, _GAP_MEMBER])
        report = self._write_report("report.json", artifact)
        self._manifest([report])

        inventory = self._enrich()

        self.assertEqual(self.target["version"], "unknown")
        self.assertNotIn("version_evidence", self.target)
        self.assertEqual(len(inventory["warnings"]), 1)
        self.assertIn("one root model", inventory["warnings"][0])
        self.assertIn(str(report), inventory["warnings"][0])
