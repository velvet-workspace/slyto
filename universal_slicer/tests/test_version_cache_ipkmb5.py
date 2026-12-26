from universal_slicer import version_cache as module

import io
import json
from pathlib import Path
import tempfile
import textwrap
import types
import unittest
from unittest import mock
import zipfile


_SCHEMA = "velvetos.universal_slicer.application_version_evidence.v1"
_SOURCE = "native_export_3mf_OrcaSlicer_metadata"


def _model_xml(version):
    return textwrap.dedent(f"""\
        <?xml version="1.0" encoding="UTF-8"?>
        <model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
            <metadata name="OrcaSlicer">{version}</metadata>
        </model>
        """)


class _EncryptedArchive:
    """Stands in for a 3MF whose model member cannot be decrypted."""

    def __init__(self, path):
        self._archive = zipfile.ZipFile(path)

    def __enter__(self):
        return self

    def __exit__(self, *details):
        self._archive.close()
        return False

    def namelist(self):
        return self._archive.namelist()

    def read(self, name):
        raise RuntimeError(f"{name} is encrypted")


def _zip_module(encrypted):
    """Fake zipfile module: the artifact at `encrypted` fails on read, others open normally."""
    real_zip = zipfile.ZipFile

    def open_archive(path, *args, **kwargs):
        if Path(path).resolve() == encrypted:
            return _EncryptedArchive(path)
        return real_zip(path, *args, **kwargs)

    return types.SimpleNamespace(ZipFile=open_archive, BadZipFile=zipfile.BadZipFile)


class EnrichNativeVersionEvidenceTests(unittest.TestCase):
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
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.target = {"id": "o1", "name": "OrcaSlicer", "version": "unknown",
                       "path": str(self.app), "installation_root": str(self.install)}

    def _artifact(self, name, version="2.3.1"):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("3D/3dmodel.model", _model_xml(version))
        path = self.workspace / name
        path.write_bytes(buffer.getvalue())
        return path

    def _report(self, name, artifact, version="2.3.1"):
        path = self.workspace / name
        report = {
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
        path.write_text(json.dumps(report), encoding="utf-8")
        return path

    def _manifest(self, reports):
        manifest = {"reports": [str(path) for path in reports]}
        (self.workspace / "version-evidence.json").write_text(json.dumps(manifest), encoding="utf-8")

    def _enrich(self, encrypted=None):
        inventory = {"installations": [self.target]}
        fake = _zip_module(encrypted.resolve() if encrypted is not None else None)
        with mock.patch.object(module, "zipfile", fake):
            module.enrich_native_version_evidence(inventory, self.workspace)
        return inventory

    def test_encrypted_member_warns_and_later_report_sets_version(self):
        encrypted = self._artifact("encrypted.3mf")
        plain = self._artifact("plain.3mf")
        first = self._report("report-1.json", encrypted)
        second = self._report("report-2.json", plain)
        self._manifest([first, second])

        inventory = self._enrich(encrypted)

        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(self.target["version_source"], _SOURCE)
        self.assertEqual(self.target["version_evidence"]["report_path"], str(second))
        self.assertEqual(len(inventory["warnings"]), 1)
        warning = inventory["warnings"][0]
        self.assertIn(str(first), warning)
        self.assertIn("3D/3dmodel.model", warning)
        self.assertIn("cannot be read", warning)

    def test_only_encrypted_report_keeps_version_unknown(self):
        encrypted = self._artifact("encrypted.3mf")
        only = self._report("report-1.json", encrypted)
        self._manifest([only])

        inventory = self._enrich(encrypted)

        self.assertEqual(self.target["version"], "unknown")
        self.assertNotIn("version_source", self.target)
        self.assertEqual(len(inventory["warnings"]), 1)
        self.assertIn(str(only), inventory["warnings"][0])

    def test_readable_report_sets_version_without_warnings(self):
        plain = self._artifact("plain.3mf")
        report = self._report("report-1.json", plain)
        self._manifest([report])

        inventory = self._enrich()

        self.assertEqual(self.target["version"], "2.3.1")
        self.assertEqual(self.target["version_source"], _SOURCE)
        self.assertEqual(inventory["warnings"], [])
