from universal_slicer import native_inspect as module
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
BOUNDS_REASON = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
PAINT_ERROR = "paint timed out"
TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "/opt/orca", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": SHA, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}


def mesh_reply(min_xyz, max_xyz):
    size = [high - low for low, high in zip(min_xyz, max_xyz)]
    return {"status": "verified", "data": {"objects": [
        {"bbox_world": {"min": min_xyz, "max": max_xyz, "size": size}, "instance_count": 1}]}}


MISMATCHED_MESH = mesh_reply([0.0, 0.0, 0.0], [10.0, 20.0, 30.0])
MATCHED_MESH = mesh_reply([5.0, 5.0, 0.0], [15.0, 25.0, 30.0])


class PaintExceptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def run_inspection(self, mesh, paint, saved=SAVED):
        calls = []

        def reader(target, source, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            if inspect_paint and isinstance(paint, Exception):
                raise paint
            return paint if inspect_paint else mesh

        with mock.patch.object(module, "inspect_3mf", return_value=dict(saved)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=SHA), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root, include_paint=True)
        return result, calls

    def test_paint_runtime_error_keeps_verified_mesh_as_partial(self):
        result, calls = self.run_inspection(MATCHED_MESH, RuntimeError(PAINT_ERROR))

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"], PAINT_ERROR)
        self.assertEqual(result["mesh"], MATCHED_MESH)
        self.assertEqual(result["comparison"]["status"], "passed")
        self.assertTrue(all(result["comparison"]["checks"].values()))
        self.assertEqual(result["saved_geometry"], SAVED)
        self.assertTrue(result["input_unchanged"])
        self.assertNotIn("paint", result)
        self.assertNotIn("paint_summary", result)
        receipt = Path(result["receipt_path"])
        self.assertEqual(receipt.name, "receipt.json")
        self.assertEqual(receipt.resolve().parent.parent.parent, self.root.resolve())
        written = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual(written["status"], "partial")
        self.assertEqual(written["error"], PAINT_ERROR)

    def test_paint_runtime_error_keeps_bounds_failure_and_appends_paint_text(self):
        result, calls = self.run_inspection(MISMATCHED_MESH, RuntimeError(PAINT_ERROR))

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["comparison"]["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON + "; " + PAINT_ERROR)

    def test_paint_runtime_error_after_partial_mesh_keeps_outer_failure(self):
        saved = dict(SAVED, instance_count=2)
        mesh = mesh_reply([5.0, 5.0, 0.0], [15.0, 25.0, 30.0])
        mesh["data"]["objects"][0]["instance_count"] = 2
        result, _ = self.run_inspection(mesh, RuntimeError(PAINT_ERROR), saved=saved)

        self.assertEqual(result["comparison"]["status"], "partial")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], PAINT_ERROR)


if __name__ == "__main__":
    unittest.main()
