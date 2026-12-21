"""Service contract regressions with fake native calls in temporary directories.

These tests never start a slicer and are not native capability evidence. They
exercise whether the service truthfully classifies a simulated native result,
preserves its working state, and refuses incompatible source-tool arguments.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import service as module
from universal_slicer import native_exports, profiles
from universal_slicer.generate_matrix import generate_matrix


class ServiceContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="slicer-service-contract-")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.source = self.workspace / "fixture.3mf"
        self.source.write_bytes(b"fake 3MF input: geometry reader is explicitly mocked")
        self.target = {"id": "fixture-orca", "slicer_id": "fixture-orca", "name": "Fixture original",
                       "version": "2.5.2", "family": "orca", "path": str(self.workspace / "never-started.exe"),
                       "installation_root": str(self.workspace)}
        self.service = module.Service(str(self.workspace))
        self.service.inventory = {"installations": [self.target]}
        self.service.selected = self.target["id"]
        self.before = self.geometry([20, 30, 10])
        self.after = copy.deepcopy(self.before)
        self.native_status = "verified"
        self.inspect_mock = patch.object(module, "inspect_3mf", side_effect=self.inspect).start()
        self.native_mock = patch.object(module, "run_native", side_effect=self.fake_native).start()
        self.addCleanup(patch.stopall)

    @staticmethod
    def geometry(dimensions, objects=None, minimum_z=0):
        rows = copy.deepcopy(objects) if objects else [{"id": "3D/model.model#1", "instance_id": "3D/model.model#1@0",
                            "index": 0, "object_id": "1", "dimensions_mm": list(dimensions)}]
        for row in rows:
            row.setdefault("build_transform", {"from_frame": "object", "to_frame": "build", "convention": "column_vector",
                                              "linear_3x3": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "translation_mm": [0, 0, 0]})
        return {"status": "PASS", "dimensions_mm": list(dimensions), "object_count": len({r["id"] for r in rows}),
                "instance_count": len(rows), "objects": rows,
                "bbox_mm": {"min": [0, 0, minimum_z],
                            "max": [dimensions[0], dimensions[1], minimum_z + dimensions[2]]}}

    def inspect(self, path):
        return copy.deepcopy(self.before if Path(path) == self.source else self.after)

    def fake_native(self, target, source, output, operations, workspace, **kwargs):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"fake native output: not a slicer artifact")
        return {"status": self.native_status, "method": "test_fake_native", "scope": "project_file",
                "requested_effects_verified": False, "requested_operations": operations, "input_unchanged": True,
                "artifact": {"path": str(output), "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                             "geometry": copy.deepcopy(self.after)},
                "readback": {"status": "test_fixture_only"}}

    def seed_current(self):
        self.service.current = {"path": str(self.source), "slicer_id": self.target["id"], "revision": 0,
                                "sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(), "native_reopen_verified": True}
        return copy.deepcopy(self.service.current)

    def source_cell(self, name):
        return next(t for t in self.service.catalog()["tools"] if t["name"] == name)

    def test_ignored_scale_is_failed_before_current_state_and_coverage_change(self):
        old = self.seed_current()
        result = self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(self.service.current, old)
        self.assertFalse(self.service.receipts[-1]["success"])
        self.assertEqual(self.source_cell("scale_object")["status"], "untested")

    def test_scale_drops_non_sinking_object_and_checks_actual_bed_placement(self):
        self.before = self.geometry([20, 30, 10], minimum_z=5)
        self.after = self.geometry([40, 60, 20], minimum_z=2)
        old = self.seed_current()
        result = self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.assertTrue(self.native_mock.call_args.args[3]["ensure_on_bed"])
        self.assertTrue(result["requested_effect_check"]["passed"])
        self.assertFalse(result["bed_placement_check"]["passed"])
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(self.service.current, old)
        self.assertFalse(self.service.receipts[-1]["success"])
        self.assertEqual(self.source_cell("scale_object")["status"], "untested")

        self.after = self.geometry([40, 60, 20], minimum_z=0)
        result = self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["bed_placement_check"]["passed"])
        self.assertTrue(self.service.receipts[-1]["success"])

    def test_scale_does_not_request_lifting_an_already_sinking_object(self):
        self.before = self.geometry([20, 30, 10], minimum_z=-2)
        self.after = self.geometry([40, 60, 20], minimum_z=-4)
        self.seed_current()
        result = self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.assertFalse(self.native_mock.call_args.args[3]["ensure_on_bed"])
        self.assertNotIn("bed_placement_check", result)
        self.assertEqual(result["status"], "verified")
        self.assertTrue(self.service.receipts[-1]["success"])

    def test_half_turn_with_identical_bounds_cannot_claim_rotation_effect(self):
        old = self.seed_current()
        result = self.service.call("rotate_object", {"object_id": 0, "z": 180})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(self.service.current, old)
        self.assertFalse(self.service.receipts[-1]["success"])

    def test_cube_quarter_turn_is_unobservable_with_only_dimensions(self):
        self.before = self.after = self.geometry([20, 20, 20])
        old = self.seed_current()
        result = self.service.call("rotate_object", {"object_id": 0, "z": 90})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertEqual(self.service.current, old)

    def test_arbitrary_angle_without_independent_expectation_is_unverified(self):
        old = self.seed_current()
        result = self.service.call("rotate_object", {"object_id": 0, "z": 37})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertEqual(self.service.current, old)

    def test_dimension_expectation_does_not_prove_layout_orientation_or_duplication(self):
        # A mesh source has no prior 3MF bounds. Supplied expected dimensions
        # must not turn an unchanged native result into proof of these effects.
        source = self.workspace / "fixture.stl"
        source.write_bytes(b"mocked mesh source")
        old = self.seed_current()
        for index, operations in enumerate(({"arrange": True}, {"orient": True}, {"repetitions": 2})):
            with self.subTest(operations=operations):
                result = self.service.call("project_transform_copy", {
                    "source": str(source), "output": str(self.workspace / f"layout-{index}.3mf"),
                    "operations": operations, "expected_dimensions_mm": [20, 30, 10]})
                self.assertEqual(result["status"], "effect_unverified")
                self.assertFalse(result["requested_effects_verified"])
                self.assertEqual(self.service.current, old)
                self.assertFalse(self.service.receipts[-1]["success"])

    def test_measurable_rotation_records_only_partial_source_coverage(self):
        self.after = self.geometry([30, 20, 10])
        self.seed_current()
        result = self.service.call("rotate_object", {"object_id": 0, "z": 90})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertTrue(self.service.receipts[-1]["success"])
        catalog = self.service.catalog()
        self.assertEqual(catalog["full_upstream_coverage"], 0)
        self.assertEqual(self.source_cell("rotate_object")["status"], "partial")

    def test_rotation_refuses_instance_frames_with_different_local_axes(self):
        old = self.seed_current()
        nonidentity = [
            [[0, -1, 0], [1, 0, 0], [0, 0, 1]],  # existing Z rotation
            [[-1, 0, 0], [0, 1, 0], [0, 0, 1]],  # mirror
            [[2, 0, 0], [0, 1, 0], [0, 0, 1]],   # nonuniform instance scale
        ]
        for linear in nonidentity:
            self.before["objects"][0]["build_transform"]["linear_3x3"] = linear
            with self.subTest(linear=linear), self.assertRaisesRegex(ValueError, "instance"):
                self.service.call("rotate_object", {"object_id": 0, "x": 90})
        self.native_mock.assert_not_called()
        self.assertEqual(self.service.current, old)
        self.assertEqual(self.service.receipts, [])

    def test_native_failure_is_not_rescued_by_correct_dimensions(self):
        self.after = self.geometry([40, 60, 20])
        self.native_status = "failed"
        old = self.seed_current()
        result = self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.service.receipts[-1]["success"])
        self.assertEqual(self.service.current, old)

    def test_explicit_target_open_establishes_readable_working_state(self):
        self.service.selected = None
        result = self.service.call("project_open_copy", {"source": str(self.source), "slicer_id": self.target["id"]})
        self.assertEqual(result["status"], "verified")
        self.assertEqual(self.service.selected, self.target["id"])
        readback = self.service.call("project_read_state", {})
        self.assertEqual(readback["geometry"]["dimensions_mm"], [20, 30, 10])
        self.assertEqual(readback["active_gui_state"], "not_observed")

    def test_saved_project_roundtrip_preserves_settings_unless_override_is_explicit(self):
        self.service.profiles[self.target["id"]] = {"native_settings": ["old-process.json"], "selected_profile": {"name": "old"}}
        self.seed_current()
        result = self.service.call("save_project", {"output_path": str(self.workspace / "saved.3mf")})
        self.assertNotIn("native_settings", self.native_mock.call_args.args[0])
        self.assertEqual(result["profile_source"], "saved_project")
        with patch.object(module, "load_selected_profile", return_value={"native_settings": ["explicit.json"]}):
            result = self.service.call("project_open_copy", {"source": str(self.source), "profile": "explicit-wrapper.json"})
        self.assertEqual(self.native_mock.call_args.args[0]["native_settings"], ["explicit.json"])
        self.assertEqual(result["profile_source"], "explicit_profile_override")

    def test_external_working_copy_edit_invalidates_native_verification(self):
        self.seed_current()
        self.source.write_bytes(b"changed outside the session")
        with self.assertRaisesRegex(ValueError, "changed outside"):
            self.service.call("project_read_state", {})
        self.assertFalse(self.service.current["native_reopen_verified"])
        self.native_mock.assert_not_called()
        self.assertEqual(self.service.receipts, [])

    def test_saved_settings_read_does_not_restore_selected_profile_overrides(self):
        self.seed_current()
        self.service.profiles[self.target["id"]] = {
            "native_settings": ["old-process.json"], "native_filaments": ["old-filament.json"],
            "native_config": "old.ini", "profile_path": "old-wrapper.json", "selected_profile": {"name": "old"}}

        def native_settings(target, source, output, workspace, *, allow_newer_file=False):
            self.assertFalse(allow_newer_file)
            self.assertFalse(set(target) & {"native_settings", "native_filaments", "native_config", "profile_path", "selected_profile"})
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_text(json.dumps({"layer_height": "0.17", "wall_loops": "4"}))
            return {"status": "verified", "method": "test_fake_settings_export"}

        with patch.object(module, "export_settings", side_effect=native_settings) as exported:
            read = self.service.call("get_config_values", {"keys": ["layer_height", "wall_loops"]})
            copy = self.service.call("project_export_settings", {"source": str(self.source),
                "output": str(self.workspace / "saved-settings.json")})
        self.assertEqual(exported.call_count, 2)
        self.assertEqual(read["values"], {"layer_height": "0.17", "wall_loops": "4"})
        self.assertEqual(read["profile_source"], "saved_project")
        self.assertEqual(copy["profile_source"], "saved_project")

    def test_second_load_model_is_refused_without_replacing_current_project(self):
        old = self.seed_current()
        with self.assertRaisesRegex(ValueError, "append"):
            self.service.call("load_model", {"file_path": str(self.source)})
        self.assertEqual(self.service.current, old)
        self.native_mock.assert_not_called()

    def test_scene_options_that_are_not_implemented_are_refused(self):
        self.seed_current()
        options = [{"include_preview": True}, {"with_model_object_features": True},
                   {"preview_resolution": 512}, {"preview_views": 8}]
        for arguments in options:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.service.call("get_scene_info", arguments)
        self.assertEqual(self.service.receipts, [])

    def test_upstream_guide_request_is_not_silently_answered_with_other_content(self):
        with self.assertRaises(ValueError):
            self.service.call("get_server_info", {"section": "tool_summaries"})
        self.assertEqual(self.service.receipts, [])

    def test_logical_object_index_is_independent_of_instance_count(self):
        rows = [{"id": "object-A", "instance_id": "A@0", "dimensions_mm": [1, 2, 3]},
                {"id": "object-A", "instance_id": "A@1", "dimensions_mm": [1, 2, 3]},
                {"id": "object-B", "instance_id": "B@0", "dimensions_mm": [4, 5, 6]}]
        self.before = self.geometry([20, 30, 10], rows)
        self.seed_current()
        first = self.service.call("get_object_info", {"object_id": 0})["geometry"]
        second = self.service.call("get_object_info", {"object_id": 1})["geometry"]
        self.assertEqual(first["id"], "object-A")
        self.assertEqual(len(first["instances"]), 2)
        self.assertEqual(second["id"], "object-B")
        with self.assertRaises(ValueError):
            self.service.call("get_object_info", {"object_id": 2})

    def test_complete_catalog_keeps_every_upstream_schema_without_claiming_execution(self):
        original = {t["name"]: t for t in self.service.upstream}
        catalog = self.service.catalog(include_schemas=True)
        self.assertEqual(len(catalog["tools"]), 117)
        self.assertEqual({t["name"] for t in catalog["tools"]}, set(original))
        self.assertEqual(catalog["partial_upstream_tools_executed"], 0)
        for tool in catalog["tools"]:
            with self.subTest(tool=tool["name"]):
                self.assertEqual(tool["inputSchema"], original[tool["name"]]["inputSchema"])
                if tool["name"] in module.PHYSICAL:
                    self.assertEqual(tool["status"], "unsupported")
                    self.assertFalse(tool["callable"])
                else:
                    self.assertEqual(tool["status"], "untested")

    def test_prior_version_receipt_does_not_support_new_version(self):
        self.service._record("get_scene_info", {"status": "ok"}, self.target)
        self.assertEqual(self.source_cell("get_scene_info")["status"], "partial")
        self.target["version"] = "2.5.3"
        self.assertEqual(self.source_cell("get_scene_info")["status"], "untested")

    def test_unknown_version_cannot_claim_exact_version_coverage(self):
        self.target["version"] = "unknown"
        self.service._record("get_scene_info", {"status": "ok"}, self.target)
        self.assertEqual(self.source_cell("get_scene_info")["status"], "untested")

    def test_missing_receipt_file_invalidates_cached_coverage(self):
        result = self.service._record("get_scene_info", {"status": "ok"}, self.target)
        Path(result["receipt_path"]).unlink()
        self.assertEqual(self.source_cell("get_scene_info")["status"], "untested")

    def test_failed_acceptance_can_invalidate_an_earlier_cached_receipt(self):
        result = self.service._record("get_scene_info", {"status": "ok"}, self.target)
        path = Path(result["receipt_path"])
        saved = json.loads(path.read_text())
        saved["success"] = False
        saved["invalidated_by_acceptance"] = "test fixture mismatch"
        path.write_text(json.dumps(saved))
        self.assertEqual(self.source_cell("get_scene_info")["status"], "untested")

    def test_global_server_metadata_does_not_count_as_target_execution(self):
        result = self.service.call("get_server_info", {})
        receipt = json.loads(Path(result["receipt_path"]).read_text())
        self.assertEqual(receipt["slicer_id"], "service")
        self.assertEqual(self.source_cell("get_server_info")["status"], "untested")

    def test_emitted_receipts_feed_matrix_without_inflating_full_support(self):
        self.seed_current()
        # First fake result ignores the scale; then one actually meets the assertion.
        self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        self.after = self.geometry([40, 60, 20])
        self.service.call("scale_object", {"object_id": 0, "uniform": True, "x": 2})
        matrix = generate_matrix({"tools": self.service.upstream}, self.service.inventory, self.service.receipts,
                                 additional_tools=["project_read_state"], evidence_root=self.workspace)
        self.assertEqual(matrix["denominators"]["orcamcp_tools_per_installation"], 117)
        self.assertEqual(matrix["denominators"]["additional_tools_per_installation"], 1)
        self.assertEqual(matrix["aggregate"]["orcamcp"]["full_verified"], 0)
        self.assertEqual(matrix["aggregate"]["orcamcp"]["partial_verified"], 1)
        self.assertEqual(len(matrix["rejected_receipts"]), 1)

    def test_local_slice_plan_never_becomes_execution_coverage(self):
        with patch.object(module, "load_selected_profile", return_value={"profile_path": "test-profile.json"}), patch.object(
                module, "slice_local", return_value={"status": "planned", "method": "test_plan_only", "scope": "project_file"}) as planned:
            result = self.service.call("slice_local", {"source": str(self.source),
                "output": str(self.workspace / "not-generated.gcode"), "profile": "test-profile.json"})
        self.assertEqual(result["status"], "planned")
        self.assertTrue(planned.call_args.kwargs["plan_only"])
        self.assertFalse(self.service.receipts[-1]["success"])
        matrix = generate_matrix({"tools": self.service.upstream}, self.service.inventory, self.service.receipts,
                                 additional_tools=["slice_local"], evidence_root=self.workspace)
        self.assertEqual(matrix["aggregate"]["additional"]["full_verified"], 0)
        self.assertEqual(matrix["aggregate"]["additional"]["partial_verified"], 0)


class CanonicalStartupRecognition(unittest.TestCase):
    """Exercise the existing CAD recognizer, using synthetic files, not slicers."""

    def setUp(self):
        core = Path(os.environ.get("VELVET_TEST_CORE_ROOT", str(profiles.CORE))).resolve()
        self.cad_source = core / "scripts/vf_cad.py"
        if not self.cad_source.is_file():
            self.skipTest("Canonical vf_cad.py absent from partial checkout; VELVET_TEST_CORE_ROOT may identify it")
        root_patch = patch.object(profiles, "CORE", core)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        self.temp = tempfile.TemporaryDirectory(prefix="slicer-startup-contract-")
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.machine = self.workspace / "native-machine.json"
        self.machine.write_text(json.dumps({"machine_start_gcode": "G1 X270 Y-0.5 F60000\n"}), encoding="utf-8")
        self.wrapper = self.workspace / "wrapper.json"
        self.wrapper_data = {"backend": "orcaslicer", "machine": {"name": "Bambu Lab H2D", "bed_size_mm": [350, 320]},
                             "native_config": str(self.machine), "velvetos": {"printer_key": "h2d"}}
        self.wrapper.write_text(json.dumps(self.wrapper_data), encoding="utf-8")
        self.gcode = self.workspace / "synthetic-startup.gcode"
        self.gcode.write_text("; synthetic fixture\nG1 X270 Y-0.5 F60000\n; layer num/total_layer_count: 1/1\nG1 X10 Y10 F6000\n",
                              encoding="utf-8")
        self.raw = {"ok": False, "errors": ["Line 2: Y=-0.5 is outside Y motion range 0.0..320.0 mm."],
                    "warnings": [], "motion_bounds_mm": {"x": [0, 350], "y": [0, 320]}}

    def test_canonical_rule_preserves_raw_failure_and_original_files(self):
        unchanged = {path: path.read_bytes() for path in (self.wrapper, self.machine, self.gcode)}
        result = {"validation": copy.deepcopy(self.raw)}
        native_exports._recognize_startup_clearance(result, self.wrapper, self.gcode)
        self.assertTrue(result["validation"]["ok"])
        self.assertEqual(result["raw_validation"], self.raw)
        self.assertFalse(result["validation"]["raw_validator_ok"])
        self.assertEqual(result["validation"]["raw_validator_errors"], self.raw["errors"])
        self.assertEqual(result["validation"]["motion_bounds_mm"], self.raw["motion_bounds_mm"])
        self.assertEqual(result["startup_recognition"]["status"], "recognized")
        reused = result["startup_recognition"]["implementation_reuse"]
        self.assertEqual(reused["function"], "recognize_h2d_native_startup_clearance")
        self.assertEqual(Path(reused["path"]), self.cad_source)
        self.assertEqual(reused["sha256"], hashlib.sha256(self.cad_source.read_bytes()).hexdigest())
        for path, original in unchanged.items():
            self.assertEqual(path.read_bytes(), original)

    def test_an_additional_bounds_error_remains_failed(self):
        self.raw["errors"].append("Line 4: X=351.0 is outside X motion range 0.0..350.0 mm.")
        result = {"validation": copy.deepcopy(self.raw)}
        native_exports._recognize_startup_clearance(result, self.wrapper, self.gcode)
        self.assertEqual(result["validation"], self.raw)
        self.assertEqual(result["raw_validation"], self.raw)
        self.assertEqual(result["startup_recognition"]["status"], "not_matched")

    def test_h2d_machine_name_without_explicit_wrapper_key_does_not_infer_exception(self):
        self.wrapper_data["velvetos"] = {}
        self.wrapper.write_text(json.dumps(self.wrapper_data), encoding="utf-8")
        result = {"validation": copy.deepcopy(self.raw)}
        with patch.object(profiles, "_cad_helpers") as cad_loader:
            native_exports._recognize_startup_clearance(result, self.wrapper, self.gcode)
        cad_loader.assert_not_called()
        self.assertEqual(result["validation"], self.raw)
        self.assertEqual(result["startup_recognition"]["status"], "not_applicable")


if __name__ == "__main__":
    unittest.main()
