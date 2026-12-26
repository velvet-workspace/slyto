from universal_slicer import native_inspect as module
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "/opt/orca", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": SHA, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}
MATCHED_MESH = {"status": "verified", "data": {"objects": [
    {"bbox_world": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0], "size": [10.0, 20.0, 30.0]},
     "instance_count": 1}]}}


class CountingNative:
    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return MATCHED_MESH


class UnreadableInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def inspect_with_counter(self, source, include_paint=False):
        native = CountingNative()
        with mock.patch.object(module.native, "inspect_native", native):
            result = module.inspect_project_native(
                TARGET, source, self.root, include_paint=include_paint)
        return result, native.calls

    def assert_failed_input(self, result, source, calls, include_paint=False):
        resolved = Path(source).expanduser().resolve()
        self.assertEqual(calls, 0)
        self.assertEqual(result["status"], "failed")
        self.assertIn(str(resolved), result["error"])
        self.assertEqual(Path(result["input"]["path"]).resolve(), resolved)
        self.assertIsNone(result["input"]["sha256"])
        self.assertIsNone(result["saved_geometry"])
        self.assertIsNone(result["evidence_directory"])
        self.assertIsNone(result["receipt_path"])
        self.assertEqual(result["mesh"], {"status": "skipped"})
        self.assertEqual(result["include_paint"], include_paint)
        if include_paint:
            self.assertEqual(result["paint"], {"status": "skipped"})
        else:
            self.assertNotIn("paint", result)
        self.assertFalse((self.root / "native-inspections").exists())

    def test_non_3mf_text_file_returns_failed_without_native_calls(self):
        source = self.root / "notes.txt"
        source.write_text("this is not a 3mf project\n", encoding="utf-8")
        result, calls = self.inspect_with_counter(source)
        self.assert_failed_input(result, source, calls)
        self.assertTrue(result["input_unchanged"])

    def test_text_bytes_named_3mf_returns_failed_without_native_calls(self):
        source = self.root / "project.3mf"
        source.write_text("this is not a zip archive\n", encoding="utf-8")
        result, calls = self.inspect_with_counter(source)
        self.assert_failed_input(result, source, calls)
        self.assertTrue(result["input_unchanged"])

    def test_missing_file_returns_failed_without_native_calls(self):
        source = self.root / "missing.3mf"
        result, calls = self.inspect_with_counter(source, include_paint=True)
        self.assert_failed_input(result, source, calls, include_paint=True)
        self.assertFalse(result["input_unchanged"])


class ReadableSavedProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def test_readable_saved_project_keeps_native_success_path(self):
        native = CountingNative()
        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", native), \
                mock.patch.object(module.native, "_sha256", return_value=SHA), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root)

        self.assertEqual(native.calls, 1)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["mesh"]["status"], "verified")
        self.assertEqual(Path(result["input"]["path"]).resolve(), self.source.resolve())
        self.assertEqual(result["input"]["sha256"], SHA)
        self.assertTrue(result["input_unchanged"])
        receipt = Path(result["receipt_path"]).resolve()
        evidence = Path(result["evidence_directory"]).resolve()
        self.assertEqual(receipt.parent, evidence)
        self.assertEqual(evidence.parent, (self.root / "native-inspections").resolve())
        self.assertTrue(receipt.is_file())


if __name__ == "__main__":
    unittest.main()
