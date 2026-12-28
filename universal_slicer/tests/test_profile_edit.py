"""Profile-copy/readback contracts; mocked exports are not native proof."""
from __future__ import annotations
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import profile_edit as module


class ProfileEditContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-profile-edit-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.machine = self.root / "machine.json"
        self.process = self.root / "process.json"
        self.filament = self.root / "filament.json"
        self.wrapper = self.root / "profile.json"
        self.source = self.root / "probe.stl"
        self.source.write_bytes(b"fake probe; no native execution")
        self.machine.write_text('{"type":"machine","name":"Selected printer"}')
        self.filament.write_text('{"type":"filament"}')
        self.process_data = {"name": "Selected process", "type": "process", "from": "system",
                             "layer_height": "0.2", "enable_support": "0", "seam_position": "aligned",
                             "sparse_infill_density": "15%", "nozzle_diameter": ["0.4"] * 4,
                             "fixture_additional_native_field": "17", "fixture_vector": ["1", "2"],
                             "fixture_source_only": "unknown to native export"}
        self.wrapper_data = {"backend": "orcaslicer", "native_config": str(self.machine),
                             "native_settings": [str(self.machine), str(self.process)],
                             "native_filaments": [str(self.filament), str(self.filament)],
                             "machine": {"name": "Selected printer"}, "velvetos": {"original": "retain"}}
        self.process.write_text(json.dumps(self.process_data))
        self.wrapper.write_text(json.dumps(self.wrapper_data))
        self.target = {"id": "test", "name": "OrcaSlicer", "version": "2.5.2", "family": "orca", "path": "not-executed.exe"}
        self.calls = []
        self.ignored = set()
        self.unexpected = self.mutate_source = False
        for name, handler in (("load_selected_profile", self.load_profile), ("export_settings", self.export)):
            patcher = patch.object(module, name, side_effect=handler)
            patcher.start()
            self.addCleanup(patcher.stop)

    def load_profile(self, path, target):
        data = json.loads(Path(path).read_text())
        return {key: data[key] for key in ("native_config", "native_settings", "native_filaments")} | {
            "selected_profile": {"machine_name": data["machine"]["name"]}}

    def export(self, target, source, output, workspace, **kwargs):
        self.calls.append(copy.deepcopy(target))
        process = Path(target["native_settings"][1])
        data = json.loads(process.read_text())
        data.pop("fixture_source_only", None)
        if process != self.process:
            if data.get("fixture_additional_native_field") == "native-reject":
                return {"status": "failed", "error": "fake native parser rejected value", "execution": {"exit_code": 1, "status": "failed"}}
            for key in self.ignored:
                data[key] = self.process_data[key]
            if self.unexpected:
                data["layer_height"] = "0.3"
            if self.mutate_source:
                self.process.write_text('{"changed":true}')
        Path(output).write_text(json.dumps(data))
        return {"status": "verified", "artifact": {"path": str(output)},
                "execution": {"exit_code": 0, "status": "completed", "argv": ["fake", "--export-settings", str(output)]}}

    def configure(self, changes=None):
        return module.configure_process_profile_copy(self.target, self.wrapper, self.source,
            changes if changes is not None else {"enable_support": True, "seam_position": "back", "sparse_infill_density": 22}, self.root)

    def test_native_typed_and_additional_existing_keys_are_read_back_from_new_profile(self):
        originals = {p: p.read_bytes() for p in (self.process, self.wrapper, self.machine, self.filament)}
        result = self.configure({"enable_support": True, "sparse_infill_density": 22,
                                 "fixture_additional_native_field": 25, "fixture_vector": [3, 4]})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        process = json.loads(Path(result["process_copy"]["path"]).read_text())
        self.assertEqual(process["enable_support"], "1")
        self.assertEqual(process["sparse_infill_density"], "22%")
        self.assertEqual(process["fixture_vector"], ["3", "4"])
        self.assertEqual(process["nozzle_diameter"], ["0.4"] * 4)
        wrapper = json.loads(Path(result["profile_path"]).read_text())
        self.assertEqual(wrapper["native_filaments"], self.wrapper_data["native_filaments"])
        self.assertEqual(wrapper["velvetos"]["original"], "retain")
        self.assertTrue(all(p.read_bytes() == value for p, value in originals.items()))
        self.assertEqual(len(self.calls), 2)

    def test_exact_target_is_preserved_for_typed_profile_copy(self):
        self.target["version"] = "2.5.4"
        self.process_data.update(bridge_density="100%", internal_bridge_density="100%", internal_bridge_flow="1")
        self.process.write_text(json.dumps(self.process_data))
        result = self.configure({"bridge_density": 95, "internal_bridge_density": 90, "internal_bridge_flow": 0.9})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertEqual(len(self.calls), 2)
        self.target["version"] = "2.5.3"
        with self.assertRaises(module.native.NativeCliError):
            self.configure({"bridge_density": 95})
        self.assertEqual(len(self.calls), 2)

    def test_inspection_reports_only_native_exported_existing_process_keys(self):
        result = module.inspect_process_profile(self.target, self.wrapper, self.source, self.root)
        self.assertEqual(result["status"], "verified")
        self.assertIn("enable_support", result["editable_keys"])
        self.assertNotIn("nozzle_diameter", result["editable_keys"])
        self.assertNotIn("name", result["editable_keys"])
        self.assertEqual(result["native_unrecognized_source_keys"], ["fixture_source_only"])
        self.assertEqual(result["setting_count"], len(result["effective_values"]))

    def test_process_path_alias_is_replaced_by_the_verified_copy(self):
        alias_directory = self.root / "path-alias"
        alias_directory.mkdir()
        alias = alias_directory / ".." / self.process.name
        self.wrapper_data["native_settings"][1] = str(alias)
        self.wrapper.write_text(json.dumps(self.wrapper_data))
        originals = {p: p.read_bytes() for p in (self.process, self.wrapper, self.machine, self.filament)}

        result = self.configure()

        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertEqual(Path(result["source_process"]["path"]), self.process.resolve())
        self.assertEqual(self.calls[0]["native_settings"][1], str(alias))
        self.assertEqual(Path(self.calls[1]["native_settings"][1]), Path(result["process_copy"]["path"]))
        self.assertNotEqual(Path(self.calls[1]["native_settings"][1]).resolve(), self.process.resolve())
        self.assertTrue(all(p.read_bytes() == value for p, value in originals.items()))

    def test_explicit_vector_requires_matching_native_shape(self):
        key = "fixture_additional_native_field"
        original_export = self.export

        def native_export(target, source, output, workspace, **kwargs):
            result = original_export(target, source, output, workspace, **kwargs)
            data = json.loads(Path(output).read_text())
            if not isinstance(data[key], list):
                data[key] = ["17", "21%"]
                Path(output).write_text(json.dumps(data))
            return result

        with patch.object(module, "export_settings", side_effect=native_export):
            result = self.configure({key: [15, 23]})
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["value_verification"][key]["readback"], ["15", "23%"])
            for bad in ([], [15], [15, 15, 15]):
                result = self.configure({key: bad})
                self.assertFalse(result["requested_effects_verified"])
                self.assertNotIn("process_copy", result)
            self.ignored.add(key)
            self.assertFalse(self.configure({key: [15, 23]})["requested_effects_verified"])
        self.assertFalse(self.configure({key: [15]})["requested_effects_verified"])
        self.assertEqual(json.loads(self.process.read_text())[key], "17")

    def test_typed_speed_scalar_keeps_existing_native_vector_length(self):
        self.process_data["outer_wall_speed"] = ["100"] * 4
        self.process.write_text(json.dumps(self.process_data))
        result = self.configure({"outer_wall_speed": 80})
        self.assertEqual(result["status"], "verified")
        process = json.loads(Path(result["process_copy"]["path"]).read_text())
        self.assertEqual(process["outer_wall_speed"], ["80"] * 4)
        self.assertEqual(result["value_verification"]["outer_wall_speed"]["native_value"], ["80"] * 4)

    def test_metadata_unknown_and_machine_context_are_rejected_before_native_execution(self):
        for change in ({"name": "New"}, {"nonexistent": 1}, {"nozzle_diameter": ["0.6"]}):
            with self.assertRaisesRegex(ValueError, "protected metadata"):
                self.configure(change)
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / "native-profile-edits").exists())

    def test_unrequested_changes_outside_process_are_not_verified(self):
        key = "filament_retract_when_changing_layer"
        for old, new in [({key: ["nil"]}, {key: ["0"]}), ({}, {key: None}),
                         ({key: None}, {}), ({key: ["0", "0"]}, {key: ["0"]})]:
            with self.subTest(old=old, new=new), patch.object(module, "_native_values", side_effect=[
                    ({"status": "verified"}, {"layer_height": "0.2", **old}),
                    ({"status": "verified"}, {"layer_height": "0.16", **new})]):
                result = self.configure({"layer_height": 0.16})
                self.assertEqual(result["status"], "failed")
                self.assertTrue(result["value_verification"]["layer_height"]["verified"])
                self.assertEqual(result["unrequested_export_changes"], [key])
                self.assertFalse(result["requested_effects_verified"])
                self.assertTrue(result["source_profiles_unchanged"])

    def test_snapmaker_scalar_preset_with_one_exported_flow_variant(self):
        key = "accel_to_decel_factor"
        self.process_data[key] = "50%"
        self.process.write_text(json.dumps(self.process_data))
        self.target.update(name="Snapmaker Orca", version="2.4.3")
        with patch.object(module, "_native_values", side_effect=[
                ({"status": "verified"}, {key: ["50%"]}),
                ({"status": "verified"}, {key: ["30%"]})]):
            result = self.configure({key: 30})
        self.assertEqual(result["status"], "verified", result.get("error"))
        self.assertEqual(result["requested_changes"], {key: 30})
        self.assertEqual(result["value_verification"][key]["native_value"], ["30%"])
        self.assertEqual(json.loads(Path(result["process_copy"]["path"]).read_text())[key], ["30%"])
        self.assertEqual(json.loads(self.process.read_text())[key], "50%")

    def test_snapmaker_keeps_exact_vector_and_unit_checks(self):
        key = "accel_to_decel_factor"
        self.process_data[key] = "50%"
        self.process.write_text(json.dumps(self.process_data))
        for name, version, before, after in [
                ("Snapmaker Orca", "2.4.3", ["50%"], ["50%"]),
                ("Snapmaker Orca", "2.4.3", ["50%"], ["30"]),
                ("Snapmaker Orca", "2.4.3", ["50%"], ["30%", "30%"]),
                ("Snapmaker Orca", "2.4.3", ["50%", "55%"], ["30%", "30%"]),
                ("Snapmaker Orca", "2.4.2", ["50%"], ["30%"]),
                ("OrcaSlicer", "2.4.3", ["50%"], ["30%"])]:
            self.target.update(name=name, version=version)
            with self.subTest(target=name, version=version, before=before, after=after), patch.object(
                    module, "_native_values", side_effect=[
                        ({"status": "verified"}, {key: before}), ({"status": "verified"}, {key: after})]):
                result = self.configure({key: "30%"})
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["value_verification"][key]["verified"])

    def test_native_ignored_value_retains_failed_readback_and_original_files(self):
        self.ignored.add("enable_support")
        result = self.configure()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["value_verification"]["enable_support"]["verified"])
        self.assertEqual(result["execution"]["exit_code"], 0)
        self.assertTrue(result["source_profiles_unchanged"])

    def test_native_parser_rejection_is_preserved_without_activating_the_copy(self):
        result = self.configure({"fixture_additional_native_field": "native-reject"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["execution"]["exit_code"], 1)
        self.assertFalse(result["requested_effects_verified"])
        self.assertTrue(Path(result["profile_path"]).is_file())

    def test_unrequested_effective_change_is_not_hidden_by_requested_success(self):
        self.unexpected = True
        result = self.configure()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["unrequested_effective_changes"], {"layer_height": {"before": "0.2", "after": "0.3"}})

    def test_source_mutation_is_detected_after_successful_readback(self):
        self.mutate_source = True
        result = self.configure()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["source_profiles_unchanged"])
        self.assertEqual(json.loads(Path(result["receipt_path"]).read_text())["status"], "failed")

    def test_unresolved_inheritance_never_gets_resolved_by_this_adapter(self):
        self.process_data["inherits"] = "Base process"
        self.process.write_text(json.dumps(self.process_data))
        with self.assertRaisesRegex(ValueError, "existing provider"):
            self.configure()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
