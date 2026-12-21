"""Narrow version-flag contracts with fake native calls, not capability proof."""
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


class SnapVersionGateContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.executable = self.root / "fake-native.exe"
        self.executable.write_bytes(b"fixture: never executed")
        self.source = self.root / "source.3mf"
        with zipfile.ZipFile(self.source, "w") as archive:
            archive.writestr("3D/model.model", "<model/>")
        self.source_bytes = self.source.read_bytes()
        self.profile_file = self.root / "profile.json"
        self.profile_file.write_text("{}", encoding="utf-8")
        self.helper_file = self.root / "gcode_tool.py"
        self.helper_file.write_text("# fixture, never imported\n", encoding="utf-8")
        self.target = {"name": "Snapmaker Orca", "version": "2.4.1",
                       "family": "orca", "path": str(self.executable)}
        self.profile = SimpleNamespace(backend="orcaslicer", machine_name="fixture",
                                      native_config=str(self.profile_file), native_settings=[], native_filaments=[])
        self.helper = SimpleNamespace(
            load_profile=Mock(return_value=self.profile),
            inspect_input=Mock(return_value=SimpleNamespace(already_sliced_bambu=False, needs_stl_conversion=False)),
            build_backend_command=Mock(side_effect=lambda **kw: [kw["executable"], "--slice", "0",
                "--outputdir", str(kw["output"].parent), str(kw["slicer_input"])]),
            generated_gcode_candidate=Mock(return_value=None),
            validate_gcode_file=Mock(return_value={"ok": True}),
        )
        self.calls = []
        self.native_status = "completed"
        execute = patch.object(module.native, "_execute", side_effect=self.execute)
        loader = patch.object(module, "_load_gcode_tool", return_value=self.helper)
        self.execute_mock = execute.start()
        self.loader_mock = loader.start()
        self.addCleanup(execute.stop)
        self.addCleanup(loader.stop)

    def execute(self, argv, run, label, timeout):
        self.calls.append(list(argv))
        if self.native_status == "completed":
            if label == "settings-export":
                Path(argv[argv.index("--export-settings") + 1]).write_text('{"layer_height":"0.2"}', encoding="utf-8")
            else:
                (Path(argv[argv.index("--outputdir") + 1]) / "output.gcode").write_text("G1 X1 Y1\n", encoding="utf-8")
        return {"status": self.native_status, "exit_code": 0 if self.native_status == "completed" else 24,
                "argv": list(argv)}

    def invoke(self, operation, **options):
        output = self.root / (f"result-{len(self.calls)}.json" if operation == "settings" else f"result-{len(self.calls)}.gcode")
        if operation == "settings":
            return module.export_settings(self.target, self.source, output, self.root, **options)
        return module.slice_local(self.target, self.source, output, self.root,
            profile_path=self.profile_file, gcode_tool_path=self.helper_file, **options)

    def test_disabled_flag_does_not_leak_to_other_brands_or_default_calls(self):
        for name, version in (("Snapmaker Orca", "2.4.1"), ("OrcaSlicer", "2.5.2"), ("Bambu Studio", "02.09.02.62")):
            self.target.update(name=name, version=version)
            for operation in ("settings", "slice"):
                with self.subTest(name=name, operation=operation):
                    result = self.invoke(operation)
                    self.assertEqual(result["status"], "verified")
                    self.assertNotIn("--allow-newer-file", self.calls[-1])
                    self.assertNotIn("version_compatibility", result)

    def test_settings_flag_is_in_executed_argv_and_retained_source_provenance(self):
        result = self.invoke("settings", allow_newer_file=True)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(self.calls[0].count("--allow-newer-file"), 1)
        self.assertEqual(Path(self.calls[0][-1]), self.source.resolve())
        self.assertEqual(result["version_compatibility"]["scope"], "native_cli_input_version_gate_only")
        self.assertEqual(result["version_compatibility"]["source_commit"], "bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c")
        self.assertFalse(result["version_compatibility"]["input_metadata_rewritten"])
        self.assertEqual(self.source.read_bytes(), self.source_bytes)
        retained = json.loads((Path(result["evidence_directory"]) / "receipt.json").read_text())
        self.assertEqual(retained["version_compatibility"], result["version_compatibility"])

    def test_slice_flag_reuses_builder_and_cannot_override_failed_validation(self):
        self.helper.validate_gcode_file.return_value = {"ok": False, "reason": "fixture bounds failure"}
        result = self.invoke("slice", allow_newer_file=True)
        self.assertEqual(result["status"], "validation_failed")
        self.assertEqual(self.calls[0].count("--allow-newer-file"), 1)
        self.helper.build_backend_command.assert_called_once()
        self.helper.validate_gcode_file.assert_called_once()
        self.assertEqual(self.source.read_bytes(), self.source_bytes)
        self.assertTrue(result["input_unchanged"])

    def test_nonboolean_values_are_rejected_before_execution_or_profile_loading(self):
        for operation in ("settings", "slice"):
            for value in (1, "true", None):
                with self.subTest(operation=operation, value=value):
                    with self.assertRaisesRegex(ValueError, "must be boolean"):
                        self.invoke(operation, allow_newer_file=value)
        self.execute_mock.assert_not_called()
        self.loader_mock.assert_not_called()

    def test_enabled_flag_rejects_other_brands_versions_and_families(self):
        for name, version, family in (("OrcaSlicer", "2.4.1", "orca"),
                ("Bambu Studio", "2.4.1", "orca"), ("Snapmaker Orca", "2.4.2", "orca"),
                ("Snapmaker Orca", "2.4.1", "prusa")):
            self.target.update(name=name, version=version, family=family)
            for operation in ("settings", "slice"):
                with self.subTest(name=name, version=version, family=family, operation=operation):
                    with self.assertRaisesRegex(ValueError, "only for Snapmaker Orca 2.4.1"):
                        self.invoke(operation, allow_newer_file=True)
        self.execute_mock.assert_not_called()
        self.loader_mock.assert_not_called()

    def test_enabled_flag_rejects_mesh_input_without_a_native_attempt(self):
        self.source = self.root / "source.stl"
        self.source.write_bytes(b"fixture mesh")
        for operation in ("settings", "slice"):
            with self.subTest(operation=operation):
                with self.assertRaisesRegex(ValueError, "saved 3MF"):
                    self.invoke(operation, allow_newer_file=True)
        self.execute_mock.assert_not_called()

    def test_native_failure_remains_failed_with_flag_evidence(self):
        self.native_status = "failed"
        for operation in ("settings", "slice"):
            with self.subTest(operation=operation):
                result = self.invoke(operation, allow_newer_file=True)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["execution"]["exit_code"], 24)
                self.assertIn("--allow-newer-file", result["execution"]["argv"])
                self.assertNotIn("artifact", result)

    def test_plan_exposes_flag_without_execution_or_verified_claim(self):
        result = self.invoke("slice", allow_newer_file=True, plan_only=True)
        self.assertEqual(result["status"], "planned")
        self.assertEqual(result["command"].count("--allow-newer-file"), 1)
        self.assertNotIn("execution", result)
        self.execute_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
