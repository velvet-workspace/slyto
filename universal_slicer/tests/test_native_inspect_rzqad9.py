from universal_slicer import native_inspect as module
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "/opt/orca", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": "a" * 64, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}
MATCHED_MESH = {"status": "verified", "data": {"objects": [
    {"bbox_world": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0], "size": [10.0, 20.0, 30.0]},
     "instance_count": 1}]}}


class UnreadableSavedProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def inspect_with_counting_reader(self, source, include_paint=False):
        calls = []

        def reader(target, path, run_dir, timeout=60, inspect_paint=False):
            calls.append((path, inspect_paint))
            return MATCHED_MESH

        with mock.patch.object(module.native, "inspect_native", side_effect=reader):
            result = module.inspect_project_native(TARGET, source, self.root, include_paint=include_paint)
        return result, calls

    def test_non_3mf_text_file_returns_failed_without_native_calls(self):
        source = self.root / "notes.txt"
        source.write_text("this is not a saved 3mf project\n", encoding="utf-8")

        result, calls = self.inspect_with_counting_reader(source)

        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(calls, [])
        self.assertEqual(result["mesh"]["status"], "skipped")
        self.assertIn(str(source.resolve()), result["error"])
        self.assertEqual(Path(result["input"]["path"]).resolve(), source.resolve())
        self.assertIsNone(result["evidence_directory"])
        self.assertIsNone(result["receipt_path"])
        self.assertIsNone(result["saved_geometry"])
        self.assertFalse((self.root / "native-inspections").exists())

    def test_missing_saved_project_returns_failed_without_native_calls(self):
        source = self.root / "missing.3mf"

        result, calls = self.inspect_with_counting_reader(source, include_paint=True)

        self.assertIsInstance(result, dict)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(calls, [])
        self.assertEqual(result["mesh"]["status"], "skipped")
        self.assertIn(str(source.resolve()), result["error"])
        self.assertEqual(Path(result["input"]["path"]).resolve(), source.resolve())
        self.assertEqual(result["paint"]["status"], "skipped")
        self.assertIsNone(result["evidence_directory"])
        self.assertIsNone(result["receipt_path"])
        self.assertFalse((self.root / "native-inspections").exists())

    def test_readable_saved_project_still_reaches_native_reader(self):
        source = self.root / "project.3mf"
        source.write_bytes(b"3mf")
        calls = []

        def reader(target, path, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            return MATCHED_MESH

        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=SAVED["sha256"]), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, source, self.root)

        self.assertEqual(calls, [False])
        self.assertEqual(result["status"], "verified")
        self.assertEqual(Path(result["input"]["path"]).resolve(), source.resolve())
        self.assertTrue(Path(result["receipt_path"]).resolve().is_file())


if __name__ == "__main__":
    unittest.main()
