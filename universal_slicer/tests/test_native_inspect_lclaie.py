from universal_slicer import native_inspect as module
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
PAINT_TIMEOUT = "Native paint inspection timed out"
TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "/opt/orca", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": SHA, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}
MATCHED_MESH = {"status": "verified", "data": {"objects": [
    {"bbox_world": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0], "size": [10.0, 20.0, 30.0]},
     "instance_count": 1}]}}


class PaintRaisesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def run_inspection(self, include_paint=True):
        calls = []

        def reader(target, source, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            if inspect_paint:
                raise RuntimeError(PAINT_TIMEOUT)
            return MATCHED_MESH

        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=SHA), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root, include_paint=include_paint)
        return result, calls

    def test_paint_exception_downgrades_verified_mesh_to_partial_with_paint_text(self):
        result, calls = self.run_inspection()

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["mesh"]["status"], "verified")
        self.assertEqual(result["comparison"]["status"], "passed")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"], PAINT_TIMEOUT)
        self.assertNotIn("paint", result)
        self.assertNotIn("paint_summary", result)

    def test_paint_exception_leaves_other_fields_the_same_as_mesh_only_run(self):
        with_paint, _ = self.run_inspection()
        mesh_only, _ = self.run_inspection(include_paint=False)

        self.assertEqual(mesh_only["status"], "verified")
        self.assertNotIn("error", mesh_only)
        ignored = {"status", "error", "include_paint", "evidence_directory", "receipt_path"}
        self.assertEqual({k: v for k, v in with_paint.items() if k not in ignored},
                         {k: v for k, v in mesh_only.items() if k not in ignored})

    def test_paint_exception_is_written_to_receipt(self):
        result, _ = self.run_inspection()

        receipt_path = Path(result["receipt_path"])
        self.assertEqual(receipt_path.resolve().parent, Path(result["evidence_directory"]).resolve())
        self.assertTrue(receipt_path.is_file())
        self.assertIn(PAINT_TIMEOUT, receipt_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
