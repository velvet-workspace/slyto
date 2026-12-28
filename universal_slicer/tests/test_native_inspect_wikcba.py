from universal_slicer import native_inspect as module
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SHA = "a" * 64
BOUNDS_REASON = "Native imported bounds differ from the saved project; native coordinates were not relabelled"
PAINT_TIMEOUT = "Native paint inspection timed out"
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


class PaintExceptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "project.3mf"
        self.source.write_bytes(b"3mf")

    def run_inspection(self, mesh, paint=None, include_paint=True, paint_error=None, final_sha=SHA):
        calls = []

        def reader(target, source, run_dir, timeout=60, inspect_paint=False):
            calls.append(inspect_paint)
            if inspect_paint:
                if paint_error is not None:
                    raise paint_error
                return paint
            return mesh

        with mock.patch.object(module, "inspect_3mf", return_value=dict(SAVED)), \
                mock.patch.object(module.native, "inspect_native", side_effect=reader), \
                mock.patch.object(module.native, "_sha256", return_value=final_sha), \
                mock.patch.object(module.native, "_geometry_comparison", return_value={"status": "passed"}):
            result = module.inspect_project_native(TARGET, self.source, self.root, include_paint=include_paint)
        return result, calls

    def test_paint_timeout_keeps_bounds_reason_and_appends_exception_text(self):
        result, calls = self.run_inspection(
            MISMATCHED_MESH, paint_error=RuntimeError(PAINT_TIMEOUT))

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["comparison"]["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON + "; " + PAINT_TIMEOUT)
        self.assertIn(BOUNDS_REASON, result["error"])
        self.assertIn(PAINT_TIMEOUT, result["error"])
        self.assertNotIn("paint", result)
        self.assertNotIn("paint_summary", result)
        self.assertEqual(Path(result["input"]["path"]).resolve(), self.source.resolve())
        self.assertEqual(Path(result["receipt_path"]).resolve().parent, Path(result["evidence_directory"]).resolve())
        receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["error"], result["error"])
        self.assertEqual(receipt["status"], "failed")

    def test_paint_timeout_leaves_other_fields_the_same_as_mesh_only_run(self):
        with_paint, _ = self.run_inspection(
            MISMATCHED_MESH, paint_error=RuntimeError(PAINT_TIMEOUT))
        mesh_only, _ = self.run_inspection(MISMATCHED_MESH, include_paint=False)

        self.assertEqual(mesh_only["error"], BOUNDS_REASON)
        self.assertEqual(with_paint["status"], "failed")
        self.assertEqual(mesh_only["status"], "failed")
        ignored = {"error", "include_paint", "evidence_directory", "receipt_path"}
        self.assertEqual({k: v for k, v in with_paint.items() if k not in ignored},
                         {k: v for k, v in mesh_only.items() if k not in ignored})

    def test_paint_timeout_preserves_a_verified_mesh_and_partial_receipt(self):
        result, calls = self.run_inspection(
            MATCHED_MESH, paint_error=RuntimeError(PAINT_TIMEOUT))

        self.assertEqual(calls, [False, True])
        self.assertEqual(result["mesh"], MATCHED_MESH)
        self.assertEqual(result["saved_geometry"], SAVED)
        self.assertEqual(result["comparison"]["status"], "passed")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["error"], PAINT_TIMEOUT)
        self.assertNotIn(BOUNDS_REASON, result["error"])
        self.assertNotIn("paint_summary", result)
        self.assertTrue(result["input_unchanged"])
        self.assertEqual(json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8")), result)

    def test_paint_timeout_cannot_promote_unverified_mesh(self):
        result, _ = self.run_inspection(
            {"status": "unverified"}, paint_error=RuntimeError(PAINT_TIMEOUT))
        self.assertEqual(result["status"], "failed")

    def test_programming_errors_cannot_be_classified_as_partial(self):
        for error in (NotImplementedError("unsupported"), RecursionError("recursion")):
            with self.subTest(error=error):
                result, _ = self.run_inspection(MATCHED_MESH, paint_error=error)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error"], str(error))

    def test_changed_input_invalidates_partial_mesh_evidence(self):
        result, _ = self.run_inspection(
            MATCHED_MESH, paint_error=RuntimeError(PAINT_TIMEOUT), final_sha="b" * 64)
        self.assertFalse(result["input_unchanged"])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "Input changed during native inspection")
        self.assertEqual(json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8")), result)

    def test_paint_validation_error_still_fails(self):
        result, _ = self.run_inspection(MATCHED_MESH, paint_error=ValueError("invalid paint"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], "invalid paint")

    def test_unverified_paint_json_still_appends_paint_reason(self):
        result, _ = self.run_inspection(MISMATCHED_MESH, UNVERIFIED_PAINT)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON + "; " + PAINT_REASON)

    def test_verified_paint_keeps_bounds_error_and_status(self):
        result, _ = self.run_inspection(MISMATCHED_MESH, VERIFIED_PAINT)

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"], BOUNDS_REASON)
        self.assertEqual(result["paint_summary"]["objects"], 1)


if __name__ == "__main__":
    unittest.main()
