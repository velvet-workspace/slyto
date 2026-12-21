"""Regression for stock Bambu 02.09.02.65 H2D empty nozzle metadata."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as module

KEY = "Metadata/project_settings.config"
NOZZLE = "extruder_nozzle_stats"

class BambuNozzleCompatibilityContracts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "model.3mf"
        self.machine = self.root / "machine.json"
        self.machine.write_text(json.dumps({"type": "machine", "printer_model": "Bambu Lab H2D",
            "name": "Bambu Lab H2D 0.4 nozzle", "nozzle_diameter": ["0.4", "0.4"]}))
        self.process = self.root / "process.json"
        self.process.write_text(json.dumps({"type": "process"}))
        self.profile = SimpleNamespace(machine_name="Bambu Lab H2D", backend="orcaslicer",
            native_config=str(self.machine), native_settings=[str(self.machine), str(self.process)], native_filaments=[])
        self.exe = self.root / "native.exe"
        self.exe.write_bytes(b"mock executable")
        self.target = {"name": "Bambu Studio", "version": "02.09.02.65",
                       "path": str(self.exe), "family": "orca"}
        self.cfg = {"printer_model": "Bambu Lab H2D",
                    "printer_settings_id": "Bambu Lab H2D 0.4 nozzle",
                    "nozzle_diameter": ["0.4", "0.4"], NOZZLE: [],
                    "extruder_ams_count": [], "post_process": [], "other": {"values": [1, 2]}}
        self.profile_file = self.root / "profile.json"
        self.profile_file.write_text("{}")
        self.helper_file = self.root / "helper.py"
        self.helper_file.write_text("# fixture")
        self.write_source()

    def write_source(self):
        with zipfile.ZipFile(self.source, "w", zipfile.ZIP_DEFLATED) as a:
            a.comment = b"test archive"
            a.writestr("3D/3dmodel.model", b"<model/>")
            a.writestr("Metadata/model_settings.config", b"<config><modifier/></config>")
            a.writestr(KEY, json.dumps(self.cfg))
        self.original = self.source.read_bytes()

    def stage(self):
        return module._bambu_empty_nozzle_copy(self.target, self.source, self.root, self.profile)

    def test_only_empty_key_removed_and_original_hashed(self):
        new, evidence = self.stage()
        self.assertNotEqual(new, self.source)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(evidence["removed_empty_key"], NOZZLE)
        self.assertTrue(evidence["all_other_members_byte_identical"])
        with zipfile.ZipFile(new) as b, zipfile.ZipFile(self.source) as a:
            self.assertEqual(a.namelist(), b.namelist())
            self.assertEqual(a.comment, b.comment)
            expected = self.cfg.copy()
            del expected[NOZZLE]
            self.assertEqual(json.loads(b.read(KEY)), expected)
            for name in a.namelist():
                if name != KEY:
                    self.assertEqual(a.read(name), b.read(name))

    def test_no_rewrite_populated_missing_or_newer_nozzle_key(self):
        for value in (["Standard#1"], None, " ", 0):
            self.cfg[NOZZLE] = value
            self.write_source()
            self.assertEqual(self.stage(), (self.source, None))
        del self.cfg[NOZZLE]
        self.write_source()
        self.assertEqual(self.stage(), (self.source, None))
        self.cfg.update({NOZZLE: [], "extruder_nozzle_stats_new": []})
        self.write_source()
        self.assertEqual(self.stage(), (self.source, None))

    def test_other_versions_and_targets_untouched(self):
        for name, version in (("Bambu Studio", "02.09.02.62"), ("OrcaSlicer", "2.5.2"),
                              ("Snapmaker Orca", "2.4.2")):
            self.target.update(name=name, version=version)
            self.assertEqual(self.stage(), (self.source, None))

    def test_different_source_or_machine_profile_untouched(self):
        for key,value in (("printer_model", "Bambu Lab H2C"),
                          ("printer_settings_id", "Bambu Lab H2D 0.6 nozzle"),
                          ("nozzle_diameter", ["0.6", "0.6"])):
            previous = self.cfg[key]
            self.cfg[key] = value
            self.write_source()
            self.assertEqual(self.stage(), (self.source, None))
            self.cfg[key] = previous
        self.write_source()
        self.machine.write_text(json.dumps({"printer_model": "Bambu Lab H2C",
            "name": "Bambu Lab H2C 0.4 nozzle", "nozzle_diameter": ["0.4"]}))
        self.assertEqual(self.stage(), (self.source, None))

    def test_actual_cli_machine_settings_must_match_profile(self):
        self.profile.native_settings = [str(self.process), str(self.machine)]
        self.assertEqual(self.stage(), (self.source, None))
        self.profile.native_settings = [str(self.machine), str(self.machine)]
        self.assertEqual(self.stage(), (self.source, None))

    def test_slice_routes_only_staged_copy_and_retains_native_failure(self):
        helper = SimpleNamespace(load_profile=Mock(return_value=self.profile),
            inspect_input=Mock(return_value=SimpleNamespace(already_sliced_bambu=False, needs_stl_conversion=False)),
            build_backend_command=Mock(side_effect=lambda **kw: [kw["executable"], str(kw["slicer_input"])]))
        with patch.object(module, "_load_gcode_tool", return_value=helper),              patch.object(module.native, "_execute", return_value={"status": "failed", "exit_code": -100}) as execute:
            result = module.slice_local(self.target, self.source, self.root/"out.gcode", self.root,
                profile_path=self.profile_file, gcode_tool_path=self.helper_file)
        compatibility = result["bambu_nozzle_compatibility"]
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["input_unchanged"])
        self.assertTrue(compatibility["staged_input_unchanged"])
        self.assertEqual(execute.call_args.args[0][-1], compatibility["staged_artifact"]["path"])
        # slice_local resolves input paths (including Windows 8.3 aliases).
        self.assertEqual(helper.inspect_input.call_args.args[0], self.source.resolve())
        self.assertNotIn("artifact", result)
        self.assertEqual(self.source.read_bytes(), self.original)

if __name__ == "__main__":
    unittest.main()
