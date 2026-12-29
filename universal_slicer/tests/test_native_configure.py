"""Contract checks only: mocked native calls are not execution evidence."""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_configure as module


OBJECT_SCOPE_KEYS = frozenset(('bridge_no_support', 'detect_narrow_internal_solid_infill', 'enforce_support_layers', 'independent_support_layer_height', 'interface_shells', 'max_bridge_length', 'precise_z_height', 'raft_contact_distance', 'raft_expansion', 'raft_first_layer_density', 'raft_first_layer_expansion', 'support_angle', 'support_base_pattern_spacing', 'support_bottom_interface_spacing', 'support_critical_regions_only', 'support_expansion', 'support_interface_loop_pattern', 'support_interface_not_for_body', 'support_interface_spacing', 'support_interface_top_layers', 'support_object_first_layer_gap', 'support_object_xy_distance', 'support_remove_small_overhang', 'tree_support_tip_diameter', 'tree_support_wall_count', 'thick_bridges'))
REGION_SCOPE_KEYS = frozenset(('top_shell_thickness', 'bottom_shell_thickness', 'infill_wall_overlap', 'bridge_flow', 'detect_thin_wall', 'top_surface_density', 'bottom_surface_density', 'infill_direction', 'minimum_sparse_infill_area', 'ironing_inset', 'infill_combination', 'alternate_extra_wall', 'bridge_angle', 'fill_multiline', 'filter_out_gap_fill', 'ironing_pattern', 'seam_slope_type', 'wall_sequence', 'detect_overhang_wall', 'infill_lock_depth', 'infill_shift_step', 'seam_slope_min_length', 'seam_slope_steps', 'skeleton_infill_density', 'skin_infill_density', 'skin_infill_depth', 'fuzzy_skin_first_layer', 'fuzzy_skin_octaves', 'precise_outer_wall', 'seam_slope_conditional', 'seam_slope_entire_loop', 'seam_slope_inner_walls', 'symmetric_infill_y_axis', 'fuzzy_skin', 'fuzzy_skin_mode', 'fuzzy_skin_noise_type', 'fuzzy_skin_persistence', 'fuzzy_skin_point_distance', 'fuzzy_skin_scale', 'fuzzy_skin_thickness', 'bottom_color_penetration_layers', 'top_color_penetration_layers', 'print_flow_ratio'))


class ConfigureContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-configure-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source.3mf"
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("3D/model.model", "<model/>")
        self.exe = self.root / "not-executed.exe"
        self.exe.write_bytes(b"test only")
        self.target = {"id": "test", "family": "orca", "path": str(self.exe),
                       "native_settings": ["old-process.json"], "native_filaments": ["old-filament.json"],
                       "native_config": "old-printer.ini", "profile_path": "old-wrapper.json", "selected_profile": {"old": True}}
        self.before = {"name": "project_settings", "from": "project", "layer_height": "0.2", "wall_loops": "2",
                       "sparse_infill_density": "15%", "top_shell_layers": "5", "bottom_shell_layers": "3",
                       "printer_settings_id": "Existing printer", "print_settings_id": "Existing process",
                       "print_compatible_printers": ["Existing printer"], "machine_start_gcode": "G28\\nG1 X1 Y2"}
        self.after = dict(self.before, layer_height="0.17", wall_loops="4")
        self.geometry = {"dimensions_mm": [45, 30, 15], "object_count": 1, "instance_count": 1,
                         "bbox_mm": {"min": [0, 0, 0], "max": [45, 30, 15]}}
        self.output_geometry = copy.deepcopy(self.geometry)
        self.exports = []
        self.native_target = None
        self.mutate_source = False

    def export(self, target, source, output, workspace, **kwargs):
        self.exports.append(copy.deepcopy(target))
        data = self.before if len(self.exports) == 1 else self.after
        output = Path(output)
        if target["family"] == "prusa":
            output.write_text("\n".join(f"{key} = {value}" for key, value in data.items()) + "\n", encoding="utf-8")
        else:
            output.write_text(json.dumps(data), encoding="utf-8")
        return {"status": "verified", "artifact": {"path": str(output)},
                "execution": {"argv": [str(self.exe), "test-export-settings"], "status": "completed", "exit_code": 0}}

    def copy_project(self, target, source, output, operations, workspace, **kwargs):
        self.native_target = copy.deepcopy(target)
        Path(output).write_bytes(Path(source).read_bytes())
        if self.mutate_source:
            Path(source).write_bytes(b"changed by fake native execution")
        return {"status": "verified", "artifact": {"path": str(output), "geometry": copy.deepcopy(self.output_geometry)},
                "execution": {"argv": [str(self.exe), "test-export-3mf"], "status": "completed", "exit_code": 0},
                "readback": {"status": "native_reopen_passed"}}

    def run_case(self, changes=None):
        with patch.object(module, "export_settings", side_effect=self.export), patch.object(module.native, "run_native", side_effect=self.copy_project):
            return module.configure_project_copy(self.target, self.source, self.root / "copy.3mf", self.root,
                changes if changes is not None else {"layer_height": 0.17, "wall_loops": 4},
                geometry_reader=lambda _: copy.deepcopy(self.geometry))

    def test_settings_are_read_back_without_an_override_and_existing_metadata_is_preserved(self):
        result = self.run_case()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertEqual(result["execution"]["argv"][-1], "test-export-3mf")
        for target in self.exports:
            self.assertFalse(set(target) & module._PROFILE_FIELDS)
        generated = json.loads(Path(self.native_target["native_settings"][0]).read_text())
        self.assertEqual(generated["machine_start_gcode"], self.before["machine_start_gcode"])
        self.assertEqual(generated["compatible_printers"], self.before["print_compatible_printers"])
        self.assertEqual(generated["name"], self.before["print_settings_id"])
        self.assertEqual(generated["from"], "User")
        self.assertEqual(generated["type"], "process")
        self.assertEqual(result["settings_verification"]["unexpected_changed_or_removed_keys"], [])

    def test_absolute_line_width_and_common_surface_pattern_contract(self):
        changes = {'line_width': 0.44, 'initial_layer_line_width': 0.48, 'inner_wall_line_width': 0.45, 'outer_wall_line_width': 0.42, 'internal_solid_infill_line_width': 0.46, 'skeleton_infill_line_width': 0.47, 'skin_infill_line_width': 0.43, 'sparse_infill_line_width': 0.49, 'support_line_width': 0.41, 'top_surface_line_width': 0.4, 'top_surface_pattern': 'concentric'}
        specs = module.normalize_changes(changes)
        for key, value in changes.items():
            self.assertTrue(module.setting_matches(str(value), specs[key]))
            with self.assertRaises(module.native.NativeCliError):
                module.normalize_changes({key: value}, scope="object")
        for key in ['line_width', 'initial_layer_line_width', 'inner_wall_line_width', 'outer_wall_line_width', 'internal_solid_infill_line_width', 'skeleton_infill_line_width', 'skin_infill_line_width', 'sparse_infill_line_width', 'support_line_width', 'top_surface_line_width']:
            for bad in ("100%", -0.1, 10.1, True):
                with self.subTest(key=key, bad=bad), self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes({key: bad})
        with self.assertRaises(module.native.NativeCliError):
            module.normalize_changes({"top_surface_pattern": "spiralinset"})

    def test_bottom_support_interface_and_slicing_mode_process_contract(self):
        for key, values in {
            "support_interface_bottom_layers": (-1, 0, 3, 100),
            "slicing_mode": ("regular", "even_odd", "close_holes"),
            "counterbore_hole_bridging": ("none", "partiallybridge", "sacrificiallayer"),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    specs = module.normalize_changes({key: value})
                    self.assertTrue(module.setting_matches(str(value), specs[key]))
                    for scope in ("object", "height_range"):
                        with self.assertRaises(module.native.NativeCliError):
                            module.normalize_changes({key: value}, scope=scope)
                    with self.assertRaises(module.native.NativeCliError):
                        module.normalize_changes({key: value}, mode="prusa")
        for key, values in {
            "support_interface_bottom_layers": (-2, 101, 1.5, True),
            "slicing_mode": ("invalid", 1, True),
            "counterbore_hole_bridging": ("invalid", "", 1, True),
        }.items():
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes({key: value})

    def test_prusa_geometry_export_success_cannot_hide_absent_persisted_settings(self):
        self.target["family"] = "prusa"
        self.before = {"layer_height": "0.3", "perimeters": "3", "fill_density": "20%", "machine_start_gcode": "G28\\nG1 X1 Y2"}
        self.after = dict(self.before)
        result = self.run_case()
        self.assertEqual(result["native_copy"]["status"], "verified")
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(result["settings_verification"]["requested_values"], {"layer_height": False, "perimeters": False})
        self.assertEqual(result["execution"]["exit_code"], 0)
        persisted = json.loads(Path(result["receipt_path"]).read_text())
        self.assertEqual(persisted["status"], "failed")

    def test_unrequested_setting_change_fails_even_when_requested_values_persist(self):
        self.after["printer_settings_id"] = "Unexpected other printer"
        result = self.run_case()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["settings_verification"]["unexpected_changed_or_removed_keys"], ["printer_settings_id"])

    def test_stock_orca_keeps_existing_override_slots_and_tracks_only_our_keys(self):
        self.target.update(name="OrcaSlicer", version="2.5.2")
        self.before["different_settings_to_system"] = ["enable_prime_tower", "filament_flow_ratio", ""]
        self.after["different_settings_to_system"] = ["enable_prime_tower;layer_height;wall_loops", "filament_flow_ratio", ""]
        result = self.run_case()
        self.assertEqual(result["status"], "verified")
        generated = json.loads(Path(self.native_target["native_settings"][0]).read_text())
        self.assertEqual(generated["different_settings_to_system"], self.after["different_settings_to_system"])
        self.assertEqual(result["native_tracking_updates"]["different_settings_to_system"]["before"], self.before["different_settings_to_system"])
        self.assertEqual(result["settings_verification"]["native_tracking_updates_persisted"], {"different_settings_to_system": True})

    def test_orca_255_tracks_bridge_density_without_duplicating_existing_overrides(self):
        self.target.update(name="OrcaSlicer", version="2.5.5")
        slots = ["enable_prime_tower;sparse_infill_density", "filament_flow_ratio", ""]
        self.before.update(bridge_density="100%", different_settings_to_system=slots)
        expected = [slots[0] + ";bridge_density", *slots[1:]]
        self.after = dict(self.before, bridge_density="93%", sparse_infill_density="24%",
                          different_settings_to_system=expected)
        result = self.run_case({"bridge_density": 93, "sparse_infill_density": 24})
        self.assertEqual(result["status"], "verified")
        generated = json.loads(Path(self.native_target["native_settings"][0]).read_text())
        self.assertEqual(generated["different_settings_to_system"], expected)
        self.assertTrue(result["settings_verification"]["native_tracking_updates_persisted"]["different_settings_to_system"])

    def test_dropped_native_override_tracking_does_not_claim_a_persistent_edit(self):
        self.target.update(name="OrcaSlicer", version="2.5.2")
        self.before["different_settings_to_system"] = ["enable_prime_tower", "", ""]
        self.after["different_settings_to_system"] = list(self.before["different_settings_to_system"])
        result = self.run_case()
        self.assertEqual(result["status"], "failed")
        self.assertTrue(all(result["settings_verification"]["requested_values"].values()))
        self.assertEqual(result["settings_verification"]["native_tracking_updates_persisted"], {"different_settings_to_system": False})

    def test_same_dimensions_with_changed_position_fails_before_settings_success(self):
        self.output_geometry["bbox_mm"] = {"min": [10, 0, 0], "max": [55, 30, 15]}
        result = self.run_case()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["geometry_check"]["checks"]["bbox_min"])
        self.assertNotIn("settings_verification", result)

    def test_source_mutation_cannot_leave_a_verified_effect_in_the_receipt(self):
        self.mutate_source = True
        result = self.run_case()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["input_unchanged"])
        self.assertFalse(result["requested_effects_verified"])
        self.assertFalse(json.loads(Path(result["receipt_path"]).read_text())["requested_effects_verified"])

    def test_unsupported_ambiguous_or_invalid_change_never_starts_native_work(self):
        cases = [{}, {"printer_settings_id": "other"}, {"wall_loops": 4, "perimeters": 4},
                 {"layer_height": True}, {"layer_height": ""}, {"layer_height": 0},
                 {"fill_density": "101%"}, {"wall_loops": 2.5}, {"bottom_shell_layers": -1}]
        with patch.object(module, "export_settings") as export:
            for changes in cases:
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    module.configure_project_copy(self.target, self.source, self.root / "copy.3mf", self.root, changes)
            export.assert_not_called()

    def test_typed_config_preserves_native_vector_shape_and_independently_reads_each_value(self):
        original = {"enable_support": "0", "seam_position": "aligned", "support_threshold_angle": "30",
                    "brim_width": "0", "ironing_flow": "10%", "outer_wall_speed": ["120", "90"]}
        self.before.update(original)
        self.after = dict(self.before, enable_support="1", seam_position="back", support_threshold_angle="45",
                          brim_width="5.5", ironing_flow="12%", outer_wall_speed=["60.0", "60"])
        result = self.run_case({"enable_support": True, "seam_position": "back", "support_threshold_angle": 45,
                                "brim_width": 5.5, "ironing_flow": 12, "outer_wall_speed": 60})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(all(result["settings_verification"]["requested_values"].values()))
        generated = json.loads(Path(self.native_target["native_settings"][0]).read_text())
        self.assertEqual(generated["outer_wall_speed"], ["60", "60"])
        self.assertEqual(generated["enable_support"], "1")
        self.assertEqual(generated["ironing_flow"], "12%")
        self.assertEqual({key: self.before[key] for key in original}, original)

    def test_successful_export_does_not_hide_ignored_boolean_enum_or_speed_variant(self):
        original = {"enable_support": "0", "seam_position": "aligned", "outer_wall_speed": ["120", "90"]}
        self.before.update(original)
        self.after = dict(self.before, outer_wall_speed=["60", "90"])
        result = self.run_case({"enable_support": True, "seam_position": "back", "outer_wall_speed": 60})
        self.assertEqual(result["native_copy"]["status"], "verified")
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(result["settings_verification"]["requested_values"],
                         {"enable_support": False, "seam_position": False, "outer_wall_speed": False})

    def test_pattern_arachne_shared_process_batch(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {'ironing_pattern': 'concentric', 'support_ironing_pattern': 'concentric', 'seam_slope_type': 'external', 'support_base_pattern': 'honeycomb', 'support_interface_pattern': 'concentric', 'wall_sequence': 'outer wall/inner wall', 'min_bead_width': 80, 'min_feature_size': 30, 'wall_transition_filter_deviation': 30, 'wall_transition_length': 90, 'slice_closing_radius': 0.06, 'enable_tower_interface_features': True}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 12)
        kinds = {"bool": "coBool", "number": "coFloat", "percent": "coPercent", "enum": "coEnum"}
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                defs = [targets[slug]["settings"][key][0] for slug in ("bambu", "orca", "snapmaker")]
                self.assertTrue(all(d["type"] == kinds[spec["kind"]] for d in defs))
                if spec["kind"] == "enum":
                    shared = set.intersection(*(set(d["literal_enum_values"]) for d in defs))
                    self.assertEqual(set(schema["enum"]), shared)
                    bad = "__unsupported_enum__"
                elif spec["kind"] == "percent":
                    self.assertEqual(schema["minimum"], 0)
                    self.assertEqual(schema["maximum"], 100)
                    self.assertTrue(all(d.get("maximum") is None for d in defs))
                    bad = 101
                elif spec["kind"] == "number":
                    self.assertEqual(schema["minimum"], 0)
                    bad = -1
                else:
                    bad = 2
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")

    def test_source_mapped_process_batch_has_exact_common_types_and_scope(self):
        from universal_slicer.source_settings import CATALOG_PATH
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        batch = {
            "top_surface_speed": 80, "internal_solid_infill_speed": [90, 100],
            "gap_infill_speed": 40, "travel_speed": 200,
            "initial_layer_speed": 25, "initial_layer_infill_speed": 35,
            "bridge_speed": 35, "top_shell_thickness": 0.8,
            "bottom_shell_thickness": 0.4, "infill_wall_overlap": 20,
            "bridge_flow": 0.95, "detect_thin_wall": True,
            "detect_overhang_wall": False, "reduce_crossing_wall": True,
            "support_interface_top_layers": 3, "support_object_xy_distance": 0.4,
            "skirt_loops": 2, "skirt_distance": 3,
        }
        kinds = {"speed_vector": "coFloats", "number": "coFloat",
                 "percent": "coPercent", "bool": "coBool", "count": "coInt"}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 18)
        for key, spec in specs.items():
            self.assertEqual(module.CHANGE_PROPERTIES[key]["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
            for slug in ("orca", "bambu", "snapmaker"):
                rows = catalog["targets"][slug]["settings"][key]
                self.assertEqual({row["type"] for row in rows}, {kinds[spec["kind"]]})
            for scope in ("object", "layer", "volume"):
                if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                    self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                else:
                    with self.assertRaises(ValueError):
                        module.normalize_changes({key: batch[key]}, scope=scope)
            with self.assertRaises(ValueError):
                module.normalize_changes({key: batch[key]}, mode="prusa")
        self.assertEqual(module.native_setting_value(specs["top_surface_speed"], ["60", "90"]), ["80", "80"])
        self.assertEqual(module.native_setting_value(specs["internal_solid_infill_speed"], ["60", "90"]), ["90", "100"])
        self.assertEqual(specs["infill_wall_overlap"]["native_json_value"], "20%")
        self.assertEqual(specs["detect_thin_wall"]["native_json_value"], "1")

    def test_exact_target_bridge_batch(self):
        changes = {"internal_bridge_flow": 0.9, "bridge_density": 95,
                   "internal_bridge_density": 90, "thick_internal_bridges": False,
                   "dont_filter_internal_bridges": "limited"}
        expected = ["0.9", "95%", "90%", "0", "limited"]
        targets = [{"name": "OrcaSlicer", "version": "2.5.2"},
                   {"name": "Snapmaker Orca", "version": "2.4.2"}]
        for target in targets:
            specs = module.normalize_changes(changes, target=target)
            self.assertEqual([specs[k]["native_json_value"] for k in changes], expected)
            for k in changes:
                expected_targets = list(targets)
                if k in {"internal_bridge_flow", "bridge_density", "internal_bridge_density"}:
                    expected_targets.append({"name": "OrcaSlicer", "version": "2.5.4"})
                expected_targets.append({"name": "OrcaSlicer", "version": "2.5.5"})
                for name, version in (("Snapmaker Orca", "2.4.3"), ("ElegooSlicer", "1.5.3.5"),
                                      ("Anycubic Slicer Next", "2.0.0.7"), ("Flash Studio Desktop", "1.7.26")):
                    expected_targets.append({"name": name, "version": version})
                self.assertEqual(module.CHANGE_PROPERTIES[k]["x-native-targets"], expected_targets)
                self.assertEqual(module.CHANGE_PROPERTIES[k]["x-native-scopes"], ["process"])
            external_limit, internal_limit = (125, 125) if target["name"] == "OrcaSlicer" else (120, 100)
            for invalid in ({"bridge_density": external_limit + 1}, {"bridge_density": 9},
                            {"internal_bridge_density": internal_limit + 1}, {"internal_bridge_flow": 2.1},
                            {"thick_internal_bridges": 1}, {"dont_filter_internal_bridges": "unknown"}):
                with self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes(invalid, target=target)
            for scope in ("object", "layer", "volume"):
                with self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes(changes, scope=scope, target=target)
        for target in (None, {"name": "Bambu Studio", "version": "02.09.02.65"},
                       {"name": "OrcaSlicer", "version": "2.5.3"},
                       {"name": "Snapmaker Orca", "version": "2.4.1"}):
            for key, value in changes.items():
                with self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes({key: value}, target=target)

    def test_bambu_exact_zero_speed_bounds_and_readback(self):
        from universal_slicer.source_settings import CATALOG_PATH
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        target = {"name": "Bambu Studio", "version": "02.09.02.65"}
        for key in module._BAMBU_ZERO_SPEED_KEYS:
            for slug, minimum in (("bambu", 0), ("orca", 1), ("snapmaker", 1)):
                self.assertEqual({row["minimum"] for row in catalog["targets"][slug]["settings"][key]}, {minimum})
            for value in (0, [0, 30]):
                spec = module.normalize_changes({key: value}, target=target)[key]
                self.assertTrue(module.setting_matches(spec["native_json_value"], spec))
                self.assertFalse(module.setting_matches(["-1"], spec))
                for other in (None, {"name": "Bambu Studio", "version": "02.09.02.62"},
                              {"name": "OrcaSlicer", "version": "2.5.2"},
                              {"name": "Snapmaker Orca", "version": "2.4.2"}):
                    with self.assertRaises(ValueError):
                        module.normalize_changes({key: value}, target=other)
            with self.assertRaises(ValueError):
                module.normalize_changes({key: -1}, target=target)
        for key in ("travel_speed", "initial_layer_infill_speed"):
            with self.assertRaises(ValueError):
                module.normalize_changes({key: 0}, target=target)

    def test_new_process_batch_bounds_reject_invalid_requests(self):
        for changes in ({"bridge_flow": 2.1}, {"skirt_distance": 55.1},
                        {"skirt_loops": 11}, {"support_object_xy_distance": -0.1},
                        {"infill_wall_overlap": 101}, {"travel_speed": 0},
                        {"top_surface_speed": [30, float("inf")]},
                        {"detect_thin_wall": "yes"}, {"support_interface_top_layers": 2.5}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                module.normalize_changes(changes)

    def test_tree_seam_infill_process_batch_matches_exact_sources(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {
            'bridge_no_support': True,
            'detect_narrow_internal_solid_infill': False,
            'enforce_support_layers': 2,
            'infill_combination': True,
            'infill_lock_depth': 1.5,
            'infill_shift_step': 0.6,
            'ironing_inset': 0.3,
            'is_infill_first': True,
            'max_bridge_length': 25,
            'seam_slope_min_length': 15,
            'seam_slope_steps': 12,
            'skeleton_infill_density': 30,
            'skin_infill_density': 32,
            'skin_infill_depth': 2.5,
            'support_bottom_interface_spacing': 0.65,
            'support_object_first_layer_gap': 0.25,
            'support_remove_small_overhang': False,
            'thick_bridges': True,
            'tree_support_branch_angle': 40,
            'tree_support_branch_diameter': 2.5,
            'tree_support_branch_diameter_angle': 6,
            'tree_support_branch_distance': 6,
            'wall_distribution_count': 2,
            'wall_transition_angle': 15,
        }
        kinds = {"bool": "coBool", "number": "coFloat", "count": "coInt", "percent": "coPercent"}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 24)
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                for slug in ("bambu", "orca", "snapmaker"):
                    rows = targets[slug]["settings"][key]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["type"], kinds[spec["kind"]])
                    for bound in ("minimum", "maximum"):
                        declared = rows[0].get(bound)
                        if bound == "maximum" and spec["kind"] == "count":
                            declared = min(declared if declared is not None else 2**31 - 1, 2**31 - 1)
                        self.assertEqual(schema.get(bound), declared)
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")
                bad = 1.2 if spec["kind"] in ("bool", "count") else float("inf")
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
                for bound, delta in (("minimum", -1), ("maximum", 1)):
                    if bound in schema:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: schema[bound] + delta})

    def test_precision_scarf_support_process_batch_matches_exact_sources(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {
            'filter_out_gap_fill': 0.35,
            'fuzzy_skin_first_layer': True,
            'fuzzy_skin_octaves': 5,
            'independent_support_layer_height': False,
            'interface_shells': True,
            'precise_outer_wall': True,
            'precise_z_height': True,
            'scarf_angle_threshold': 130,
            'seam_slope_conditional': True,
            'seam_slope_entire_loop': True,
            'seam_slope_inner_walls': False,
            'support_critical_regions_only': True,
            'support_expansion': 0.4,
            'support_interface_loop_pattern': True,
            'support_interface_not_for_body': False,
            'support_ironing_flow': 16,
            'support_ironing_spacing': 0.18,
            'xy_contour_compensation': -0.08,
            'xy_hole_compensation': 0.12,
            'raft_contact_distance': 0.18,
            'raft_expansion': 1.8,
            'raft_first_layer_density': 80,
        }
        kinds = {"bool": "coBool", "number": "coFloat", "count": "coInt", "percent": "coPercent"}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 22)
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                for slug in ("bambu", "orca", "snapmaker"):
                    rows = targets[slug]["settings"][key]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["type"], kinds[spec["kind"]])
                    for bound in ("minimum", "maximum"):
                        declared = rows[0].get(bound)
                        if bound == "maximum" and spec["kind"] == "count":
                            declared = min(declared if declared is not None else 2**31 - 1, 2**31 - 1)
                        self.assertEqual(schema.get(bound), declared)
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")
                bad = 1.2 if spec["kind"] in ("bool", "count") else float("inf")
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
                for bound, delta in (("minimum", -1), ("maximum", 1)):
                    if bound in schema:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: schema[bound] + delta})

    def test_interlocking_tower_process_batch_matches_exact_sources(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {
            'flush_into_infill': True,
            'flush_into_objects': True,
            'flush_into_support': False,
            'interlocking_beam': True,
            'interlocking_beam_layer_count': 3,
            'interlocking_beam_width': 0.9,
            'interlocking_boundary_avoidance': 3,
            'interlocking_depth': 3,
            'interlocking_orientation': 30,
            'mmu_segmented_region_interlocking_depth': 0.2,
            'mmu_segmented_region_max_width': 0.4,
            'prime_tower_enable_framework': True,
            'prime_tower_width': 45,
            'resolution': 0.02,
            'initial_layer_print_height': 0.24,
            'skirt_height': 2,
            'symmetric_infill_y_axis': True,
            'wipe_tower_no_sparse_layers': True,
            'wipe_tower_rotation_angle': 15,
        }
        kinds = {"bool": "coBool", "number": "coFloat", "count": "coInt", "percent": "coPercent"}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 19)
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                for slug in ("bambu", "orca", "snapmaker"):
                    rows = targets[slug]["settings"][key]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["type"], kinds[spec["kind"]])
                    for bound in ("minimum", "maximum"):
                        declared = rows[0].get(bound)
                        if bound == "maximum" and spec["kind"] == "count":
                            declared = min(declared if declared is not None else 2**31 - 1, 2**31 - 1)
                        self.assertEqual(schema.get(bound), declared)
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")
                bad = 1.2 if spec["kind"] in ("bool", "count") else float("inf")
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
                for bound, delta in (("minimum", -1), ("maximum", 1)):
                    if bound in schema:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: schema[bound] + delta})

    def test_native_count_bounds_and_exact_decimal_readback(self):
        keys = ("interlocking_beam_layer_count", "interlocking_boundary_avoidance",
                "interlocking_depth", "wall_loops")
        limit = 2**31 - 1
        for key in keys:
            self.assertEqual(module.CHANGE_PROPERTIES[key]["maximum"], limit)
            for good in (limit, str(limit), float(limit), str(limit) + ".0", "3e0"):
                with self.subTest(key=key, good=good):
                    spec = module.normalize_changes({key: good})[key]
                    self.assertEqual(spec["normalized_value"], int(float(good)))
                    self.assertEqual(spec["serialized_value"], str(int(float(good))))
                    self.assertEqual(spec["native_json_value"], spec["serialized_value"])
                    self.assertTrue(module.setting_matches(spec["serialized_value"], spec))
            for bad in (limit + 1, str(limit + 1), 9007199254740993,
                        "9007199254740993", 10**20, "1e20",
                        "2147483647.00000000000001", "2.9999999999999999999",
                        "1e-10000", "-1e-10000", -1, True, "NaN", "Infinity"):
                with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
            spec = module.normalize_changes({key: limit})[key]
            self.assertFalse(module.setting_matches(str(limit - 1), spec))
            self.assertFalse(module.setting_matches(str(limit + 1), spec))
            self.assertFalse(module.setting_matches("2147483647.00000000000001", spec))
        self.assertEqual(module.CHANGE_PROPERTIES["skirt_height"]["maximum"], 10000)
        with self.assertRaises(ValueError):
            module.normalize_changes({"skirt_height": 10001})
        self.assertEqual(module.normalize_changes({"interlocking_boundary_avoidance": 0})
                         ["interlocking_boundary_avoidance"]["serialized_value"], "0")

    def test_fuzzy_surface_common_process_batch(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {'draft_shield': 'enabled', 'fuzzy_skin': 'external', 'fuzzy_skin_mode': 'combined', 'fuzzy_skin_noise_type': 'perlin', 'fuzzy_skin_persistence': 0.6, 'fuzzy_skin_point_distance': 0.45, 'fuzzy_skin_scale': 1.5, 'fuzzy_skin_thickness': 0.25, 'raft_first_layer_expansion': 2.5, 'tree_support_tip_diameter': 1.2, 'tree_support_wall_count': 1}
        specs = module.normalize_changes(batch)
        self.assertEqual(len(specs), 11)
        kinds = {"number": "coFloat", "count": "coInt", "enum": "coEnum"}
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                defs = [targets[slug]["settings"][key][0] for slug in ("bambu", "orca", "snapmaker")]
                self.assertTrue(all(d["type"] == kinds[spec["kind"]] for d in defs))
                if spec["kind"] == "enum":
                    self.assertEqual(set(schema["enum"]), set.intersection(*(set(d["literal_enum_values"]) for d in defs)))
                    bad = "__unsupported_enum__"
                else:
                    mins = [d["minimum"] for d in defs if d.get("minimum") is not None]
                    maxs = [d["maximum"] for d in defs if d.get("maximum") is not None]
                    self.assertEqual(schema.get("minimum"), max(mins) if mins else None)
                    self.assertEqual(schema.get("maximum"), min(maxs) if maxs else None)
                    bad = min(maxs) + 1 if maxs else max(mins) - 1
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")

    def test_process_compound_and_flow_batch(self):
        from universal_slicer.source_settings import CATALOG_PATH
        targets = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
        batch = {'bottom_color_penetration_layers': 4, 'top_color_penetration_layers': 6, 'fill_multiline': 2, 'print_flow_ratio': 1.04, 'prime_tower_brim_width': 6, 'max_travel_detour_distance': '150%', 'seam_slope_start_height': 0.08, 'spiral_mode_max_xy_smoothing': '250%', 'spiral_mode_smooth': True}
        specs = module.normalize_changes(batch)
        kinds = {"number": "coFloat", "count": "coInt", "bool": "coBool",
                 "float_or_percent": "coFloatOrPercent"}
        self.assertEqual(len(specs), 9)
        for key, spec in specs.items():
            with self.subTest(key=key):
                schema = module.CHANGE_PROPERTIES[key]
                self.assertEqual(schema["x-native-scopes"], ["process", "object", "layer"] if key in REGION_SCOPE_KEYS else ["process", "object"] if key in OBJECT_SCOPE_KEYS else ["process"])
                defs = [targets[slug]["settings"][key][0] for slug in ("bambu", "orca", "snapmaker")]
                self.assertTrue(all(d["type"] == kinds[spec["kind"]] for d in defs))
                self.assertTrue(module.setting_matches(spec["serialized_value"], spec))
                for scope in ("object", "layer", "volume"):
                    if (key in REGION_SCOPE_KEYS and scope != "volume") or (key in OBJECT_SCOPE_KEYS and scope == "object"):
                        self.assertIn(key, module.normalize_changes({key: batch[key]}, scope=scope))
                    else:
                        with self.assertRaises(ValueError):
                            module.normalize_changes({key: batch[key]}, scope=scope)
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: batch[key]}, mode="prusa")
        for key in ("max_travel_detour_distance", "seam_slope_start_height", "spiral_mode_max_xy_smoothing"):
            percent = module.normalize_changes({key: "150%"})[key]
            absolute = module.normalize_changes({key: 150})[key]
            self.assertEqual(percent["serialized_value"], "150%")
            self.assertEqual(absolute["serialized_value"], "150")
            self.assertFalse(module.setting_matches("150", percent))
            self.assertFalse(module.setting_matches("150%", absolute))
            self.assertTrue(module.setting_matches("150.0%", percent))
            for bad in (True, "-1%", -1, "nan%", "inf%", "15%%", [], {}):
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: bad})
        for bad in (1001, "1001%"):
            with self.assertRaises(ValueError):
                module.normalize_changes({"spiral_mode_max_xy_smoothing": bad})

    def test_region_settings_object_and_height_range_contract(self):
        batch = {'top_shell_thickness': 0.9, 'bottom_shell_thickness': 0.8, 'infill_wall_overlap': 22, 'bridge_flow': 0.94, 'detect_thin_wall': True, 'top_surface_density': 90, 'bottom_surface_density': 95, 'infill_direction': 37, 'minimum_sparse_infill_area': 12, 'ironing_inset': 0.15, 'infill_combination': True, 'alternate_extra_wall': True, 'bridge_angle': 30, 'fill_multiline': 2, 'filter_out_gap_fill': 0.12}
        for scope in ("process", "object", "layer"):
            specs = module.normalize_changes(batch, scope=scope)
            self.assertEqual(set(specs), set(batch))
            for key, spec in specs.items():
                self.assertEqual(module.CHANGE_PROPERTIES[key]["x-native-scopes"], ["process", "object", "layer"])
                self.assertTrue(module.setting_matches(spec["serialized_value"], spec))
        with self.assertRaises(ValueError):
            module.normalize_changes(batch, scope="volume")
        with self.assertRaises(ValueError):
            module.normalize_changes(batch, mode="prusa", scope="object")

    def test_object_support_settings_contract(self):
        batch = {'bridge_no_support': True, 'detect_narrow_internal_solid_infill': True, 'enforce_support_layers': 3, 'independent_support_layer_height': True, 'interface_shells': True, 'max_bridge_length': 30, 'precise_z_height': True, 'raft_contact_distance': 0.15, 'raft_expansion': 1.2, 'raft_first_layer_density': 85, 'raft_first_layer_expansion': 1.5, 'support_angle': 35, 'support_base_pattern_spacing': 3.5, 'support_bottom_interface_spacing': 0.6, 'support_critical_regions_only': True, 'support_expansion': 0.4, 'support_interface_loop_pattern': True, 'support_interface_not_for_body': True, 'support_interface_spacing': 0.35, 'support_interface_top_layers': 3, 'support_object_first_layer_gap': 0.25, 'support_object_xy_distance': 0.45, 'support_remove_small_overhang': True, 'tree_support_tip_diameter': 0.75, 'tree_support_wall_count': 2, 'thick_bridges': True}
        for scope in ("process", "object"):
            specs = module.normalize_changes(batch, scope=scope)
            self.assertEqual(set(specs), set(batch))
            for key, spec in specs.items():
                self.assertEqual(module.CHANGE_PROPERTIES[key]["x-native-scopes"], ["process", "object"])
                self.assertTrue(module.setting_matches(spec["serialized_value"], spec))
        for scope in ("layer", "volume"):
            with self.assertRaises(ValueError):
                module.normalize_changes(batch, scope=scope)
        with self.assertRaises(ValueError):
            module.normalize_changes(batch, mode="prusa", scope="object")

    def test_region_surface_seam_infill_scope_contract(self):
        batch = {'ironing_pattern': 'concentric', 'seam_slope_type': 'external', 'wall_sequence': 'outer wall/inner wall', 'detect_overhang_wall': True, 'infill_lock_depth': 0.5, 'infill_shift_step': 0.3, 'seam_slope_min_length': 5, 'seam_slope_steps': 8, 'skeleton_infill_density': 20, 'skin_infill_density': 35, 'skin_infill_depth': 0.6, 'fuzzy_skin_first_layer': True, 'fuzzy_skin_octaves': 3, 'precise_outer_wall': True, 'seam_slope_conditional': True, 'seam_slope_entire_loop': True, 'seam_slope_inner_walls': True, 'symmetric_infill_y_axis': True, 'fuzzy_skin': 'external', 'fuzzy_skin_mode': 'displacement', 'fuzzy_skin_noise_type': 'perlin', 'fuzzy_skin_persistence': 0.6, 'fuzzy_skin_point_distance': 0.8, 'fuzzy_skin_scale': 2, 'fuzzy_skin_thickness': 0.2, 'bottom_color_penetration_layers': 3, 'top_color_penetration_layers': 3, 'print_flow_ratio': 0.98}
        for scope in ("process", "object", "layer"):
            specs = module.normalize_changes(batch, scope=scope)
            self.assertEqual(set(specs), set(batch))
            for key, spec in specs.items():
                self.assertEqual(module.CHANGE_PROPERTIES[key]["x-native-scopes"], ["process", "object", "layer"])
                self.assertTrue(module.setting_matches(spec["serialized_value"], spec))
        for key, value in batch.items():
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: value}, scope="volume")
                with self.assertRaises(ValueError):
                    module.normalize_changes({key: value}, mode="prusa", scope="object")

    def test_native_scalar_comparison_keeps_percent_and_array_shape_semantics(self):
        self.assertTrue(module.native_values_equal(["12.0", "15%"], [12, "15.000%"]))
        self.assertFalse(module.native_values_equal("15%", 15))
        self.assertFalse(module.native_values_equal(["60"], ["60", "60"]))
        self.assertFalse(module.native_values_equal(["60"], "60"))
        spec = module.normalize_changes({"outer_wall_speed": [60, 80]})["outer_wall_speed"]
        self.assertTrue(module.setting_matches("60.000,80", spec))
        self.assertFalse(module.setting_matches(["60", "80", "80"], spec))
        self.assertFalse(module.setting_matches(["60", "60"], spec))

    def test_typed_setting_scope_and_cross_family_differences_are_not_silently_ignored(self):
        cases = [({"enable_prime_tower": True}, "orca", "object"),
                 ({"support_type": "normal(auto)"}, "orca", "layer"),
                 ({"enable_support": True}, "orca", "volume"),
                 ({"layer_height": 0.12}, "orca", "volume"),
                 ({"seam_position": "back"}, "orca", "volume"),
                 ({"enable_support": True}, "prusa", "process"),
                 ({"adaptive_layer_height": True}, "orca", "process"),
                 ({"support_style": "organic"}, "orca", "process"),
                 ({"support_style": "tree_organic"}, "orca", "process"),
                 ({"support_threshold_angle": 0}, "orca", "process"),
                 ({"support_threshold_angle": 91}, "orca", "process"),
                 ({"brim_object_gap": 2.01}, "orca", "process"),
                 ({"outer_wall_speed": []}, "orca", "process"),
                 ({"outer_wall_speed": [60, float("nan")]}, "orca", "process"),
                 ({"outer_wall_speed": [60, True]}, "orca", "process"),
                 ({"enable_support": "yes"}, "orca", "process")]
        for changes, mode, scope in cases:
            with self.subTest(changes=changes, mode=mode, scope=scope), self.assertRaises(ValueError):
                module.normalize_changes(changes, mode, scope)
        self.assertEqual(module.CHANGE_PROPERTIES["enable_prime_tower"]["x-native-scopes"], ["process"])
        self.assertNotIn("adaptive_layer_height", module.CHANGE_PROPERTIES)
        volume = module.normalize_changes({"wall_loops": 3, "sparse_infill_density": 35,
                                          "top_shell_layers": 4, "bottom_shell_layers": 2,
                                          "sparse_infill_pattern": "gyroid", "ironing_type": "top",
                                          "outer_wall_speed": 50}, scope="volume")
        self.assertEqual(len(volume), 7)


if __name__ == "__main__":
    unittest.main()
