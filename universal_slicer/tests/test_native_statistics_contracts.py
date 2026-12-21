"""Durable synthetic regression for Orca native statistics and Snapmaker preflight."""
import copy
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as m


def fixture():
    feature = {"time": 3.0, "volume": 10.0, "weight": .0124}
    slot = {"id": 3, "length": 5., "volume": 20., "weight": .0248, "cost": .01}
    for name in ("model", "support", "prime_tower", "flush"):
        slot[name] = {"volume": 0., "weight": 0.}
    slot["model"] = {"volume": 10., "weight": .0124}
    slot["flush"] = {"volume": 10., "weight": .0124}
    return {"version": 1, "generator": "synthetic", "units": {
        "time": "s", "length": "mm", "volume": "mm3", "weight": "g"},
        "summary": {"time": 5., "prepare_time": 1., "travel_time": 1.,
            "travel_distance": 2., "volume": 20., "weight": .0248,
            "filament_cost": .01, "layer_count": 1, "filament_changes": 1,
            "filaments": [slot], "features": {"Wall": copy.deepcopy(feature)}},
        "layers": [{"z": .2, "time": 4., "travel_time": 1., "volume": 10.,
            "weight": .0124, "features": {"Wall": copy.deepcopy(feature)}}],
        "objects": []}


class OrcaStatisticsContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "plate.statistics.json"
        self.data = fixture()

    def read(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return m._read_native_statistics(self.path)

    def test_sparse_slot_and_distinct_flush_inclusive_total(self):
        self.assertEqual(self.read(), self.data)

    def test_independent_rounding(self):
        self.data["summary"]["volume"] += .0004
        self.assertEqual(self.read(), self.data)

    def test_corrupt_aggregates(self):
        for field in ("volume", "weight", "filament_cost"):
            with self.subTest(field=field):
                self.data = fixture()
                self.data["summary"][field] += 1
                with self.assertRaisesRegex(m.native.NativeCliError, "disagrees"):
                    self.read()

    def test_duplicate_slot(self):
        self.data["summary"]["filaments"] *= 2
        with self.assertRaisesRegex(m.native.NativeCliError, "Duplicate"):
            self.read()

    def test_duplicate_json_key(self):
        self.path.write_text('{"version":1,"version":1}', encoding="utf-8")
        with self.assertRaisesRegex(m.native.NativeCliError, "Duplicate"):
            m._read_native_statistics(self.path)

    def test_layer_feature_totals(self):
        for field in ("volume", "weight"):
            with self.subTest(field=field):
                self.data = fixture()
                self.data["layers"][0][field] += 1
                with self.assertRaisesRegex(m.native.NativeCliError, "disagrees"):
                    self.read()

    def test_summary_feature_totals(self):
        for field in ("time", "volume", "weight"):
            with self.subTest(field=field):
                self.data = fixture()
                self.data["summary"]["features"]["Wall"][field] += 1
                with self.assertRaisesRegex(m.native.NativeCliError, "disagrees"):
                    self.read()

    def test_feature_inventory(self):
        self.data["summary"]["features"]["Other"] = {"time": 0, "volume": 0, "weight": 0}
        with self.assertRaisesRegex(m.native.NativeCliError, "inventory"):
            self.read()

    def test_travel(self):
        for field in ("layer", "summary"):
            with self.subTest(field=field):
                self.data = fixture()
                if field == "layer":
                    self.data["layers"][0]["travel_time"] = 6
                else:
                    self.data["summary"]["travel_time"] = 6
                with self.assertRaises(m.native.NativeCliError):
                    self.read()

    def test_layer_count(self):
        self.data["summary"]["layer_count"] = 2
        with self.assertRaisesRegex(m.native.NativeCliError, "counts"):
            self.read()


class SnapPreflightContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.exe = self.root / "fixture.exe"
        self.exe.write_bytes(b"not executable")
        self.profile = self.root / "profile.json"
        self.profile.write_text("{}")
        self.helper = self.root / "helper.py"
        self.helper.write_text("# mock")
        self.target = {"name": "Snapmaker Orca", "version": "2.4.2",
                       "family": "orca", "path": str(self.exe)}

    def run_plan(self, densities, explicit, include=True, version="2.4.2"):
        source = self.root / "saved.3mf"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("Metadata/project_settings.config", json.dumps({
                "filament_colour": ["#FFFFFF"] * len(densities),
                "filament_density": densities}))
        original = source.read_bytes()
        out = self.root / "out.gcode"
        run = self.root / "run"
        run.mkdir()
        datadir = run / "data"
        datadir.mkdir()
        profile = SimpleNamespace(backend="orcaslicer", machine_name="U1",
            native_config=str(self.profile), native_settings=[],
            native_filaments=[str(self.profile)] * explicit)
        helper = Mock()
        helper.load_profile.return_value = profile
        helper.inspect_input.return_value = SimpleNamespace(
            already_sliced_bambu=False, needs_stl_conversion=False)
        helper.build_backend_command.return_value = [str(self.exe), "--slice", "0"]
        result = {"status": "failed", "input": {"sha256": m.native._sha256(source)}}
        with patch.object(m, "_prepare", return_value=(source, out, run, datadir, result)), \
                patch.object(m, "_load_gcode_tool", return_value=helper), \
                patch.object(m, "_finish"), patch.object(m.native, "_execute") as engine:
            target = dict(self.target, version=version)
            result = m.slice_local(target, source, out, self.root,
                profile_path=self.profile, gcode_tool_path=self.helper,
                plan_only=True, include_statistics=include)
            engine.assert_not_called()
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(out.exists())
        return result, helper

    def test_missing_slot_rejected(self):
        result, helper = self.run_plan([1.24, 0], 1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["material_profile_preflight"]["uncovered_unresolved_density_slots"], [2])
        helper.build_backend_command.assert_not_called()

    def test_sparse_slot_rejected(self):
        result, _ = self.run_plan([1.24, 1.5, 0], 2)
        self.assertEqual(result["material_profile_preflight"]["uncovered_unresolved_density_slots"], [3])
        self.assertEqual(result["status"], "failed")

    def test_explicit_slots_planned(self):
        result, _ = self.run_plan([0, 0], 2)
        self.assertEqual(result["status"], "planned")
        self.assertFalse(result["material_profile_preflight"]["effective_density_verified"])

    def test_saved_positive_not_claimed_effective(self):
        result, _ = self.run_plan([1.24, 1.5], 1)
        self.assertEqual(result["status"], "planned")
        self.assertFalse(result["material_profile_preflight"]["effective_density_verified"])

    def test_nonstatistics_unchanged(self):
        result, _ = self.run_plan([1.24, 0], 1, include=False)
        self.assertEqual(result["status"], "planned")
        self.assertNotIn("material_profile_preflight", result)


if __name__ == "__main__":
    unittest.main()
