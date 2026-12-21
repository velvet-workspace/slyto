"""Version-scoped compatibility copy contracts; no native execution is simulated."""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import profile_compat as module


class ProfileCompatibility(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-profile-compat-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.machine = self.root / "machine.json"
        self.process = self.root / "process.json"
        self.filament = self.root / "filament.json"
        self.wrapper = self.root / "profile.json"
        self.target = {"name": "Snapmaker Orca", "version": "2.4.1", "family": "orca", "path": "snapmaker-orca.exe"}
        self.machine_data = {"name": "Selected U1", "type": "machine", "nozzle_diameter": ["0.4"] * 4}
        self.process_data = {"name": "Selected process", "type": "process", "wipe_tower_filament": "2",
                             "layer_height": "0.17", "custom_user_setting": ["keep", 5]}
        self.wrapper_data = {"backend": "orcaslicer", "native_config": str(self.machine),
                             "native_settings": [str(self.machine), str(self.process)],
                             "native_filaments": [str(self.filament), str(self.filament)],
                             "machine": {"name": "Selected U1"}, "velvetos": {"original": "retain"}}
        self.filament.write_text('{"type":"filament"}')
        self.write_inputs()
        patcher = patch.object(module, "load_selected_profile", side_effect=self.load_profile)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_inputs(self):
        for path, data in ((self.machine, self.machine_data), (self.process, self.process_data), (self.wrapper, self.wrapper_data)):
            path.write_text(json.dumps(data), encoding="utf-8")

    def load_profile(self, path, target):
        data = json.loads(Path(path).read_text())
        return {key: data[key] for key in ("native_config", "native_settings", "native_filaments")} | {
            "selected_profile": {"machine_name": data["machine"]["name"]}}

    def prepare(self, **kwargs):
        return module.prepare_snapmaker_cli_profile(self.target, self.wrapper, self.root,
                                                     selected_machine=kwargs.get("selected_machine", "Selected U1"))

    def test_addition_preserves_all_process_values_and_explicit_filament_slots(self):
        before = {p: p.read_bytes() for p in (self.machine, self.process, self.filament, self.wrapper)}
        result = self.prepare()
        self.assertEqual(result["status"], "prepared")
        wrapper = json.loads(Path(result["profile_path"]).read_text())
        process = json.loads(Path(wrapper["native_settings"][1]).read_text())
        self.assertEqual({k: v for k, v in process.items() if k != "nozzle_diameter"}, self.process_data)
        self.assertEqual(process["nozzle_diameter"], self.machine_data["nozzle_diameter"])
        self.assertEqual(wrapper["native_filaments"], self.wrapper_data["native_filaments"])
        self.assertEqual(wrapper["velvetos"]["original"], "retain")
        self.assertEqual(result["provenance"]["native_execution"], "not_performed")
        self.assertTrue(all(p.read_bytes() == value for p, value in before.items()))

    def test_existing_context_is_not_overwritten(self):
        self.process_data["nozzle_diameter"] = ["0.6"] * 4
        self.write_inputs()
        result = self.prepare()
        self.assertEqual(result["status"], "not_required")
        self.assertEqual(Path(result["profile_path"]).resolve(), self.wrapper.resolve())
        self.assertFalse((self.root / "profile-compatibility").exists())

    def test_version_and_machine_mismatch_do_not_create_an_adapter(self):
        with self.assertRaisesRegex(ValueError, "Selected machine"):
            self.prepare(selected_machine="Different U1")
        self.target["version"] = "2.4.2"
        with self.assertRaisesRegex(ValueError, "2.4.1"):
            self.prepare()
        self.assertFalse((self.root / "profile-compatibility").exists())

    def test_unresolved_inheritance_and_invalid_nozzle_are_not_guessed(self):
        self.process_data["inherits"] = "Base process"
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, "inheritance"):
            self.prepare()
        self.process_data.pop("inherits")
        self.machine_data["nozzle_diameter"] = ["nan"]
        self.write_inputs()
        with self.assertRaisesRegex(ValueError, "positive finite"):
            self.prepare()
        self.assertFalse((self.root / "profile-compatibility").exists())


if __name__ == "__main__":
    unittest.main()
