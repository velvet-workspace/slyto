"""Mesh adapter contracts; fake native runs are not capability evidence."""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_mesh as module


def info(dimensions=(20, 30, 10), volume=6000, facets=12):
    rows = ["[fixture.stl]"]
    for prefix, values in (("size", dimensions), ("min", [-v / 2 for v in dimensions]),
                            ("max", [v / 2 for v in dimensions])):
        rows += [f"{prefix}_{axis} = {value:.6f}" for axis, value in zip("xyz", values)]
    rows += [f"number_of_facets = {facets}", "manifold = yes", "number_of_parts = 1", f"volume = {volume:.6f}"]
    return "\n".join(rows) + "\n"


class NativeMeshContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-mesh-contract-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root / "fake-native.exe"
        self.exe.write_bytes(b"not executed")
        self.source = self.root / "source.stl"
        self.source.write_bytes(b"test mesh fixture; parsed only by fake native")
        self.profile = self.root / "machine.json"
        self.profile.write_text("{}")
        self.target = {"family": "orca", "name": "test", "path": str(self.exe), "native_settings": [str(self.profile)]}
        self.output = self.root / "result.stl"
        self.before, self.exported, self.after = info(), info((45, 30, 15), 20250), info((45, 30, 15), 20250)
        self.mutate_profile = self.multiple = False
        self.emit_log_prefix = True
        self.calls = []

    def execute(self, argv, run, label, timeout):
        self.calls.append(list(argv))
        stdout = run / (label + ".stdout.txt")
        text = self.before if label in {"mesh-info", "mesh-before"} else self.exported if label == "mesh-export" else self.after
        stdout.write_text(("[2026-12-07] [error] harmless native log\n" if self.emit_log_prefix else "") + text, encoding="utf-8")
        if "--export-stls" in argv:
            folder = Path(argv[argv.index("--export-stls") + 1])
            (folder / "native.stl").write_bytes(b"native generated fixture")
            if self.multiple:
                (folder / "second.stl").write_bytes(b"second")
        if self.mutate_profile:
            self.profile.write_text('{"changed":true}')
        return {"status": "completed", "exit_code": 0, "argv": list(argv), "stdout_path": str(stdout)}

    def transform(self, operations=None):
        with patch.object(module.native, "_execute", side_effect=self.execute):
            return module.transform_mesh_copy(self.target, self.source, self.output,
                operations if operations is not None else {"scale": 1.5, "rotate_deg": [0, 0, 90]}, self.root)

    def test_native_roundtrip_and_requested_quarter_turn_dimensions(self):
        result = self.transform()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertEqual(result["readback"]["info"]["objects"][0]["dimensions_mm"], [45, 30, 15])
        self.assertTrue(result["input_unchanged"])
        self.assertTrue(result["profile_files_unchanged"])
        self.assertEqual(len(self.calls), 3)
        self.assertFalse(any("--export-3mf" in argv for argv in self.calls))

    def test_native_roundtrip_mismatch_is_not_published_as_success(self):
        self.after = info((44, 30, 15), 20250)
        result = self.transform()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(self.output.exists())
        self.assertEqual(result["readback"]["execution"]["exit_code"], 0)

    def test_native_ignored_transform_fails_even_when_export_and_reopen_match(self):
        self.exported = self.after = info()
        result = self.transform()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["requested_effects_verified"])
        self.assertFalse(self.output.exists())

    def test_arbitrary_angle_keeps_independent_rotation_check_explicitly_unverified(self):
        self.exported = self.after = info((40, 35, 10), 6000)
        result = self.transform({"rotate_deg": [0, 0, 45]})
        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["requested_effects_verified"])
        self.assertIn("arbitrary_rotation", result["effect_verification"]["method"])

    def test_multiple_native_files_are_retained_without_choosing_one(self):
        self.multiple = True
        result = self.transform()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["native_artifacts"]), 2)
        self.assertFalse(self.output.exists())

    def test_no_overwrite_or_unbounded_operation_starts_a_process(self):
        self.output.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.transform()
        self.output.unlink()
        with self.assertRaises(ValueError):
            self.transform({"arrange": True})
        self.assertEqual(self.calls, [])

    def test_profile_mutation_cannot_be_a_verified_receipt(self):
        self.mutate_profile = True
        result = self.transform()
        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["profile_files_unchanged"])
        self.assertEqual(json.loads(Path(result["receipt_path"]).read_text())["status"], "failed")

    def test_empty_native_info_keeps_executed_failure_evidence(self):
        self.before = ""
        with patch.object(module.native, "_execute", side_effect=self.execute):
            result = module.inspect_mesh_info(self.target, self.source, self.root)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["execution"]["exit_code"], 0)

    def test_info_parser_accepts_multiple_records_but_not_invalid_geometry(self):
        self.assertEqual(module.parse_mesh_info(info() + info()) ["object_count"], 2)
        for malformed in (info().replace("size_x = 20.000000", "size_x = nan"),
                          info().replace("size_x = 20.000000", "size_x = 25.000000"),
                          info().replace("number_of_facets = 12", "number_of_facets = 12.5"),
                          info() + "volume = 6000\n"):
            with self.assertRaises(ValueError):
                module.parse_mesh_info(malformed)

    def test_bambu_empty_stdout_fallback_reuses_native_project_and_stl_readback(self):
        self.target["name"] = "Bambu Studio"
        self.before = ""
        self.emit_log_prefix = False
        calls = []

        def project(target, source, output, operations, workspace, **kwargs):
            calls.append((target["path"], dict(operations)))
            dimensions = [45, 30, 15] if operations else [20, 30, 10]
            geometry = {"object_count": 1, "instance_count": 1, "triangles": 12, "dimensions_mm": dimensions}
            Path(output).write_bytes(b"fake native project, no parser used in this contract test")
            return {"status": "verified", "execution": {"exit_code": 0},
                    "artifact": {"path": str(output), "geometry": geometry},
                    "readback": {"artifact": {"geometry": geometry}}}

        def stl(target, source, output, workspace, **kwargs):
            self.assertEqual(target["path"], str(self.exe))
            self.assertEqual(Path(source).name, "transformed.3mf")
            Path(output).write_bytes(b"fake native STL")
            return {"status": "verified", "execution": {"exit_code": 0}, "artifact": {"path": str(output)},
                    "readback": {"execution": {"exit_code": 0}, "artifact": {"geometry": {
                        "object_count": 1, "instance_count": 1, "triangles": 12, "dimensions_mm": [45, 30, 15]}}}}

        with patch.object(module.native, "run_native", side_effect=project), patch.object(module, "export_stl", side_effect=stl):
            result = self.transform()
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["requested_effects_verified"])
        self.assertTrue(result["input_inspection"]["stdout_empty"])
        self.assertEqual(result["readback"]["info"]["scope"], "native_converted_project_world_geometry")
        self.assertNotIn("volume_mm3", result["readback"]["info"])
        self.assertEqual(len(calls), 2)
        self.assertIn("may recenter", result["limitations"][0])

    def test_bambu_nonempty_malformed_info_does_not_silently_switch_methods(self):
        self.target["name"] = "Bambu Studio"
        self.before = "size_x = invalid\n"
        with patch.object(module.native, "run_native") as project:
            result = self.transform()
        self.assertEqual(result["status"], "failed")
        project.assert_not_called()


if __name__ == "__main__":
    unittest.main()
