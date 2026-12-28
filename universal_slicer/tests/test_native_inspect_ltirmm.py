from universal_slicer import native_inspect as module
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
BOUNDS_REASON = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
PAINT_TIMEOUT = "Native paint inspection timed out"
MESH_REASON = "Native mesh inspection did not return verified JSON"
TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "orca-install", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": SHA, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}


def mesh_reply(min_xyz, max_xyz):
    size = [high - low for low, high in zip(min_xyz, max_xyz)]
    return {"status": "verified", "data": {"objects": [
        {"bbox_world": {"min": min_xyz, "max": max_xyz, "size": size}, "instance_count": 1}]}}


def matched_mesh():
    return mesh_reply([5.0, 5.0, 0.0], [15.0, 25.0, 30.0])


def mismatched_mesh():
    return mesh_reply([0.0, 0.0, 0.0], [10.0, 20.0, 30.0])


class PaintExceptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def run_inspection(self, mesh, paint_error=None, include_paint=True):
        calls = []

        def reader(target, source, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            if inspect_paint:
                raise paint_error
            return mesh

        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=SHA), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root, include_paint=include_paint)
        return result, calls

    def test_paint_exception_downgrades_matched_mesh_to_partial_with_paint_text(self):
        result, calls = self.run_inspection(matched_mesh(), paint_error=RuntimeError(PAINT_TIMEOUT))

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"], PAINT_TIMEOUT)
        self.assertEqual(result["comparison"]["status"], "passed")
        self.assertEqual(result["mesh"]["status"], "verified")
        self.assertNotIn("paint", result)
        self.assertNotIn("paint_summary", result)

    def test_paint_exception_leaves_other_fields_as_in_mesh_only_run(self):
        with_paint, _ = self.run_inspection(matched_mesh(), paint_error=RuntimeError(PAINT_TIMEOUT))
        mesh_only, _ = self.run_inspection(matched_mesh(), include_paint=False)

        self.assertEqual(mesh_only["status"], "verified")
        self.assertNotIn("error", mesh_only)
        self.assertEqual(with_paint["mesh"], mesh_only["mesh"])
        self.assertEqual(with_paint["comparison"], mesh_only["comparison"])
        self.assertEqual(with_paint["saved_geometry"], mesh_only["saved_geometry"])
        ignored = {"status", "error", "include_paint", "evidence_directory", "receipt_path"}
        self.assertEqual({k: v for k, v in with_paint.items() if k not in ignored},
                         {k: v for k, v in mesh_only.items() if k not in ignored})

    def test_paint_exception_is_written_to_receipt_in_run_directory(self):
        result, _ = self.run_inspection(matched_mesh(), paint_error=RuntimeError(PAINT_TIMEOUT))

        receipt_path = Path(result["receipt_path"]).resolve()
        self.assertEqual(receipt_path.parent, Path(result["evidence_directory"]).resolve())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["status"], "partial")
        self.assertEqual(receipt["error"], PAINT_TIMEOUT)
        self.assertTrue(receipt["input_unchanged"])

    def test_paint_exception_after_unverified_mesh_appends_and_keeps_failed(self):
        unverified = {"status": "unverified", "data": None}
        result, _ = self.run_inspection(unverified, paint_error=RuntimeError(PAINT_TIMEOUT))

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], MESH_REASON + "; " + PAINT_TIMEOUT)

    def test_paint_exception_with_bounds_mismatch_keeps_failed_and_appends(self):
        result, _ = self.run_inspection(mismatched_mesh(), paint_error=RuntimeError(PAINT_TIMEOUT))

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["comparison"]["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON + "; " + PAINT_TIMEOUT)


if __name__ == "__main__":
    unittest.main()
