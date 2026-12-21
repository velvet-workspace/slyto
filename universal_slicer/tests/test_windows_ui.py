"""Focused request, provenance and identity checks; no desktop interaction."""
import copy
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from universal_slicer import windows_ui as ui


class WindowsUiContractTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name).resolve(strict=True)
        # Fake test executables have no PE resource. The Snap fixture is 2.4.1;
        # actual stale-version rejection has separate metadata-reader contracts.
        reader = patch.object(ui, "_windows_file_versions", side_effect=lambda paths: {
            str(pathlib.Path(path).resolve()).casefold(): {"product_version": "2.4.1", "file_version": "2.4.1"}
            for path in paths})
        reader.start()
        self.addCleanup(reader.stop)
        self.workspace = self.root / "task"
        self.workspace.mkdir()
        installation = self.root / "Bambu Studio"
        installation.mkdir()
        executable = installation / "bambu-studio.exe"
        executable.write_bytes(b"test installation; never executed")
        self.target = {"id": "bambu-studio-test", "name": "Bambu Studio", "family": "orca",
                       "path": str(executable), "installation_root": str(installation), "version": "02.09.02.62"}
        self.data = self.workspace / "isolated data"
        self.data.mkdir()
        self.config = {"app": {key: False for key in (
            "single_instance", "associate_3mf", "associate_stl", "associate_step", "associate_gcode",
            "sync_system_preset", "sync_user_preset")}, "models": [], "filaments": []}
        self.write_config()
        self.input = self.workspace / "input.3mf"
        self.input.write_bytes(b"task fixture")

    def write_config(self):
        (self.data / "BambuStudio.conf").write_text(json.dumps(self.config), encoding="utf-8")

    def prepare(self, **kwargs):
        return ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data,
                                  input_path=kwargs.pop("input_path", self.input), **kwargs)

    def binding(self):
        request = self.prepare()
        directory = self.workspace / "ui-sessions" / request["attempt_id"]
        directory.mkdir(parents=True)
        request_path = directory / "request.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        target = request["target"]
        binding = {"schema": ui.SCHEMA, "attempt_id": request["attempt_id"], "pid": 999999,
                   "start_time_utc_ticks": 638000000000000000, "target_id": target["id"],
                   "data_directory": request["data_directory"], "input": request["input"],
                   "executable_path": target["path"], "executable_sha256": target["sha256"],
                   "launch_request_sha256": hashlib.sha256(request_path.read_bytes()).hexdigest()}
        path = directory / "binding.json"
        path.write_text(json.dumps(binding), encoding="utf-8")
        return path, request_path

    def seed(self):
        source = self.data / "system" / "BBL.json"
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b'{"name":"Task OEM fixture"}\n')
        request = self.prepare()
        seed = {"schema": "velvetos.universal_slicer.owned_data_seed.v1", "target": request["target"],
                "configuration": request["configuration"], "oem_files": [{"path": str(source),
                    "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "relative_path": "system/BBL.json"}]}
        path = self.workspace / "seed.json"
        path.write_text(json.dumps(seed), encoding="utf-8")
        return path, seed

    def test_launch_request_pins_owned_files_without_any_execution(self):
        request = self.prepare(screenshot=True)
        self.assertEqual(request["input"]["sha256"], hashlib.sha256(b"task fixture").hexdigest())
        self.assertEqual(request["idle_seconds_required"], 120)
        self.assertEqual(request["max_nodes"], 300)
        self.assertFalse((self.workspace / "ui-sessions").exists())

    def test_external_project_and_symlink_are_rejected(self):
        external = self.root / "user-project.3mf"
        external.write_bytes(b"user data")
        with self.assertRaisesRegex(ui.WindowsUiError, "inside the task workspace"):
            self.prepare(input_path=external)
        linked = self.workspace / "linked.3mf"
        try:
            linked.symlink_to(external)
        except (OSError, NotImplementedError):
            return
        with self.assertRaisesRegex(ui.WindowsUiError, "links or reparse"):
            self.prepare(input_path=linked)

    def test_existing_associations_sync_and_private_sections_refused(self):
        for key in ("single_instance", "associate_3mf", "sync_user_preset"):
            self.config["app"][key] = True
            self.write_config()
            with self.assertRaisesRegex(ui.WindowsUiError, key):
                self.prepare()
            self.config["app"][key] = False
        self.config["access_code"] = {"not_real": "do not copy"}
        self.write_config()
        with self.assertRaisesRegex(ui.WindowsUiError, "nonsecret"):
            self.prepare()

    def test_wrong_executable_or_unproven_version_cannot_launch(self):
        self.target["id"] = "orcaslicer-test"
        with self.assertRaisesRegex(ui.WindowsUiError, "Only discovered"):
            self.prepare()
        self.target["id"] = "bambu-studio-test"
        self.target["version"] = "future"
        with self.assertRaisesRegex(ui.WindowsUiError, "verified isolation recipe"):
            self.prepare()

    def test_exact_orca_and_snapmaker_use_their_own_isolated_config(self):
        for name, identity, version, config in (
            ("orca-slicer.exe", "orcaslicer-test", "2.5.2", "OrcaSlicer.conf"),
            ("snapmaker-orca.exe", "snapmaker-orca-test", "2.4.1", "Snapmaker_Orca.conf"),
        ):
            target = dict(self.target, id=identity, version=version,
                          path=str(pathlib.Path(self.target["installation_root"]) / name))
            pathlib.Path(target["path"]).write_bytes(b"never executed")
            (self.data / config).write_text(json.dumps(self.config), encoding="utf-8")
            request = ui.prepare_request(target, self.workspace, "launch", data_directory=self.data)
            self.assertEqual(pathlib.Path(request["configuration"]["path"]).name, config)

    def test_accessibility_diagnostic_is_only_a_typed_fresh_orca_launch(self):
        with self.assertRaisesRegex(ui.WindowsUiError, "fresh Orca"):
            self.prepare(diagnostic_webview_accessibility=True)
        target = dict(self.target, id="orcaslicer-test", version="2.5.2",
                      path=str(pathlib.Path(self.target["installation_root"]) / "orca-slicer.exe"))
        pathlib.Path(target["path"]).write_bytes(b"never executed")
        (self.data / "OrcaSlicer.conf").write_text(json.dumps(self.config), encoding="utf-8")
        request = ui.prepare_request(target, self.workspace, "launch", data_directory=self.data,
                                     diagnostic_webview_accessibility=True)
        self.assertTrue(request["diagnostic_webview_accessibility"])
        self.assertNotIn("environment", request)
        with self.assertRaisesRegex(ui.WindowsUiError, "boolean"):
            ui.prepare_request(target, self.workspace, "launch", data_directory=self.data,
                               diagnostic_webview_accessibility="--remote-debugging-port=9222")
        with self.assertRaisesRegex(ui.WindowsUiError, "fresh Orca"):
            ui.prepare_request(target, self.workspace, "snapshot", diagnostic_webview_accessibility=True)

    def test_no_command_or_arbitrary_pid_surface(self):
        with self.assertRaisesRegex(ui.WindowsUiError, "Supported actions"):
            ui.prepare_request(self.target, self.workspace, "execute")
        with self.assertRaises(TypeError):
            self.prepare(command="anything")
        with self.assertRaisesRegex(ui.WindowsUiError, "previously recorded binding"):
            ui.prepare_request(self.target, self.workspace, "snapshot")

    def test_fixture_discard_requires_explicit_unchanged_original_orca_stl(self):
        executable = pathlib.Path(self.target["path"]).with_name("orca-slicer.exe")
        executable.write_bytes(b"test Orca executable; never executed")
        self.target.update(id="orcaslicer-test", path=str(executable), version="2.5.2")
        (self.data / "OrcaSlicer.conf").write_text(json.dumps(self.config), encoding="utf-8")
        self.input = self.workspace / "disposable.stl"
        self.input.write_bytes(b"original disposable fixture")
        binding, _ = self.binding()
        request = ui.prepare_request(self.target, self.workspace, "close_owned", binding_path=binding,
                                     discard_owned_fixture=True, fixture_path=self.input)
        self.assertEqual(request["fixture"]["sha256"], hashlib.sha256(self.input.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ui.WindowsUiError, "original fixture_path"):
            ui.prepare_request(self.target, self.workspace, "close_owned", binding_path=binding,
                               discard_owned_fixture=True)
        with self.assertRaisesRegex(ui.WindowsUiError, "explicit discard_owned_fixture"):
            ui.prepare_request(self.target, self.workspace, "close_owned", binding_path=binding,
                               fixture_path=self.input)
        with self.assertRaisesRegex(ui.WindowsUiError, "explicit owned Orca"):
            ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding,
                               discard_owned_fixture=True, fixture_path=self.input)
        self.input.write_bytes(b"changed input")
        with self.assertRaisesRegex(ui.WindowsUiError, "unchanged original task STL"):
            ui.prepare_request(self.target, self.workspace, "close_owned", binding_path=binding,
                               discard_owned_fixture=True, fixture_path=self.input)

    def test_binding_cannot_be_reused_with_changed_request_or_executable(self):
        binding, request_path = self.binding()
        request = ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding)
        self.assertEqual(request["binding"]["identity"]["pid"], 999999)
        original = request_path.read_bytes()
        request_path.write_bytes(original + b" ")
        with self.assertRaisesRegex(ui.WindowsUiError, "original launch request"):
            ui.prepare_request(self.target, self.workspace, "close_owned", binding_path=binding)
        request_path.write_bytes(original)
        pathlib.Path(self.target["path"]).write_bytes(b"different executable")
        with self.assertRaisesRegex(ui.WindowsUiError, "original launch request"):
            ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding)

    def test_receipt_cannot_claim_system_or_different_session_success(self):
        request = self.prepare()
        receipt = {"schema": ui.SCHEMA, "attempt_id": request["attempt_id"], "request_sha256": "a" * 64,
                   "action": "launch", "source_sha256": "b" * 64, "status": "verified", "idle_seconds": 121,
                   "identity": {"system": False, "elevated": False, "session": 1, "sid": "test-user"},
                   "console": {"session": 1, "sid": "test-user"}}
        ui._check_receipt(receipt, request, "a" * 64, "b" * 64)
        for field, value in (("system", True), ("elevated", True), ("session", 0), ("sid", "other-user")):
            changed = copy.deepcopy(receipt)
            changed["identity"][field] = value
            with self.assertRaisesRegex(ui.WindowsUiError, "LIMITED interactive"):
                ui._check_receipt(changed, request, "a" * 64, "b" * 64)

    def test_typed_actions_require_binding_and_validate_clone_count(self):
        binding, _ = self.binding()
        request = ui.prepare_request(self.target, self.workspace, "clone_selected", binding_path=binding, count=3)
        self.assertEqual(request["count"], 3)
        for count in (None, 0, 1001, True, 2.5, "2"):
            with self.subTest(count=count), self.assertRaisesRegex(ui.WindowsUiError, "count must"):
                ui.prepare_request(self.target, self.workspace, "clone_selected", binding_path=binding, count=count)
        with self.assertRaisesRegex(ui.WindowsUiError, "Only clone_selected"):
            ui.prepare_request(self.target, self.workspace, "select_all", binding_path=binding, count=1)
        with self.assertRaisesRegex(ui.WindowsUiError, "previously recorded binding"):
            ui.prepare_request(self.target, self.workspace, "undo")
        with self.assertRaisesRegex(ui.WindowsUiError, "only by the verified Orca"):
            ui.prepare_request(self.target, self.workspace, "plugins_dialog", binding_path=binding)

    def test_save_as_cannot_overwrite_or_write_outside_task(self):
        binding, _ = self.binding()
        destination = self.workspace / "new copy.3mf"
        request = ui.prepare_request(self.target, self.workspace, "save_as", binding_path=binding, output_path=destination)
        self.assertEqual(pathlib.Path(request["output_path"]), destination.resolve())
        self.assertFalse(destination.exists())
        for path in (self.input, self.root / "outside.3mf", self.workspace / "file.gcode", self.workspace / "missing" / "file.3mf"):
            with self.subTest(path=str(path)), self.assertRaises(ui.WindowsUiError):
                ui.prepare_request(self.target, self.workspace, "save_as", binding_path=binding, output_path=path)
        with self.assertRaisesRegex(ui.WindowsUiError, "Only save_as"):
            ui.prepare_request(self.target, self.workspace, "redo", binding_path=binding, output_path=destination)

    def test_fixed_copy_compositions_require_new_artifact_and_exact_clone_count(self):
        binding, _ = self.binding()
        for action in ("clone_all_save_copy", "undo_save_copy", "redo_save_copy"):
            kwargs = {"count": 2} if action == "clone_all_save_copy" else {}
            destination = self.workspace / (action + ".3mf")
            request = ui.prepare_request(self.target, self.workspace, action, binding_path=binding,
                                         output_path=destination, **kwargs)
            self.assertEqual(request["action"], action)
            self.assertEqual(pathlib.Path(request["output_path"]), destination.resolve())
            with self.subTest(action=action), self.assertRaises(ui.WindowsUiError):
                ui.prepare_request(self.target, self.workspace, action, binding_path=binding, **kwargs)
            destination.write_bytes(b"existing task artifact")
            with self.subTest(action=action), self.assertRaises(ui.WindowsUiError):
                ui.prepare_request(self.target, self.workspace, action, binding_path=binding,
                                   output_path=destination, **kwargs)
        with self.assertRaisesRegex(ui.WindowsUiError, "count must"):
            ui.prepare_request(self.target, self.workspace, "clone_all_save_copy", binding_path=binding,
                               output_path=self.workspace / "missing-count.3mf")
        with self.assertRaises(TypeError):
            ui.prepare_request(self.target, self.workspace, "undo_save_copy", binding_path=binding,
                               output_path=self.workspace / "unsupported-sequence.3mf", steps=["anything"])

    def test_snap_setup_steps_do_not_expose_consent_or_arbitrary_wizard_actions(self):
        binding, _ = self.binding()
        with self.assertRaisesRegex(ui.WindowsUiError, "requires Snapmaker"):
            ui.prepare_request(self.target, self.workspace, "snap_setup_step", binding_path=binding, setup_step="get_started")
        executable = pathlib.Path(self.target["installation_root"]) / "snapmaker-orca.exe"
        executable.write_bytes(b"never executed")
        self.target.update(id="snapmaker-orca-test", path=str(executable), version="2.4.1")
        (self.data / "Snapmaker_Orca.conf").write_text(json.dumps(self.config), encoding="utf-8")
        binding, _ = self.binding()
        for step in ("get_started", "region_next", "skip_telemetry", "printer_next", "filament_finish"):
            request = ui.prepare_request(self.target, self.workspace, "snap_setup_step", binding_path=binding, setup_step=step)
            self.assertEqual(request["setup_step"], step)
        for step in (None, "agree", "join_the_program", "finish", ["get_started"]):
            with self.subTest(step=step), self.assertRaises(ui.WindowsUiError):
                ui.prepare_request(self.target, self.workspace, "snap_setup_step", binding_path=binding, setup_step=step)
        with self.assertRaisesRegex(ui.WindowsUiError, "Only snap_setup_step"):
            ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding, setup_step="get_started")

    def test_clone_resume_rejects_changed_baseline_count_and_already_dispatched_ok(self):
        binding, _ = self.binding()
        output = self.workspace / "clone-copy.3mf"
        request = ui.prepare_request(self.target, self.workspace, "clone_all_save_copy", binding_path=binding,
                                     count=1, output_path=output)
        attempt = self.workspace / "ui-sessions" / request["attempt_id"]
        attempt.mkdir()
        request_file = attempt / "request.json"
        request_file.write_text(json.dumps(request), encoding="utf-8")
        baseline = attempt / "before-action.3mf"
        baseline.write_bytes(b"native baseline mock")
        artifact = {"path": str(baseline), "sha256": hashlib.sha256(baseline.read_bytes()).hexdigest(),
                    "bytes": baseline.stat().st_size, "file_created": True}
        leaf = {"leaf_dispatched": True, "value_readback": None, "artifact": None, "steps": []}
        receipt = {"status": "failed", "failure": "REFUSED_CLONE_COUNT_FIELD_NOT_UNIQUE",
                   "request_sha256": hashlib.sha256(request_file.read_bytes()).hexdigest(),
                   "binding": json.loads(binding.read_text()), "action_details": {"baseline_artifact": artifact,
                    "steps": [{"action": "save_baseline_copy", "status": "dispatched"},
                              {"action": "select_all", "status": "dispatched"},
                              {"action": "clone_selected", "status": "failed", "action_details": leaf}]}}
        path = attempt / "receipt.json"
        path.write_text(json.dumps(receipt), encoding="utf-8")
        def resume(count=1):
            return ui.prepare_request(self.target, self.workspace, "clone_all_save_copy", binding_path=binding,
                                      count=count, output_path=output, resume_ui_receipt=path)
        self.assertEqual(resume()["resume_clone"]["baseline_artifact"], artifact)
        with self.assertRaisesRegex(ui.WindowsUiError, "untouched"):
            resume(count=2)
        leaf["steps"] = [{"name": "OK", "phase": "dispatched"}]
        path.write_text(json.dumps(receipt), encoding="utf-8")
        with self.assertRaisesRegex(ui.WindowsUiError, "untouched"):
            resume()
        leaf["steps"] = []
        path.write_text(json.dumps(receipt), encoding="utf-8")
        baseline.write_bytes(b"changed model")
        with self.assertRaisesRegex(ui.WindowsUiError, "baseline changed"):
            resume()
        with self.assertRaisesRegex(ui.WindowsUiError, "Only clone_all_save_copy"):
            ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding, resume_ui_receipt=path)

    def test_dispatched_receipt_cannot_claim_model_verification(self):
        binding, _ = self.binding()
        request = ui.prepare_request(self.target, self.workspace, "select_all", binding_path=binding)
        receipt = {"schema": ui.SCHEMA, "attempt_id": request["attempt_id"], "action": "select_all",
                   "request_sha256": "a" * 64, "source_sha256": "b" * 64, "status": "dispatched", "idle_seconds": 121,
                   "functional_effect_verified": False,
                   "identity": {"system": False, "elevated": False, "session": 1, "sid": "test-user"},
                   "console": {"session": 1, "sid": "test-user"}}
        ui._check_receipt(receipt, request, "a" * 64, "b" * 64)
        for change in ({"status": "verified"}, {"functional_effect_verified": True}):
            with self.assertRaisesRegex(ui.WindowsUiError, "verified model effect"):
                ui._check_receipt(dict(receipt, **change), request, "a" * 64, "b" * 64)

    def test_read_only_snapshot_does_not_require_input_idle_but_keeps_identity(self):
        binding, _ = self.binding()
        request = ui.prepare_request(self.target, self.workspace, "snapshot", binding_path=binding)
        receipt = {"schema": ui.SCHEMA, "attempt_id": request["attempt_id"], "action": "snapshot",
                   "request_sha256": "a" * 64, "source_sha256": "b" * 64, "status": "verified", "idle_seconds": 0,
                   "identity": {"system": False, "elevated": False, "session": 1, "sid": "test-user"},
                   "console": {"session": 1, "sid": "test-user"}}
        ui._check_receipt(receipt, request, "a" * 64, "b" * 64)
        receipt["identity"]["sid"] = "other-user"
        with self.assertRaisesRegex(ui.WindowsUiError, "LIMITED interactive"):
            ui._check_receipt(receipt, request, "a" * 64, "b" * 64)

    def test_explicit_prepared_seed_copies_exact_bytes_to_new_data_directory(self):
        seed_path, seed = self.seed()
        result = ui.prepare_owned_data(self.target, self.workspace, seed_path)
        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["gui_executed"])
        self.assertFalse(result["inheritance_resolution_executed"])
        self.assertEqual(result["oem_file_count"], 1)
        self.assertTrue(pathlib.Path(result["preparation_path"]).is_file())
        for copied in result["copied_files"]:
            self.assertEqual(pathlib.Path(copied["source_path"]).read_bytes(), pathlib.Path(copied["path"]).read_bytes())
            self.assertTrue(pathlib.Path(copied["path"]).resolve().is_relative_to((self.workspace / "gui-data").resolve()))
        second = ui.prepare_owned_data(self.target, self.workspace, seed_path)
        self.assertNotEqual(result["data_directory"], second["data_directory"])
        self.assertEqual(json.loads(seed_path.read_text()), seed)

    def test_seed_rejects_changed_target_hash_and_destination_escape(self):
        seed_path, seed = self.seed()
        for change in ("version", "source_hash", "escape", "duplicate"):
            changed = copy.deepcopy(seed)
            if change == "version":
                changed["target"]["version"] = "other version"
            elif change == "source_hash":
                changed["oem_files"][0]["sha256"] = "0" * 64
            elif change == "escape":
                changed["oem_files"][0]["relative_path"] = "system/../../outside.json"
            else:
                changed["oem_files"].append(copy.deepcopy(changed["oem_files"][0]))
            seed_path.write_text(json.dumps(changed), encoding="utf-8")
            with self.subTest(change=change), self.assertRaises(ui.WindowsUiError):
                ui.prepare_owned_data(self.target, self.workspace, seed_path)
        self.assertFalse((self.workspace / "gui-data").exists())

    def test_bounds_and_request_hash_mismatch(self):
        for kwargs in ({"max_nodes": 501}, {"max_depth": 13}, {"screenshot": "yes"}):
            with self.assertRaises(ui.WindowsUiError):
                self.prepare(**kwargs)
        request = self.prepare()
        with self.assertRaisesRegex(ui.WindowsUiError, "exact request and source"):
            ui._check_receipt({"schema": ui.SCHEMA}, request, "a" * 64, "b" * 64)

    @unittest.skipUnless(os.name == "nt", "Windows native argument parser")
    def test_worker_native_argument_parser_preserves_spaced_paths(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors) | Out-Null
