"""OEM selection contracts with an explicit fake SliceCraft provider.

These tests exercise selection/provenance and failure behavior. They neither
implement inheritance nor count as native profile or slicer execution proof.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import profiles


class FakeSliceCraft:
    def __init__(self, resolutions, defaults):
        self.resolutions = resolutions
        self.defaults = defaults
        self.calls = []

    def call(self, name, arguments):
        self.calls.append((name, copy.deepcopy(arguments)))
        if name == "profiles_defaults":
            return copy.deepcopy(self.defaults)
        if name == "profiles_resolve":
            identity = (arguments["category"], arguments["name"])
            if identity not in self.resolutions:
                raise RuntimeError("unknown_profile: " + arguments["name"])
            return copy.deepcopy(self.resolutions[identity])
        raise AssertionError("Unexpected provider method: " + name)

    def provenance(self):
        return {"available": True, "implementation_reuse": "test_fake_provider"}


class OEMProfileSelection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="oem-profile-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "work"
        self.machine = "Fixture machine 0.4 nozzle"
        self.process = "Fixture OEM process"
        self.filament_names = ["Fixture OEM PLA", "Fixture OEM PETG"]
        self.manifest = self.root / "Fixture.json"
        self.manifest.write_text(json.dumps({"machine_model_list": [], "machine_list": [{"name": self.machine}],
                                            "process_list": [{"name": self.process}],
                                            "filament_list": [{"name": name} for name in self.filament_names]}), encoding="utf-8")
        resolutions = {}
        selections = [("machine", self.machine, {"printable_height": "250"}),
                      ("process", self.process, {"layer_height": "0.2"}),
                      ("filament", self.filament_names[0], {"filament_type": ["PLA"], "nozzle_temperature": ["220"], "hot_plate_temp": ["60"]}),
                      ("filament", self.filament_names[1], {"filament_type": ["PETG"], "nozzle_temperature": ["250"], "hot_plate_temp": ["80"]})]
        for index, (category, name, values) in enumerate(selections):
            data = {"name": name, **values}
            source = self.root / f"native-source-{index}.json"
            source.write_text(json.dumps(data), encoding="utf-8")
            resolutions[(category, name)] = {"name": name, "profile": data,
                                             "chain": [{"name": name, "path": str(source)}]}
        self.defaults = {"machine": self.machine,
                         "process": {"name": "Missing declared process", "status": "unresolved", "error": {"code": "unknown_profile"}},
                         "filaments": {"status": "declared", "slots": [
                             {"index": 0, "name": self.filament_names[0], "status": "resolved",
                              "resolution": resolutions[("filament", self.filament_names[0])]}]}}
        self.provider = FakeSliceCraft(resolutions, self.defaults)
        self.helper_source = self.root / "synthetic-helper.py"
        self.helper_source.write_text("# fixture only\n", encoding="utf-8")
        helper = SimpleNamespace(load_profile=lambda path: json.loads(path.read_text(encoding="utf-8")))

        def scalar(value, fallback=None):
            if isinstance(value, list):
                value = value[0] if value else fallback
            return fallback if value in (None, "") else value

        cad = SimpleNamespace(scalar=scalar, bed_size=lambda machine: (350, 320))
        for name, value in (("_gcode_tool", (helper, self.helper_source)), ("_cad_helpers", (cad, self.helper_source))):
            patcher = patch.object(profiles, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def create(self, **selections):
        return profiles.create_oem_profile(self.provider, self.manifest, self.machine, self.workspace, **selections)

    def test_omitted_selection_keeps_unresolved_default_a_failure(self):
        with self.assertRaisesRegex(ValueError, "process default"):
            self.create()
        self.assertFalse((self.workspace / "profiles").exists())
        self.assertFalse(any(arguments.get("name") == self.process for _, arguments in self.provider.calls))

    def test_explicit_process_uses_exact_resolution_and_retains_broken_default(self):
        source_bytes = {path: path.read_bytes() for path in self.root.glob("*.json")}
        result = self.create(process=self.process)
        wrapper = json.loads(Path(result["profile_path"]).read_text(encoding="utf-8"))
        resolved_process = json.loads(Path(wrapper["native_settings"][1]).read_text(encoding="utf-8"))
        self.assertEqual(resolved_process["name"], self.process)
        self.assertEqual(result["process"], self.process)
        self.assertEqual(result["filaments"], [self.filament_names[0]])
        provenance = wrapper["velvetos"]
        self.assertEqual(provenance["declared_defaults"]["process"]["error"], {"code": "unknown_profile"})
        self.assertEqual(provenance["explicit_overrides"], {"process": self.process, "filaments": None})
        self.assertEqual(provenance["effective_selection"], {"process": self.process, "filaments": [self.filament_names[0]]})
        receipt = json.loads(Path(provenance["resolution_receipt"]["path"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["defaults"], self.defaults)
        self.assertEqual(receipt["selected"]["process"]["name"], self.process)
        self.assertEqual(provenance["native_execution"], "not_tested")
        for path, original in source_bytes.items():
            self.assertEqual(path.read_bytes(), original)

    def test_explicit_filaments_preserve_complete_order_and_repeated_slots(self):
        self.defaults["filaments"] = {"status": "undeclared", "slots": []}
        requested = [self.filament_names[1], self.filament_names[0], self.filament_names[1]]
        result = self.create(process=self.process, filaments=requested)
        wrapper = json.loads(Path(result["profile_path"]).read_text(encoding="utf-8"))
        actual_names = [json.loads(Path(path).read_text(encoding="utf-8"))["name"] for path in wrapper["native_filaments"]]
        self.assertEqual(actual_names, requested)
        self.assertEqual(result["filaments"], requested)
        self.assertEqual(wrapper["velvetos"]["explicit_overrides"]["filaments"], requested)
        self.assertEqual(wrapper["velvetos"]["declared_defaults"]["filaments"]["status"], "undeclared")
        self.assertEqual([row["index"] for row in wrapper["velvetos"]["filament_slots"]], [0, 1, 2])
        calls = [args for name, args in self.provider.calls if name == "profiles_resolve" and args["category"] == "filament"]
        self.assertEqual([args["name"] for args in calls], self.filament_names[::-1])

    def test_unknown_explicit_process_never_falls_back(self):
        with self.assertRaisesRegex(RuntimeError, "unknown_profile"):
            self.create(process="Nonexistent requested process")
        self.assertFalse((self.workspace / "profiles").exists())
        self.assertEqual(self.provider.calls[-1][1]["name"], "Nonexistent requested process")

    def test_provider_cannot_substitute_a_different_explicit_profile(self):
        self.provider.resolutions[("process", self.process)]["profile"]["name"] = "Different profile"
        with self.assertRaisesRegex(ValueError, "explicit OEM selection"):
            self.create(process=self.process)
        self.assertFalse((self.workspace / "profiles").exists())


if __name__ == "__main__":
    unittest.main()
