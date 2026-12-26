from universal_slicer import cad_profile_helpers as module
import contextlib
import hashlib
import json
import tempfile
import textwrap
import unittest
from pathlib import Path


ERROR = "Line 2: Y=-0.5 is outside Y motion range 0.0..320.0 mm."
START_CODE = "G28\nG1 X270 Y-0.5 F60000\n"
GCODE = textwrap.dedent("""\
    G28
    G1 X270 Y-0.5 F60000
    G1 Z0.2
    ; layer num/total_layer_count: 1/10
    G1 X10 Y10
    """)


def validation(errors=None):
    return {"ok": False, "errors": [ERROR] if errors is None else errors, "warnings": ["existing warning"]}


class RelativeNativeConfigContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cad-profile-helpers-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profile_dir = self.root / "profile"
        self.profile_dir.mkdir()
        self.elsewhere = self.root / "elsewhere"
        self.elsewhere.mkdir()
        self.native = self.profile_dir / "native.json"
        self.native.write_text(json.dumps({"machine_start_gcode": START_CODE}), encoding="utf-8")
        self.profile = self.profile_dir / "profile.json"
        self.gcode = self.root / "job.gcode"
        self.gcode.write_text(GCODE, encoding="utf-8")

    def write_profile(self, native_config):
        self.profile.write_text(json.dumps({
            "backend": "orcaslicer",
            "native_config": native_config,
            "machine": {"name": "Bambu Lab H2D", "bed_size_mm": [350, 320]},
        }), encoding="utf-8")

    def recognize(self, errors=None):
        return module.recognize_h2d_native_startup_clearance(
            validation(errors), printer="h2d", profile_path=self.profile, gcode_path=self.gcode)

    def test_relative_native_config_resolves_beside_profile_when_cwd_is_elsewhere(self):
        self.write_profile("native.json")
        with contextlib.chdir(self.elsewhere):
            self.assertEqual(Path.cwd().resolve(), self.elsewhere.resolve())
            result = self.recognize()
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"])
        self.assertFalse(result["raw_validator_ok"])
        self.assertEqual(result["raw_validator_errors"], [ERROR])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["warnings"][0], "existing warning")
        self.assertEqual(len(result["warnings"]), 2)
        exception = result["manufacturer_startup_exception"]
        self.assertEqual(exception["command"], "G1 X270 Y-0.5 F60000")
        self.assertEqual(exception["line"], 2)
        self.assertEqual(exception["first_layer_line"], 4)
        self.assertEqual(exception["native_machine_profile_sha256"],
                         hashlib.sha256(self.native.read_bytes()).hexdigest())

    def test_absolute_native_config_is_unchanged_when_cwd_is_elsewhere(self):
        self.write_profile(str(self.native.resolve()))
        with contextlib.chdir(self.elsewhere):
            result = self.recognize()
        self.assertIsNotNone(result)
        self.assertTrue(result["ok"])
        self.assertEqual(result["manufacturer_startup_exception"]["line"], 2)

    def test_relative_native_config_is_not_read_from_the_working_directory(self):
        (self.elsewhere / "cwd-only.json").write_text(json.dumps({"machine_start_gcode": START_CODE}), encoding="utf-8")
        self.write_profile("cwd-only.json")
        with contextlib.chdir(self.elsewhere):
            self.assertIsNone(self.recognize())

    def test_missing_relative_native_config_beside_profile_returns_none(self):
        self.write_profile("absent.json")
        with contextlib.chdir(self.elsewhere):
            self.assertIsNone(self.recognize())

    def test_second_bounds_error_still_returns_none_with_relative_native_config(self):
        self.write_profile("native.json")
        with contextlib.chdir(self.elsewhere):
            self.assertIsNone(self.recognize([ERROR, "Line 3: X=400 is outside X motion range 0.0..350.0 mm."]))
            self.assertIsNone(self.recognize([]))


if __name__ == "__main__":
    unittest.main()