if($errors.Count -ne 0){throw 'Worker has PowerShell parse errors'}
$source=$tokens | Where-Object {$_.Kind -eq 'HereStringLiteral'} | Select-Object -First 1
Add-Type -TypeDefinition $source.Value -ErrorAction Stop
$arguments=[UniversalSlicerWindowsNative]::Arguments('"C:\\Program Files\\Slicer\\app.exe" "--datadir" "D:\\task space\\data" "D:\\task space\\fixture.3mf"')
$inputType=[UniversalSlicerWindowsNative].GetNestedType('INPUT',[Reflection.BindingFlags]::NonPublic)
$inputSize=[Runtime.InteropServices.Marshal]::SizeOf([Activator]::CreateInstance($inputType))
$invalidFocusRejected=$false
try {[UniversalSlicerWindowsNative]::FocusObservedCanvas([IntPtr]::Zero,[IntPtr]::Zero,1)} catch {$invalidFocusRejected=$true}
$invalidFileRejected=$false
try {[UniversalSlicerWindowsNative]::SetObservedFileName([IntPtr]::Zero,[IntPtr]::Zero,[IntPtr]::Zero,1,'D:\\task\\copy.3mf')} catch {$invalidFileRejected=$true}
$invalidSaveRejected=$false
try {[UniversalSlicerWindowsNative]::ClickObservedSave([IntPtr]::Zero,[IntPtr]::Zero,1)} catch {$invalidSaveRejected=$true}
$invalidCloneRejected=$false
try {[UniversalSlicerWindowsNative]::SetObservedCloneCount([IntPtr]::Zero,[IntPtr]::Zero,1,1)} catch {$invalidCloneRejected=$true}
$invalidWebViewRejected=$false
try {[UniversalSlicerWindowsNative]::ObservedWebViewRenderHosts([IntPtr]::Zero,[IntPtr]::Zero,1)} catch {$invalidWebViewRejected=$true}
ConvertTo-Json -InputObject @{invalid_clone_rejected=$invalidCloneRejected;invalid_webview_rejected=$invalidWebViewRejected;arguments=@($arguments);input_size=$inputSize;pointer_size=[IntPtr]::Size;invalid_focus_rejected=$invalidFocusRejected;invalid_file_rejected=$invalidFileRejected;invalid_save_rejected=$invalidSaveRejected} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["arguments"], [r"C:\Program Files\Slicer\app.exe", "--datadir",
                                              r"D:\task space\data", r"D:\task space\fixture.3mf"])
        self.assertEqual(actual["input_size"], 40 if actual["pointer_size"] == 8 else 28)
        self.assertTrue(actual["invalid_focus_rejected"])
        self.assertTrue(actual["invalid_file_rejected"])
        self.assertTrue(actual["invalid_save_rejected"])
        self.assertTrue(actual["invalid_webview_rejected"])
        self.assertTrue(actual["invalid_clone_rejected"])

    @unittest.skipUnless(os.name == "nt", "Windows observed dialog matching")
    def test_native_filename_fallback_requires_labelled_host_and_unique_child(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker has PowerShell parse errors'}
foreach($name in @('Refuse','Caption','Filename-Field')) {
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
$hostNode=[pscustomobject]@{window_handle=11;class_name='AppControlHost';native_handle=12;name='File name:';parent=-1;enabled=$true;offscreen=$false;control_type='ControlType.Pane';patterns=@()}
$editNode=[pscustomobject]@{window_handle=11;class_name='Edit';native_handle=13;name='fixture.3mf';parent=0;enabled=$true;offscreen=$false;control_type='ControlType.Pane';patterns=@()}
$tree=@{nodes=@($hostNode,$editNode)}
$found=Filename-Field @{} $tree 11
$tree.nodes=@($hostNode,$editNode,$editNode)
$ambiguous=$false;try {Filename-Field @{} $tree 11 | Out-Null} catch {$ambiguous=$true}
$tree.nodes=@($hostNode,$editNode);$hostNode.name='Search'
$wrongLabel=$false;try {Filename-Field @{} $tree 11 | Out-Null} catch {$wrongLabel=$true}
ConvertTo-Json -InputObject @{handle=$found.native_handle;ambiguous_rejected=$ambiguous;wrong_label_rejected=$wrongLabel} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["handle"], 13)
        self.assertTrue(actual["ambiguous_rejected"])
        self.assertTrue(actual["wrong_label_rejected"])

    @unittest.skipUnless(os.name == "nt", "Windows partial composition behavior")
    def test_copy_composition_stops_before_save_when_clone_dispatch_fails(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker has PowerShell parse errors'}
$definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Invoke-CopyComposition'},$true)
. ([scriptblock]::Create($definition[0].Extent.Text))
function Assert-Owned {param($Binding,$Context)}
function Check-Idle {}
function Write-Record {param($Path,$Value)}
function Refuse {param($Reason) throw $Reason}
$script:actions=New-Object 'System.Collections.Generic.List[string]'
function Invoke-TypedAction {param($Binding,$Context,$Record,$Action,$OutputPath)
 $script:actions.Add($Action)
 if($Action -eq 'clone_selected'){throw 'Observed clone dialog was unavailable'}
 $Record.status='dispatched';$Record.before_tree=@{observed=$true};$Record.tree=@{observed=$true}
 $Record.action_details=@{artifact=@{path=$OutputPath;sha256='test mock only';bytes=1}}
}
$Request=@{action='clone_all_save_copy';count=1;output_path='D:\\task\\final.3mf'}
$AttemptRoot=[IO.Path]::Combine([IO.Path]::GetTempPath(),[Guid]::NewGuid().ToString('N'))
$record=[ordered]@{status='failed';before_tree=$null;tree=$null;action_details=$null;functional_effect_verified=$false}
$failed=$false
try {Invoke-CopyComposition @{} @{} $record} catch {$failed=$true}
ConvertTo-Json -InputObject @{failed=$failed;actions=$script:actions.ToArray();steps=@($record.action_details.steps | ForEach-Object {$_.status});record_status=$record.status;functional_effect_verified=$record.functional_effect_verified;baseline_path=$record.action_details.baseline_artifact.path;clone_count=$record.action_details.clone_count;request_output=$Request.output_path} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertTrue(actual["failed"])
        self.assertEqual(actual["actions"], ["save_as", "select_all", "clone_selected"])
        self.assertEqual(actual["steps"], ["dispatched", "dispatched", "failed"])
        self.assertEqual(actual["record_status"], "failed")
        self.assertFalse(actual["functional_effect_verified"])
        self.assertEqual(pathlib.Path(actual["baseline_path"]).name, "before-action.3mf")
        self.assertEqual(actual["clone_count"], 1)
        self.assertEqual(actual["request_output"], r"D:\task\final.3mf")

    @unittest.skipUnless(os.name == "nt", "Windows observed search focus guard")
    def test_fixed_plugin_search_requires_the_observed_focused_search_field(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker has PowerShell parse errors'}
foreach($name in @('Caption','Assert-SpeedDialFocusObservation')){
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
function Refuse {param($Reason) throw $Reason}
$good=@{name='Search actions';control_type='ControlType.Edit';enabled=$true;offscreen=$false;keyboard_focusable=$true;has_keyboard_focus=$true;webview_root=123}
Assert-SpeedDialFocusObservation $good
$refused=New-Object 'System.Collections.Generic.List[string]'
foreach($key in @('name','control_type','has_keyboard_focus','webview_root')){
 $bad=$good.Clone();$bad[$key]=switch($key){'name'{'Project search'} 'control_type'{'ControlType.Document'} 'has_keyboard_focus'{$false} 'webview_root'{0}}
 try {Assert-SpeedDialFocusObservation $bad} catch {$refused.Add($key)}
}
ConvertTo-Json -InputObject @{accepted=$true;refused=$refused.ToArray()} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertTrue(actual["accepted"])
        self.assertEqual(actual["refused"], ["name", "control_type", "has_keyboard_focus", "webview_root"])

    @unittest.skipUnless(os.name == "nt", "Windows exact disposable fixture dialog")
    def test_discard_dialog_requires_exact_untitled_project_and_preference_control(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop';$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
$definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Fixture-SaveControls'},$true)
. ([scriptblock]::Create($definition[0].Extent.Text))
function Refuse {param($Reason) throw $Reason}
$nodes=@()
foreach($pair in @(@('Yes','wxWindowNR'),@('No','wxWindowNR'),@('Cancel','wxWindowNR'),@('Remember my choice.','Static'),@('','Button'),@('The current project has unsaved changes. Would you like to save before continuing?','Static'))){
 $nodes+=@{name=$pair[0];class_name=$pair[1];native_handle=($nodes.Count+10);window_handle=1;enabled=$true;offscreen=$false}
}
$tree=@{windows=@(@{name='Orca Slicer - Save';handle=1},@{name='*Untitled - OrcaSlicer';handle=2});nodes=$nodes}
$selected=Fixture-SaveControls $tree
$tree.windows[1].name='Important project - OrcaSlicer';$wrongProject=$false
try{Fixture-SaveControls $tree}catch{$wrongProject=$true}
$tree.windows[1].name='*Untitled - OrcaSlicer';$tree.nodes=@($nodes | Where-Object {$_.class_name -cne 'Button'});$missingPreference=$false
try{Fixture-SaveControls $tree}catch{$missingPreference=$true}
ConvertTo-Json -InputObject @{selected=$selected.no.name;wrong_project_refused=$wrongProject;missing_preference_refused=$missingPreference} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["selected"], "No")
        self.assertTrue(actual["wrong_project_refused"])
        self.assertTrue(actual["missing_preference_refused"])

    @unittest.skipUnless(os.name == "nt", "Windows UIA rectangle encoding")
    def test_empty_uia_rectangle_serializes_as_explicit_unavailable_json(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop';Add-Type -AssemblyName WindowsBase
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
$definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq 'Rectangle-Observation'},$true)
. ([scriptblock]::Create($definition[0].Extent.Text))
$finite=New-Object Windows.Rect(10,20,30,40)
ConvertTo-Json -InputObject @{empty=(Rectangle-Observation ([Windows.Rect]::Empty));finite=(Rectangle-Observation $finite)} -Depth 5 -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        def reject_constant(value):
            raise ValueError(value)
        actual = json.loads(result.stdout, parse_constant=reject_constant)
        self.assertIsNone(actual["empty"]["value"])
        self.assertFalse(actual["empty"]["available"])
        self.assertEqual(actual["empty"]["reason"], "UIA_Rect_Empty")
        self.assertEqual(actual["finite"]["value"], [10, 20, 30, 40])
        self.assertTrue(actual["finite"]["available"])

    @unittest.skipUnless(os.name == "nt", "Windows request boundary")
    def test_worker_accepts_typed_wizard_steps_without_dispatch(self):
        worker = str(ui._WORKER).replace("'", "''")
        steps = json.dumps(sorted(ui._SNAP_SETUP_STEPS)).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
foreach($name in @('Refuse','Assert-SnapmakerPeVersion','Validate-Request')) {
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
function Digest {param($Path) return 'mock-sha'}
function Check-Contained {param($Path,$Root) return $Path}
function Get-Item {param($LiteralPath) return [pscustomobject]@{VersionInfo=[pscustomobject]@{OriginalFilename='Snapmaker_Orca.exe';ProductName='Snapmaker Orca';ProductVersion='2.4.1';FileVersion='2.4.1'}}}
$Schema='velvetos.universal_slicer.windows_ui.v1';$IdleGateSeconds=120
$AttemptRoot='D:\\task\\ui-sessions\\aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';$RequestPath=$AttemptRoot+'\\request.json'
$Request=[pscustomobject]@{schema=$Schema;attempt_id='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';host=[Environment]::MachineName;workspace='D:\\task';action='snap_setup_step';idle_seconds_required=120;max_nodes=500;max_depth=12;screenshot=$false;
 target=[pscustomobject]@{brand='snapmaker';path='C:\\Slicer\\snapmaker-orca.exe';installation_root='C:\\Slicer';version='2.4.1';sha256='mock-sha'};
 binding=[pscustomobject]@{path='D:\\task\\binding.json';sha256='mock-sha'};setup_step=''}
$accepted=@()
foreach($step in ('%s' | ConvertFrom-Json)){$Request.setup_step=$step;Validate-Request $Request;$accepted+=$step}
$Request.setup_step='agree';$rejected=$false
try {Validate-Request $Request} catch {$rejected=$true}
ConvertTo-Json -InputObject @{accepted=$accepted;consent_rejected=$rejected} -Compress
""" % (worker, steps)
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["accepted"], sorted(ui._SNAP_SETUP_STEPS))
        self.assertTrue(actual["consent_rejected"])

    @unittest.skipUnless(os.name == "nt", "Windows wizard observation guards")
    def test_snap_setup_control_requires_matching_page_and_invokable_unique_control(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
foreach($name in @('Refuse','Caption','Snap-SetupControl')) {
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
function Node([string]$Name,[int]$Index=0,[int]$Parent=-1,[string]$Id='', [string]$Class='') {
 return [pscustomobject]@{index=$Index;parent=$Parent;automation_id=$Id;class_name=$Class;window_handle=11;name=$Name;enabled=$true;offscreen=$false;patterns=@('InvokePatternIdentifiers.Pattern')}
}
$start=Node 'Get Started';$tree=@{nodes=@($start)}
$first=Snap-SetupControl $tree 11 'get_started'
$tree.nodes=@($start,$start);$duplicate=$false
try {Snap-SetupControl $tree 11 'get_started' | Out-Null} catch {$duplicate=$true}
$tree.nodes=@((Node 'Skip'));$wrongPage=$false
try {Snap-SetupControl $tree 11 'skip_telemetry' | Out-Null} catch {$wrongPage=$true}
$tree.nodes+=Node 'Join the Program'
$skip=Snap-SetupControl $tree 11 'skip_telemetry'
$nextLabel=Node 'Next' 8 7;$nextLabel.patterns=@()
$tree.nodes=@($nextLabel);$missingRegions=$false
try {Snap-SetupControl $tree 11 'region_next' | Out-Null} catch {$missingRegions=$true}
$tree.nodes+=Node 'Please select your login region' 1
$tree.nodes+=Node '' 2 -1 'RegionList'
$tree.nodes+=Node '' 3 2 '' 'trans RegionItem RegionSelected TextS1'
$tree.nodes+=Node '' 4 2 '' 'trans RegionItem TextS1'
$tree.nodes+=Node '' 5 2 '' 'trans RegionItem TextS1'
$tree.nodes+=Node '' 7 -1 'AcceptBtn' 'NormalBtn trans'
$next=Snap-SetupControl $tree 11 'region_next';$nextId=$next.automation_id
$tree.nodes[-1].automation_id='OtherButton';$wrongParent=$false
try {Snap-SetupControl $tree 11 'region_next' | Out-Null} catch {$wrongParent=$true}
$heading=Node 'Printer Selection' 0
$content=Node '' 1 -1 'Content'
$check=Node '' 2 1;$check | Add-Member control_type 'ControlType.CheckBox';$check | Add-Member toggle_state 'On'
$nameGroup=Node '' 3 1 '' 'PName'
$name=Node 'Snapmaker U1' 4 3
$accept=Node '' 5 -1 'AcceptBtn'
$nextLabel=Node 'Next' 6 5;$nextLabel.patterns=@()
$tree.nodes=@($heading,$content,$check,$nameGroup,$name,$accept,$nextLabel)
$printer=Snap-SetupControl $tree 11 'printer_next';$printerId=$printer.automation_id
$check.toggle_state='Off';$uncheckedRejected=$false
try {Snap-SetupControl $tree 11 'printer_next' | Out-Null} catch {$uncheckedRejected=$true}
$heading=Node 'Filament Selection' 0
$list=Node '' 1 -1 'ItemBlockArea'
$basic=Node 'Snapmaker PLA Basic' 2 1;$basic | Add-Member control_type 'ControlType.CheckBox';$basic | Add-Member toggle_state 'Off';$basic.patterns=@('TogglePatternIdentifiers.Pattern')
$other=Node 'Generic PLA' 3 1;$other | Add-Member control_type 'ControlType.CheckBox';$other | Add-Member toggle_state 'Off'
$accept=Node '' 4 -1 'AcceptBtn'
$finishLabel=Node 'Finish' 5 4;$finishLabel.patterns=@()
$tree.nodes=@($heading,$list,$basic,$other,$accept,$finishLabel)
$finish=Snap-SetupControl $tree 11 'filament_finish';$finishId=$finish.automation_id
$other.toggle_state='On';$otherSelectionRejected=$false
try {Snap-SetupControl $tree 11 'filament_finish' | Out-Null} catch {$otherSelectionRejected=$true}
ConvertTo-Json -InputObject @{finish_id=$finishId;other_selection_rejected=$otherSelectionRejected;printer_id=$printerId;unchecked_rejected=$uncheckedRejected;first=$first.name;duplicate_rejected=$duplicate;wrong_page_rejected=$wrongPage;skip=$skip.name;missing_regions_rejected=$missingRegions;next_id=$nextId;wrong_parent_rejected=$wrongParent} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["first"], "Get Started")
        self.assertEqual(actual["skip"], "Skip")
        self.assertEqual(actual["next_id"], "AcceptBtn")
        self.assertTrue(actual["wrong_parent_rejected"])
        self.assertEqual(actual["printer_id"], "AcceptBtn")
        self.assertTrue(actual["unchecked_rejected"])
        self.assertEqual(actual["finish_id"], "AcceptBtn")
        self.assertTrue(actual["other_selection_rejected"])
        self.assertTrue(actual["duplicate_rejected"])
        self.assertTrue(actual["wrong_page_rejected"])
        self.assertTrue(actual["missing_regions_rejected"])

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell source-map checks")
    def test_worker_caption_normalization_and_menu_map_without_gui_actions(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = """
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker has PowerShell parse errors'}
foreach($name in @('Refuse','Caption','Menu-Spec','Shortcut-Spec','Input-ContinuationAllowed')) {
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 if($definition.Count -ne 1){throw 'Function definition missing'}
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
$normalized=Caption "&Save Project as...`tCtrl+Shift+S"
$spec=Menu-Spec 'clone_selected' 'bambu'
$rejected=$false
try {Menu-Spec 'plugins_dialog' 'bambu'} catch {$rejected=$true}
$now=[DateTime]::UtcNow
$own=Input-ContinuationAllowed 1000 1000 ($now.AddSeconds(1)) $now
$foreign=Input-ContinuationAllowed 1001 1000 ($now.AddSeconds(1)) $now
$expired=Input-ContinuationAllowed 1000 1000 ($now.AddSeconds(-1)) $now
$shortcuts=@{}
foreach($action in @('select_all','undo','redo','delete_selected','clone_selected','save_as')) {
 $shortcuts[$action]=(Shortcut-Spec $action 'snapmaker').chord
}
$printRejected=$false
try {Shortcut-Spec 'print_plate' 'orca'} catch {$printRejected=$true}
ConvertTo-Json -InputObject @{normalized=$normalized;spec=$spec;unsupported_plugins_rejected=$rejected;own_input=$own;foreign_input=$foreign;expired_action=$expired;shortcuts=$shortcuts;print_rejected=$printRejected} -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        actual = json.loads(result.stdout)
        self.assertEqual(actual["normalized"], "save project as")
        self.assertEqual(actual["spec"]["caption"], "Clone selected")
        self.assertEqual(actual["spec"]["parent_caption"], "Edit")
        self.assertTrue(actual["unsupported_plugins_rejected"])
        self.assertTrue(actual["own_input"])
        self.assertFalse(actual["foreign_input"])
        self.assertFalse(actual["expired_action"])
        self.assertEqual(actual["shortcuts"], {"select_all": "Ctrl+A", "undo": "Ctrl+Z", "redo": "Ctrl+Y",
                                                "delete_selected": "Delete", "clone_selected": "Ctrl+K", "save_as": "Ctrl+Shift+S"})
        self.assertTrue(actual["print_rejected"])


if __name__ == "__main__":
    unittest.main()
