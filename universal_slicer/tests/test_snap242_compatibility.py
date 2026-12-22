"""Exact-version adapter contracts only; no native slicer or GUI is executed."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_cli, native_exports, service, windows_ui as ui


class Snap242Compatibility(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="snap242-contract-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve(strict=True)
        # These fake installed files never run and have no native PE resource.
        reader = patch.object(ui, "_windows_file_versions", side_effect=lambda paths: {
            str(Path(path).resolve()).casefold(): {"product_version": self.target["version"], "file_version": self.target["version"]}
            for path in paths})
        reader.start()
        self.addCleanup(reader.stop)
        self.workspace = self.root / "task"
        self.workspace.mkdir()
        installation = self.root / "installation"
        installation.mkdir()
        executable = installation / "snapmaker-orca.exe"
        executable.write_bytes(b"fake current installation; never executed")
        self.target = {"id": "snapmaker-orca-test", "name": "Snapmaker Orca", "family": "orca",
            "path": str(executable), "installation_root": str(installation), "version": "2.4.2"}
        self.data = self.workspace / "fresh-seed"
        self.data.mkdir()
        self.config = {"app": {key: False for key in (
            "single_instance", "associate_3mf", "associate_stl", "associate_step", "associate_gcode",
            "sync_system_preset", "sync_user_preset")}, "models": [], "filaments": []}
        self.config_path = self.data / "Snapmaker_Orca.conf"

    def write_config(self):
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")

    def seed(self):
        self.write_config()
        source = self.data / "system" / "Snapmaker.json"
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b'{"name":"current OEM fixture, not a native profile"}\n')
        request = ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)
        document = {"schema": "velvetos.universal_slicer.owned_data_seed.v1", "target": request["target"],
            "configuration": request["configuration"], "oem_files": [{"path": str(source),
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "relative_path": "system/Snapmaker.json"}]}
        path = self.workspace / "seed.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path, document

    def test_fresh_seed_preserves_each_explicit_gateway_boolean_and_source_hash(self):
        for value in (False, True):
            with self.subTest(value=value):
                self.config["app"]["enable_model_station"] = value
                seed_path, seed = self.seed()
                original = self.config_path.read_bytes()
                result = ui.prepare_owned_data(self.target, self.workspace, seed_path)
                copied = Path(result["configuration"]["path"])
                self.assertEqual(result["target"]["version"], "2.4.2")
                self.assertFalse(result["gui_executed"])
                self.assertEqual(copied.read_bytes(), original)
                self.assertEqual(self.config_path.read_bytes(), original)
                self.assertIs(json.loads(copied.read_text())["app"]["enable_model_station"], value)
                self.assertEqual(json.loads(seed_path.read_text()), seed)

    def test_missing_or_nonboolean_gateway_setting_is_not_replaced_with_a_default(self):
        for value in (None, "false", 0):
            with self.subTest(value=value):
                self.config["app"]["enable_model_station"] = value
                if value is None:
                    self.config["app"].pop("enable_model_station")
                self.write_config()
                with self.assertRaisesRegex(ui.WindowsUiError, "observed enable_model_station Boolean"):
                    ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)
        self.assertFalse((self.workspace / "ui-sessions").exists())

    def test_old_seed_cannot_be_relabelled_as_current_and_future_version_stays_refused(self):
        self.config["app"]["enable_model_station"] = False
        seed_path, document = self.seed()
        document["target"]["version"] = "2.4.1"
        document["target"]["sha256"] = hashlib.sha256(b"old installation").hexdigest()
        seed_path.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(ui.WindowsUiError, "exact installation and version"):
            ui.prepare_owned_data(self.target, self.workspace, seed_path)
        self.assertFalse((self.workspace / "gui-data").exists())
        self.target["version"] = "2.4.3"
        with self.assertRaisesRegex(ui.WindowsUiError, "verified isolation recipe"):
            ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)

    def test_old_gui_recipe_remains_valid_without_new_gateway_field(self):
        self.target["version"] = "2.4.1"
        self.write_config()
        request = ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)
        self.assertEqual(request["target"]["version"], "2.4.1")
        self.config["app"]["enable_model_station"] = False
        self.write_config()
        with self.assertRaisesRegex(ui.WindowsUiError, "unvalidated app preferences"):
            ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)

    def test_service_uses_current_oem_profile_unchanged_and_keeps_old_workaround_exact(self):
        instance = service.Service.__new__(service.Service)
        instance.workspace = self.workspace
        fields = {"native_settings": ["selected-machine.json", "selected-process-without-nozzle.json"],
            "native_filaments": ["explicit-current-filament.json"], "selected_profile": {"machine_name": "Chosen U1"}}
        original = copy.deepcopy(fields)
        with patch.object(service, "load_selected_profile", return_value=fields) as loader, \
             patch.object(service, "prepare_snapmaker_cli_profile") as compatibility:
            result = instance._load_profile("explicit-wrapper.json", self.target)
            loader.assert_called_once_with("explicit-wrapper.json", self.target)
            compatibility.assert_not_called()
            self.assertEqual(result, original)
            self.assertEqual(fields, original)
        with patch.object(service, "load_selected_profile", return_value=copy.deepcopy(original)), \
             patch.object(service, "prepare_snapmaker_cli_profile", return_value={
                 "selected_profile_fields": copy.deepcopy(original), "status": "prepared"}) as compatibility:
            old = dict(self.target, version="2.4.1")
            instance._load_profile("explicit-wrapper.json", old)
            compatibility.assert_called_once_with(old, "explicit-wrapper.json", self.workspace, selected_machine="Chosen U1")

    def test_ordinary_current_settings_argv_omits_old_override_and_retains_failure(self):
        source = self.workspace / "fixture.3mf"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("3D/3dmodel.model", "test model, never passed to a slicer")
        before = source.read_bytes()
        with patch.object(native_cli, "_execute", return_value={"status": "failed", "exit_code": 1}) as execute:
            result = native_exports.export_settings(self.target, source, self.workspace / "settings.json", self.workspace)
        argv = execute.call_args.args[0]
        self.assertIn("--export-settings", argv)
        self.assertNotIn("--allow-newer-file", argv)
        self.assertEqual(result["status"], "failed")
        self.assertNotIn("version_compatibility", result)
        self.assertEqual(source.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell request/provenance contract")
    def test_child_requires_current_boolean_and_reports_the_exact_source_commit(self):
        worker = str(ui._WORKER).replace("'", "''")
        script = r"""
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile('%s',[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Parse failure'}
foreach($name in @('Refuse','Assert-SnapmakerPeVersion','Validate-Request','Menu-Spec','Shortcut-Spec','Invoke-SnapSetupStep')) {
 $definition=$ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
function Digest {param($Path) return 'mock-sha'}
function Check-Contained {param($Path,$Root) return $Path}
function Get-Item {param($LiteralPath) return [pscustomobject]@{VersionInfo=[pscustomobject]@{OriginalFilename='Snapmaker_Orca.exe';ProductName='Snapmaker Orca';ProductVersion=[string]$Request.target.version;FileVersion=[string]$Request.target.version}}}
function Get-Content {param($LiteralPath,[switch]$Raw) return $script:configurationText}
$Schema='velvetos.universal_slicer.windows_ui.v1';$IdleGateSeconds=120
$AttemptRoot='D:\task\ui-sessions\aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';$RequestPath=$AttemptRoot+'\request.json'
$Request=[pscustomobject]@{schema=$Schema;attempt_id='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';host=[Environment]::MachineName;workspace='D:\task';action='launch';idle_seconds_required=120;max_nodes=500;max_depth=12;screenshot=$false;
 target=[pscustomobject]@{brand='snapmaker';path='C:\Slicer\snapmaker-orca.exe';installation_root='C:\Slicer';version='2.4.2';sha256='mock-sha'};
 data_directory='D:\task\data';configuration=[pscustomobject]@{path='D:\task\data\Snapmaker_Orca.conf';sha256='mock-sha'};input=$null;diagnostic_webview_accessibility=$false}
$app=@{};foreach($key in @('single_instance','associate_3mf','associate_stl','associate_step','associate_gcode','sync_system_preset','sync_user_preset')){$app[$key]=$false}
$accepted=@()
foreach($value in @($false,$true)){$app.enable_model_station=$value;$script:configurationText=@{app=$app}|ConvertTo-Json;Validate-Request $Request;$accepted+=$value}
$app.Remove('enable_model_station');$script:configurationText=@{app=$app}|ConvertTo-Json
$missing=$false;try{Validate-Request $Request}catch{$missing=$true}
$app.enable_model_station='false';$script:configurationText=@{app=$app}|ConvertTo-Json
$wrongType=$false;try{Validate-Request $Request}catch{$wrongType=$true}
$app.Remove('enable_model_station');$script:configurationText=@{app=$app}|ConvertTo-Json
$Request.target.version='2.4.1';Validate-Request $Request
$Request.target.version='2.4.3';$future=$false;try{Validate-Request $Request}catch{$future=$true}
$new=Shortcut-Spec 'save_as' 'snapmaker' '2.4.2';$old=Shortcut-Spec 'save_as' 'snapmaker' '2.4.1'
# Exercise the actual receipt producer; an empty observed tree must stop before any GUI action.
function Snapshot-Tree {param($Binding) return @{windows=@();nodes=@()}}
$Request | Add-Member -NotePropertyName setup_step -NotePropertyValue 'get_started'
$wizard=@{}
foreach($release in @('2.4.1','2.4.2')){
 $Request.target.version=$release;$record=[ordered]@{};$stoppedBeforeInput=$false
 try{Invoke-SnapSetupStep $null $null $record}catch{
  if($_.Exception.Message -cne 'REFUSED_SNAP_SETUP_WIZARD_NOT_UNIQUE'){throw}
  $stoppedBeforeInput=$true
 }
 $wizard[$release]=@{details=$record.action_details;stopped_before_input=$stoppedBeforeInput}
}
ConvertTo-Json -InputObject @{accepted=$accepted;missing_refused=$missing;wrong_type_refused=$wrongType;future_refused=$future;new=$new;old=$old;wizard=$wizard} -Depth 8 -Compress
""" % worker
        result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        observed = json.loads(result.stdout)
        self.assertEqual(observed["accepted"], [False, True])
        self.assertTrue(all(observed[k] for k in ("missing_refused", "wrong_type_refused", "future_refused")))
        self.assertEqual(observed["new"]["source_commit"], "e8f1aa06d6881c87083fcb79c674479dae22b6a7")
        self.assertEqual(observed["old"]["source_commit"], "bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c")
        self.assertEqual(observed["new"]["chord"], "Ctrl+Shift+S")
        for version, commit in (
                ("2.4.1", "bac6fd5c1e1c23ddf057cf6471ba4ed7ed621c4c"),
                ("2.4.2", "e8f1aa06d6881c87083fcb79c674479dae22b6a7")):
            wizard = observed["wizard"][version]
            self.assertTrue(wizard["stopped_before_input"])
            self.assertEqual(wizard["details"]["source_commit"], commit)
            self.assertFalse(wizard["details"]["leaf_dispatch_started"])
            self.assertFalse(wizard["details"]["leaf_dispatched"])
        self.assertEqual(observed["wizard"]["2.4.1"]["details"]["source"],
            "resources/web/guide/1/index.html;11/11.js;3/3.js;21/21.js;22/22.js;WebGuideDialog.cpp:441-703")
        self.assertEqual(observed["wizard"]["2.4.2"]["details"]["source"],
            "resources/web/guide/1/index.html:22;11/11.js:53-67;3/3.js:67-86;21/21.js:310-357;22/22.js:500-571;WebGuideDialog.cpp:441-504,633-715")


if __name__ == "__main__":
    unittest.main()
