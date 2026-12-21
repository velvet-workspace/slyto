"""Contract tests with synthetic metadata; these are not native execution proof."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import model_edit as edit


class ModelEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.mesh = self.root / "mesh.stl"
        self.mesh.write_bytes(b"synthetic source placeholder")
        self.plates = [{"id": "plate-a", "name": "Fixture plate", "objects": [
            {"id": "left", "source": str(self.mesh), "translation_mm": [5, 0, 0], "filament_id": 1,
             "group_id": 2, "settings": {"wall_loops": 3},
             "height_ranges": [{"min_z": 2, "max_z": 4, "settings": {"sparse_infill_density": 25}}]},
            {"id": "right", "source": str(self.mesh), "translation_mm": [30, 0, 0], "filament_id": 2,
             "group_id": 2, "settings": {"wall_loops": 3},
             "height_ranges": [{"min_z": 2, "max_z": 4, "settings": {"sparse_infill_density": 25}}]},
        ]}]
        self.recipe = edit.normalize_recipe(self.plates)

    def states(self):
        base_object = {"bbox_mm": {"min": [0, 0, 0], "max": [20, 30, 10]},
                       "native_metadata": {"parts": [{"id": "1", "settings": {}}]},
                       "mesh_parts": [{"object_id": "1", "model_part": "3D/source.model", "component_path": [0],
                           "bbox_mm": {"min": [0, 0, 0], "max": [20, 30, 10]}, "vertices": 8, "triangles": 12}]}
        baseline = {"objects": [copy.deepcopy(base_object), copy.deepcopy(base_object)]}
        geometry = {"status": "PASS", "object_count": 1, "instance_count": 1,
                    "dimensions_mm": [45, 30, 10], "bbox_mm": {"min": [5, 0, 0], "max": [50, 30, 10]}}
        obj = {"object_id": "9", "instance_id": "9@0", "bbox_mm": copy.deepcopy(geometry["bbox_mm"]),
               "native_metadata": {"settings": {"name": "assemble_2", "wall_loops": "3"},
                    "parts": [{"id": "7", "subtype": "normal_part", "settings": {"extruder": "1"}},
                              {"id": "8", "subtype": "normal_part", "settings": {"extruder": "2"}}]},
               "height_ranges": [{"min_z": 2, "max_z": 4, "settings": {"sparse_infill_density": "25%"}}],
               "mesh_parts": [{"object_id": oid, "model_part": "3D/native-group.model", "component_path": [i],
                               "bbox_mm": {"min": [x, 0, 0], "max": [x+20, 30, 10]}, "vertices": 8, "triangles": 12}
                              for i, (oid, x) in enumerate((("7", 5), ("8", 30)))]}
        state = {"geometry": geometry, "objects": [obj], "plates": [{"plater_name": "Fixture plate",
                 "instances": [{"object_id": "9", "instance_id": "0"}]}]}
        return baseline, state

    def test_native_copies_use_independent_offsets_and_group_range_override(self):
        protocol = edit.native_recipe(self.recipe)
        objects = protocol["plates"][0]["objects"]
        self.assertEqual([obj["count"] for obj in objects], [1, 1])
        self.assertEqual([obj["pos_x"] for obj in objects], [[5.0], [30.0]])
        group = protocol["plates"][0]["assembled_params"][0]
        self.assertEqual(group["assemble_index"], 2)
        self.assertEqual(group["height_ranges"][0]["range_params"], {"sparse_infill_density": "25%"})
        baseline = edit.native_recipe(self.recipe, baseline=True)["plates"][0]["objects"]
        self.assertTrue(all(obj["pos_x"] == [0] and obj["assemble_index"] == [0] for obj in baseline))

    def test_saved_metadata_and_placement_must_match_not_only_counts(self):
        baseline, state = self.states()
        self.assertEqual(edit.verify_effects(self.recipe, baseline, state)["status"], "passed")
        for mutation in ("filament", "bounds", "settings", "range", "plate", "membership"):
            changed = copy.deepcopy(state)
            row = changed["objects"][0]
            if mutation == "filament": row["native_metadata"]["parts"][1]["settings"]["extruder"] = "1"
            elif mutation == "bounds": row["bbox_mm"]["min"][0] = 6
            elif mutation == "settings": row["native_metadata"]["settings"]["wall_loops"] = "2"
            elif mutation == "range": row["height_ranges"][0]["settings"]["sparse_infill_density"] = "15%"
            elif mutation == "plate": changed["plates"][0]["plater_name"] = "ignored name"
            else: changed["plates"][0]["instances"] = []
            with self.subTest(mutation=mutation):
                self.assertEqual(edit.verify_effects(self.recipe, baseline, changed)["status"], "failed")

    def test_bambu_attribute_statistics_are_not_process_settings(self):
        node = ET.fromstring('<object><metadata key="wall_loops" value="3"/><metadata face_count="12"/></object>')
        self.assertEqual(edit._metadata_values(node), {"wall_loops": "3"})

    def test_typed_recipe_settings_require_actual_boolean_enum_and_vector_readback(self):
        changed = copy.deepcopy(self.plates)
        for row in changed[0]["objects"]:
            row["settings"].update(enable_support=True, seam_position="back", outer_wall_speed=[60, 80])
            row["height_ranges"][0]["settings"]["sparse_infill_pattern"] = "gyroid"
        recipe = edit.normalize_recipe(changed)
        baseline, state = self.states()
        state["objects"][0]["native_metadata"]["settings"].update(enable_support="1", seam_position="back", outer_wall_speed="60,80")
        state["objects"][0]["height_ranges"][0]["settings"]["sparse_infill_pattern"] = "gyroid"
        self.assertEqual(edit.verify_effects(recipe, baseline, state)["status"], "passed")
        for key, value in (("enable_support", "0"), ("seam_position", "aligned"), ("outer_wall_speed", "60,60")):
            ignored = copy.deepcopy(state)
            ignored["objects"][0]["native_metadata"]["settings"][key] = value
            with self.subTest(key=key):
                self.assertEqual(edit.verify_effects(recipe, baseline, ignored)["status"], "failed")

    def test_global_and_object_only_settings_cannot_be_requested_at_wrong_recipe_scope(self):
        changed = copy.deepcopy(self.plates)
        changed[0]["objects"][0]["settings"]["enable_prime_tower"] = True
        with self.assertRaisesRegex(edit.native.NativeCliError, "object scope"):
            edit.normalize_recipe(changed)
        changed = copy.deepcopy(self.plates)
        changed[0]["objects"][0]["height_ranges"][0]["settings"]["support_type"] = "normal(auto)"
        with self.assertRaisesRegex(edit.native.NativeCliError, "layer scope"):
            edit.normalize_recipe(changed)

    def test_group_union_cannot_hide_ignored_part_position_swap(self):
        baseline, unchanged = self.states()
        plates = copy.deepcopy(self.plates)
        rows = plates[0]["objects"]
        rows[0]["translation_mm"], rows[1]["translation_mm"] = rows[1]["translation_mm"], rows[0]["translation_mm"]
        result = edit.verify_effects(edit.normalize_recipe(plates), baseline, unchanged)
        self.assertTrue(result["checks"]["object_0.placement_bounds"])
        self.assertFalse(result["checks"]["object_0.part_placement_bounds"])
        self.assertEqual(result["status"], "failed")

    def test_ambiguous_native_part_id_never_uses_order_as_identity(self):
        baseline, state = self.states()
        state["objects"][0]["mesh_parts"][1].update(object_id="7", model_part="3D/other.model")
        result = edit.verify_effects(self.recipe, baseline, state)
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["checks"]["mesh_part_identity"])

    def test_ignored_object_or_range_override_removal_is_detected(self):
        baseline, state = self.states()
        plates = copy.deepcopy(self.plates)
        for row in plates[0]["objects"]:
            row["settings"] = {}
        result = edit.verify_effects(edit.normalize_recipe(plates), baseline, state)
        self.assertFalse(result["checks"]["object_0.object_settings"])
        self.assertEqual(result["status"], "failed")
        state["objects"][0]["height_ranges"][0]["settings"]["wall_loops"] = "5"
        result = edit.verify_effects(self.recipe, baseline, state)
        self.assertFalse(result["checks"]["object_0.height_ranges"])
        self.assertEqual(result["status"], "failed")

    def test_bambu_normal_volume_can_only_duplicate_exact_parent_settings(self):
        baseline, state = self.states()
        for part in state["objects"][0]["native_metadata"]["parts"]:
            part["settings"]["wall_loops"] = "3"
        self.assertEqual(edit.verify_effects(self.recipe, baseline, state)["status"], "passed")
        state["objects"][0]["native_metadata"]["parts"][1]["settings"]["wall_loops"] = "2"
        self.assertEqual(edit.verify_effects(self.recipe, baseline, state)["status"], "failed")

    def test_recipe_source_hash_and_unknown_fields_are_not_ignored(self):
        self.mesh.write_bytes(b"changed source")
        with self.assertRaisesRegex(edit.native.NativeCliError, "source changed"):
            edit.normalize_recipe(self.recipe["plates"])
        changed = copy.deepcopy(self.plates)
        changed[0]["objects"][0]["name"] = "not a native recipe field"
        with self.assertRaisesRegex(edit.native.NativeCliError, "renaming"):
            edit.normalize_recipe(changed)

    def test_conflicting_multipart_settings_and_overlapping_ranges_are_rejected(self):
        changed = copy.deepcopy(self.plates)
        changed[0]["objects"][1]["settings"]["wall_loops"] = 4
        with self.assertRaisesRegex(edit.native.NativeCliError, "identical"):
            edit.normalize_recipe(changed)
        changed = copy.deepcopy(self.plates)
        changed[0]["objects"][0]["height_ranges"].append({"min_z": 3, "max_z": 5, "settings": {"wall_loops": 4}})
        with self.assertRaisesRegex(edit.native.NativeCliError, "overlap"):
            edit.normalize_recipe(changed)

    def test_native_reopen_semantic_failure_has_no_success_recipe_binding(self):
        binary = self.root / "fake-slicer"
        binary.write_bytes(b"not an executable")
        profiles = []
        for name in ("machine", "process", "filament-1", "filament-2"):
            path = self.root / (name + ".json")
            path.write_text("{}")
            profiles.append(str(path))
        target = {"id": "test", "family": "orca", "path": str(binary), "version": "test",
                  "native_settings": profiles[:2], "native_filaments": profiles[2:]}
        baseline, saved = self.states()
        reopened = copy.deepcopy(saved)
        reopened["objects"][0]["native_metadata"]["settings"]["wall_loops"] = "2"

        def fake_execute(argv, run_dir, label, timeout):
            destination = Path(argv[argv.index("--export-3mf") + 1])
            destination.write_bytes(b"synthetic project output " + label.encode())
            return {"status": "completed", "exit_code": 0, "argv": argv}

        def fake_archive(path):
            return {"path": str(path), "sha256": edit.native._sha256(path), "size_bytes": path.stat().st_size}

        with patch.object(edit.native, "_execute", side_effect=fake_execute), \
             patch.object(edit.native, "_archive_evidence", side_effect=fake_archive), \
             patch.object(edit, "read_assembly_state", side_effect=[baseline, saved, reopened]):
            result = edit.assemble_project_copy(target, self.plates, self.root / "assembled.3mf", self.root)
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertEqual(result["readback"]["execution"]["exit_code"], 0)
        self.assertNotIn("output_binding", result["recipe"])
        self.assertEqual(json.loads(Path(result["receipt_path"]).read_text())["status"], "failed")

    def test_recipe_edits_preserve_source_and_distinguish_absolute_delta_moves(self):
        source = copy.deepcopy(self.recipe)
        edited = edit.apply_recipe_edits(source, [
            {"op": "set_group", "object_id": "left", "group_id": 0},
            {"op": "set_group", "object_id": "right", "group_id": 0},
            {"op": "move_object", "object_id": "left", "translation_mm": [10, 20, 0]},
            {"op": "translate_object", "object_id": "left", "delta_mm": [3, -2, 0]},
            {"op": "clone_object", "object_id": "left", "new_id": "copy", "translation_mm": [80, 20, 0]},
            {"op": "create_plate", "plate": {"id": "second", "name": "Second plate"}},
            {"op": "move_to_plate", "object_id": "right", "plate_id": "second"},
            {"op": "remove_object", "object_id": "copy"},
            {"op": "configure_object", "object_id": "left", "settings": {"perimeters": 5}},
            {"op": "reorder_plates", "plate_ids": ["second", "plate-a"]},
        ])
        self.assertEqual(source, self.recipe)
        self.assertEqual([p["id"] for p in edited["plates"]], ["second", "plate-a"])
        left = edited["plates"][1]["objects"][0]
        self.assertEqual(left["translation_mm"], [13, 18, 0])
        self.assertEqual(left["settings"], {"wall_loops": "5"})
        self.assertEqual(edited["plates"][0]["objects"][0]["id"], "right")

    def test_recipe_rejects_noop_unknown_fields_and_deleted_all_objects(self):
        for operations in ([{"op": "translate_object", "object_id": "left", "delta_mm": [0, 0, 0]}],
                           [{"op": "move_object", "object_id": "left", "translation_mm": [1, 2, 3], "mirror": True}],
                           [{"op": "delete_plate", "plate_id": "plate-a"}]):
            with self.subTest(operations=operations), self.assertRaises(edit.native.NativeCliError):
                edit.apply_recipe_edits(self.recipe, operations)

    def test_recipe_proof_binds_saved_project_and_recipe_hash(self):
        binary = self.root / "slicer.exe"
        binary.write_bytes(b"synthetic target")
        target = {"id": "sample", "version": "2.5.2", "family": "orca", "path": str(binary)}
        native_profiles = {"native_settings": [], "native_filaments": []}
        saved = self.root / "saved.3mf"
        saved.write_bytes(b"synthetic previously verified artifact")
        recipe_path = self.root / "recipe.json"
        recipe = {**self.recipe, "target": target, "native_profiles": native_profiles,
                  "output_binding": {"path": str(saved), "sha256": edit.native._sha256(saved)}}
        recipe_path.write_text(json.dumps(recipe))
        prior = {"status": "verified", "requested_effects_verified": True, "method": "native_assembly_project_copy",
                 "recipe": {"path": str(recipe_path), "sha256": edit.native._sha256(recipe_path)},
                 "artifact": recipe["output_binding"], "inputs": [{"path": str(binary), "sha256": edit.native._sha256(binary)}]}
        (self.root / "receipt.json").write_text(json.dumps(prior))
        self.assertEqual(edit._load_owned_recipe(target, recipe_path, self.root, False)[0], recipe)
        original_saved = saved.read_bytes()
        saved.write_bytes(b"external user edits")
        with self.assertRaisesRegex(edit.native.NativeCliError, "Bound saved project changed"):
            edit._load_owned_recipe(target, recipe_path, self.root, False)
        saved.write_bytes(original_saved)
        recipe["plates"][0]["name"] = "modified recipe"
        recipe_path.write_text(json.dumps(recipe))
        with self.assertRaisesRegex(edit.native.NativeCliError, "retained successful native proof"):
            edit._load_owned_recipe(target, recipe_path, self.root, False)

    def test_modifier_requires_saved_subtype_and_volume_settings(self):
        plates = copy.deepcopy(self.plates)
        modifier = plates[0]["objects"][1]
        modifier.update(subtype="modifier_part", settings={"sparse_infill_density": 50}, height_ranges=[])
        recipe = edit.normalize_recipe(plates)
        baseline, state = self.states()
        state["objects"][0]["native_metadata"]["parts"][1].update(
            subtype="modifier_part", settings={"extruder": "2", "sparse_infill_density": "50%"})
        self.assertEqual(edit.verify_effects(recipe, baseline, state)["status"], "passed")
        state["objects"][0]["native_metadata"]["parts"][1]["subtype"] = "normal_part"
        self.assertEqual(edit.verify_effects(recipe, baseline, state)["status"], "failed")
        protocol = edit.native_recipe(recipe)
        self.assertEqual(protocol["plates"][0]["assembled_params"][0]["print_params"], {"wall_loops": "3"})
        self.assertNotIn("subtype", edit.native_recipe(recipe, baseline=True)["plates"][0]["objects"][1])

    def test_modifier_rejects_object_settings_that_native_region_cannot_apply(self):
        for key, value in (("enable_support", True), ("seam_position", "back"), ("brim_width", 3), ("layer_height", 0.12)):
            plates = copy.deepcopy(self.plates)
            plates[0]["objects"][1].update(subtype="modifier_part", settings={key: value}, height_ranges=[])
            with self.subTest(key=key), self.assertRaisesRegex(edit.native.NativeCliError, "volume scope"):
                edit.normalize_recipe(plates)

    def test_unknown_or_wrong_target_subtype_never_reaches_native_execution(self):
        plates = copy.deepcopy(self.plates)
        plates[0]["objects"][1].update(subtype="modifier_part", settings={}, height_ranges=[])
        binary = self.root / "orca.exe"
        binary.write_bytes(b"synthetic target")
        target = {"id": "sample", "name": "OrcaSlicer", "version": "2.5.2", "family": "orca", "path": str(binary)}
        with patch.object(edit.native, "_execute") as execute:
            with self.assertRaisesRegex(edit.native.NativeCliError, "Bambu Studio"):
                edit.assemble_project_copy(target, plates, self.root / "copy.3mf", self.root)
            execute.assert_not_called()
        plates[0]["objects"][1]["subtype"] = "misspelled_modifier"
        with self.assertRaisesRegex(edit.native.NativeCliError, "Unknown native volume subtype"):
            edit.normalize_recipe(plates)


if __name__ == "__main__":
    unittest.main()
