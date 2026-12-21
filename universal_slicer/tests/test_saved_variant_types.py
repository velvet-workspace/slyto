"""Source-reference coverage, not native execution proof."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer.saved_variants import CATALOG, inspect_saved_variants

class GeneratedVariantTypes(unittest.TestCase):
    def test_complete_distinct_reference_coverage(self):
        rows = inspect_saved_variants({})["settings"]
        self.assertEqual(len(rows), 132)
        direct = [v for v in rows.values() if v["reference_declarations"]]
        generated = [v["reference_generated_definition"] for v in rows.values() if v["reference_generated_definition"]]
        self.assertEqual(len(direct), 98)
        self.assertEqual(len(generated), 34)
        self.assertEqual(sum(v["kind"] == "generated_override" for v in generated), 22)
        self.assertEqual(sum(v["kind"] == "generated_axis" for v in generated), 12)
        self.assertTrue(all(bool(v["reference_declarations"]) != bool(v["reference_generated_definition"]) for v in rows.values()))

    def test_nil_and_axis_defaults_are_not_effective_values(self):
        rows = inspect_saved_variants({"filament_retract_length_toolchange": ["nil"], "machine_max_acceleration_z": ["42"]})["settings"]
        r = rows["filament_retract_length_toolchange"]
        self.assertEqual(r["reference_generated_definition"]["default_policy"], "explicit_nil")
        self.assertEqual(r["reference_generated_definition"]["base_key"], "retract_length_toolchange")
        self.assertEqual(r["value"], ["nil"])
        z = rows["machine_max_acceleration_z"]
        self.assertEqual(z["reference_generated_definition"]["source_default"], [500., 200.])
        self.assertEqual(z["value"], ["42"])
        self.assertFalse(rows["machine_max_speed_x"]["present"])
        self.assertIsNone(rows["machine_max_speed_x"]["value"])
        self.assertTrue(all(v["effective_value_status"] == "not_resolved" and v["write_status"] == "not_established_by_this_read" for v in rows.values()))


    def test_overhang_gate_saved_states_and_reference_paths(self):
        gate = "override_process_overhang_speed"
        cases = [({}, "absent"), ({gate: None}, "unknown_representation"),
                 ({gate: []}, "unknown_representation"),
                 ({gate: "0"}, "unknown_representation"),
                 ({gate: ["nil"]}, "unknown_representation"),
                 ({gate: [0.0]}, "unknown_representation"),
                 ({gate: [False, "0", 0]}, "all_saved_disabled"),
                 ({gate: [True, "1", 1]}, "all_saved_enabled"),
                 ({gate: ["1", "0"]}, "mixed_saved_values")]
        for cfg, expected in cases:
            with self.subTest(cfg=cfg):
                dep = inspect_saved_variants(cfg)["reference_overhang_dependencies"]
                self.assertEqual(dep["saved_gate_state"], expected)
                self.assertEqual(dep["gate_present"], gate in cfg)
                self.assertEqual(dep["saved_gate_value"], cfg.get(gate))
                self.assertEqual(len(dep["pairs"]), 7)
                self.assertTrue(all(row["effective_value_status"] ==
                    "requires_native_runtime_mapping" for row in dep["pairs"].values()))
        dep = inspect_saved_variants({gate: ["0"], "bridge_speed": ["50"] * 4,
            "filament_bridge_speed": ["25"]})["reference_overhang_dependencies"]
        bridge = dep["pairs"]["bridge_speed"]
        self.assertEqual(bridge["saved_process_value"], ["50"] * 4)
        self.assertEqual(bridge["saved_filament_value"], ["25"])
        self.assertEqual(bridge["reference_gate_index"], "filament_config_index")
        self.assertEqual(dep["pairs"]["enable_overhang_speed"]["reference_gate_index"], "filament_id")
        self.assertEqual(dep["pairs"]["overhang_1_4_speed"]["reference_disabled_index"], "nozzle_config_index")
        self.assertNotIn("effective_value", bridge)
