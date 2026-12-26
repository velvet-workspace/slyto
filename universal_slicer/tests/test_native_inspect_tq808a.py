from universal_slicer import native_inspect as module
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
BOUNDS_REASON = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
PAINT_REASON = "Requested native paint inspection did not return verified JSON"
TARGET = {"id": "orca", "name": "OrcaSlicer", "path": "/opt/orca", "version": "2.5.2", "family": "orca"}
SAVED = {"sha256": SHA, "bytes": 3, "object_count": 1, "instance_count": 1,
         "bbox_mm": {"min": [5.0, 5.0, 0.0], "max": [15.0, 25.0, 30.0]},
         "dimensions_mm": [10.0, 20.0, 30.0]}
UNVERIFIED_PAINT = {"status": "unverified", "data": None}
VERIFIED_PAINT = {"status": "verified", "data": {"frame": "mesh_local", "objects": [{"volumes": []}],
                  "summary": {"objects": 1, "volumes": 0, "volumes_with_paint": 0, "painted_facets_total": 0}}}


def mesh_reply(min_xyz, max_xyz):
    size = [high - low for low, high in zip(min_xyz, max_xyz)]
    return {"status": "verified", "data": {"objects": [
        {"bbox_world": {"min": min_xyz, "max": max_xyz, "size": size}, "instance_count": 1}]}}


MISMATCHED_MESH = mesh_reply([0.0, 0.0, 0.0], [10.0, 20.0, 30.0])
MATCHED_MESH = mesh_reply([5.0, 5.0, 0.0], [15.0, 25.0, 30.0])


class PaintErrorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def run_inspection(self, mesh, paint=None, include_paint=True):
        calls = []

        def reader(target, source, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            return paint if inspect_paint else mesh

        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=SHA), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root, include_paint=include_paint)
        return result, calls

    def test_paint_failure_keeps_bounds_reason_and_appends_paint_reason(self):
        result, calls = self.run_inspection(MISMATCHED_MESH, UNVERIFIED_PAINT)

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["comparison"]["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON + "; " + PAINT_REASON)
        self.assertIn(BOUNDS_REASON, result["error"])
        self.assertEqual(result["paint"]["status"], "unverified")
        self.assertNotIn("paint_summary", result)
        self.assertEqual(Path(result["input"]["path"]).resolve(), self.source.resolve())
        self.assertEqual(Path(result["receipt_path"]).resolve().parent, Path(result["evidence_directory"]).resolve())

    def test_only_error_include_paint_and_run_paths_differ_from_mesh_only_run(self):
        with_paint, _ = self.run_inspection(MISMATCHED_MESH, UNVERIFIED_PAINT)
        mesh_only, _ = self.run_inspection(MISMATCHED_MESH, include_paint=False)

        self.assertEqual(mesh_only["error"], BOUNDS_REASON)
        ignored = {"error", "paint", "include_paint", "evidence_directory", "receipt_path"}
        self.assertEqual({k: v for k, v in with_paint.items() if k not in ignored},
                         {k: v for k, v in mesh_only.items() if k not in ignored})

    def test_paint_failure_without_bounds_error_keeps_paint_message_only(self):
        result, _ = self.run_inspection(MATCHED_MESH, UNVERIFIED_PAINT)

        self.assertEqual(result["comparison"]["status"], "passed")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"], PAINT_REASON)

    def test_verified_paint_keeps_bounds_error_and_status(self):
        result, _ = self.run_inspection(MISMATCHED_MESH, VERIFIED_PAINT)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON)
        self.assertEqual(result["paint_summary"]["objects"], 1)


if __name__ == "__main__":
    unittest.main()
