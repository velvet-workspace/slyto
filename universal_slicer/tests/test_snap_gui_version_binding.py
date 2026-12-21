"""Fresh Snapmaker PE-version checks; mocked metadata, no slicer or GUI runs."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import windows_ui as ui


class SnapGuiVersionBinding(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="snap-gui-version-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / "task"
        self.workspace.mkdir()
        self.installation = self.root / "installation"
        self.installation.mkdir()
        self.exe = self.installation / "snapmaker-orca.exe"
        self.exe.write_bytes(b"fake installed Snapmaker2.4.2; never executed")
        self.target = {"id": "snapmaker-orca-test", "name": "Snapmaker Orca", "family": "orca",
                       "path": str(self.exe), "installation_root": str(self.installation), "version": "2.4.2"}
        self.metadata = {"product_version": "2.4.2", "file_version": "2.4.2"}
        self.data = self.workspace / "seed-data"
        self.data.mkdir()
        self.config = {"app": {key: False for key in (
            "single_instance", "associate_3mf", "associate_stl", "associate_step", "associate_gcode",
            "sync_system_preset", "sync_user_preset")}, "models": [], "filaments": []}
        self.config["app"]["enable_model_station"] = True
        self.config_path = self.data / "Snapmaker_Orca.conf"
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        # Replace only this module's os reference, not pathlib's platform state.
        platform_patch = patch.object(ui, "os", SimpleNamespace(name="nt"))
        platform_patch.start()
        self.addCleanup(platform_patch.stop)
        reader = patch.object(ui, "_windows_file_versions", side_effect=self.read_metadata)
        self.reader = reader.start()
        self.addCleanup(reader.stop)

    def read_metadata(self, paths):
        return {str(Path(path).resolve()).casefold(): copy.deepcopy(self.metadata) for path in paths}

    def prepare(self):
        return ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)

    def seed(self, target):
        source = self.data / "system" / "Snapmaker.json"
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b'{"name":"test OEM file"}\n')
        document = {"schema": "velvetos.universal_slicer.owned_data_seed.v1", "target": target,
                    "configuration": {"path": str(self.config_path), "sha256": ui._sha256(self.config_path)},
                    "oem_files": [{"path": str(source), "sha256": ui._sha256(source),
                                   "relative_path": "system/Snapmaker.json"}]}
        path = self.workspace / "seed.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_matching_release_uses_exact_file_reader_and_preserves_target_shape(self):
        for version in ("2.4.1", "2.4.2"):
            with self.subTest(version=version):
                self.target["version"] = version
                self.metadata = {"product_version": " " + version + " ", "file_version": version}
                selected = ui._target(self.target)
                self.assertEqual(selected["version"], version)
                self.assertEqual(selected["sha256"], ui._sha256(self.exe))
                self.assertEqual(set(selected), {"id", "brand", "path", "installation_root", "version", "sha256"})
                self.reader.assert_called_with([str(self.exe)])
        self.assertFalse((self.workspace / "ui-sessions").exists())

    def test_old_cached_version_with_new_hash_cannot_prepare_request_or_seed(self):
        self.target["version"] = "2.4.1"
        # Reproduce the old failure mode: a newly hashed executable is labelled
        # with the cached old version. Even a seed with those fields must refuse.
        stale_target = {"id": self.target["id"], "brand": "snapmaker", "path": str(self.exe),
                        "installation_root": str(self.installation), "version": "2.4.1", "sha256": ui._sha256(self.exe)}
        self.config["app"].pop("enable_model_station")
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        seed = self.seed(stale_target)
        before = {p: p.read_bytes() for p in (self.exe, self.config_path, seed)}
        with self.assertRaisesRegex(ui.WindowsUiError, "PE version differs"):
            self.prepare()
        with self.assertRaisesRegex(ui.WindowsUiError, "PE version differs"):
            ui.prepare_owned_data(self.target, self.workspace, seed)
        self.assertEqual(self.target["version"], "2.4.1")
        self.assertFalse((self.workspace / "gui-data").exists())
        self.assertFalse((self.workspace / "ui-sessions").exists())
        self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))

    def test_conflicting_missing_suffix_and_unproved_numeric_formats_refuse(self):
        cases = [
            {"product_version": "2.4.1", "file_version": "2.4.2"},
            {"product_version": "2.4.2", "file_version": "2.4.3"},
            {"product_version": "2.4.2"},
            {"product_version": "", "file_version": "2.4.2"},
            {"product_version": "2.4.2", "file_version": None},
            {"product_version": "2.4.2+build", "file_version": "2.4.2+build"},
            {"product_version": "2.4.2.0", "file_version": "2.4.2.0"},
            {"product_version": "2, 4, 2", "file_version": "2, 4, 2"},
            {"product_version": "02.04.02", "file_version": "02.04.02"},
        ]
        for metadata in cases:
            with self.subTest(metadata=metadata):
                self.metadata = metadata
                with self.assertRaisesRegex(ui.WindowsUiError, "PE version differs"):
                    self.prepare()

    def test_metadata_failure_is_not_a_fallback_to_cached_version(self):
        for failure in (OSError("PE inaccessible"), ValueError("invalid metadata"),
                        subprocess.TimeoutExpired("mock PE reader", 15)):
            with self.subTest(failure=type(failure).__name__):
                self.reader.side_effect = failure
                with self.assertRaisesRegex(ui.WindowsUiError, "PE version could not be read"):
                    self.prepare()
        self.assertFalse((self.workspace / "ui-sessions").exists())

    def test_executable_update_during_pe_read_cannot_bind_a_mixed_identity(self):
        def changed(paths):
            self.exe.write_bytes(b"new executable while metadata was read")
            return self.read_metadata(paths)
        self.reader.side_effect = changed
        with self.assertRaisesRegex(ui.WindowsUiError, "changed during its PE version read"):
            self.prepare()
        self.assertFalse((self.workspace / "ui-sessions").exists())

    def test_matching_metadata_does_not_relabel_or_accept_old_seed_hash(self):
        selected = ui._target(self.target)
        seed = self.seed(selected)
        self.exe.write_bytes(b"replacement executable with the same advertised version")
        with self.assertRaisesRegex(ui.WindowsUiError, "exact installation and version"):
            ui.prepare_owned_data(self.target, self.workspace, seed)
        self.assertFalse((self.workspace / "gui-data").exists())

    def test_other_brands_and_unknown_recipe_keep_their_existing_boundary(self):
        for name, identity, version in (("orca-slicer.exe", "orcaslicer-test", "2.5.2"),
                                        ("bambu-studio.exe", "bambu-studio-test", "02.09.02.62")):
            path = self.installation / name
            path.write_bytes(b"other brand fixture")
            target = {**self.target, "id": identity, "path": str(path), "version": version}
            self.assertEqual(ui._target(target)["version"], version)
        self.reader.assert_not_called()
        self.target["version"] = "2.4.3"
        with self.assertRaisesRegex(ui.WindowsUiError, "verified isolation recipe"):
            self.prepare()
        self.reader.assert_not_called()


@unittest.skipUnless(os.name == "nt", "Windows worker request validation; mocked PE resource only")
class SnapWorkerVersionBinding(unittest.TestCase):
    def test_exact_worker_validation_rejects_stale_and_conflicting_pe_versions(self):
        params = {"worker": str(ui._WORKER), "cases": [
            {"name": "old exact", "selected": "2.4.1", "product": "2.4.1", "file": "2.4.1", "failure": None},
            {"name": "current exact", "selected": "2.4.2", "product": "2.4.2", "file": "2.4.2", "failure": None},
            {"name": "surrounding whitespace", "selected": "2.4.2", "product": " 2.4.2 ", "file": "2.4.2", "failure": None},
            {"name": "stale label", "selected": "2.4.1", "product": "2.4.2", "file": "2.4.2", "failure": "EXECUTABLE_VERSION_CHANGED"},
            {"name": "conflicting fields", "selected": "2.4.2", "product": "2.4.2", "file": "2.4.1", "failure": "EXECUTABLE_VERSION_CHANGED"},
            {"name": "missing field", "selected": "2.4.2", "product": "2.4.2", "file": None, "failure": "EXECUTABLE_VERSION_CHANGED"},
            {"name": "unknown suffix", "selected": "2.4.2", "product": "2.4.2-beta", "file": "2.4.2-beta", "failure": "EXECUTABLE_VERSION_CHANGED"},
            {"name": "unproved build component", "selected": "2.4.2", "product": "2.4.2.0", "file": "2.4.2.0", "failure": "EXECUTABLE_VERSION_CHANGED"},
            {"name": "unmapped future release", "selected": "2.4.3", "product": "2.4.3", "file": "2.4.3", "failure": "SOURCE_MAP_VERSION_UNPROVEN"},
        ]}
        encoded = base64.b64encode(json.dumps(params).encode()).decode("ascii")
        script = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PARAMS__'))|ConvertFrom-Json
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($p.worker,[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker parse failure'}
foreach($name in @('Refuse','Assert-SnapmakerPeVersion','Validate-Request')){
 $definition=@($ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true))
 if($definition.Count -ne 1){throw ('Expected one function: '+$name)}
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
function Check-Contained {param($Value,$Root) return $Value}
function Digest {param($Value) return 'mock-pinned-hash'}
function Get-Item {param($LiteralPath) return [pscustomobject]@{VersionInfo=$script:Metadata}}
function Start-Process {throw 'No process may be launched by this contract'}
$Schema='velvetos.universal_slicer.windows_ui.v1';$IdleGateSeconds=120
$id='a'*32;$RequestPath='C:\Fixture\task\ui-sessions\'+$id+'\request.json';$AttemptRoot='C:\Fixture\task\ui-sessions\'+$id
$Request=[pscustomobject]@{schema=$Schema;attempt_id=$id;host=[Environment]::MachineName;action='snapshot';idle_seconds_required=120;
 max_nodes=300;max_depth=7;screenshot=$false;workspace='C:\Fixture\task';
 target=[pscustomobject]@{brand='snapmaker';path='C:\Fixture\installed\snapmaker-orca.exe';installation_root='C:\Fixture\installed';sha256='mock-pinned-hash';version='2.4.2'};
 binding=[pscustomobject]@{path='C:\Fixture\task\binding.json';sha256='mock-pinned-hash'}}
$results=@()
foreach($case in $p.cases){
 $Request.target.version=$case.selected
 $script:Metadata=[pscustomobject]@{OriginalFilename='Snapmaker_Orca.exe';ProductName='Snapmaker Orca';ProductVersion=$case.product;FileVersion=$case.file}
 $failure=$null
 try{Validate-Request $Request}catch{$failure=$_.Exception.Message}
 $results+=@{name=$case.name;failure=$failure;selected_after=$Request.target.version}
}
ConvertTo-Json -InputObject @($results) -Depth 6 -Compress
""".replace("__PARAMS__", encoded)
        with tempfile.TemporaryDirectory(prefix="snap-worker-version-") as directory:
            path = Path(directory) / "validate.ps1"
            path.write_text(script, encoding="utf-8")
            run = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-File", str(path)],
                                 capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        results = json.loads(run.stdout)
        self.assertEqual(len(results), len(params["cases"]))
        for case, result in zip(params["cases"], results):
            with self.subTest(case=case["name"]):
                expected = "REFUSED_" + case["failure"] if case["failure"] else None
                self.assertEqual(result["failure"], expected)
                self.assertEqual(result["selected_after"], case["selected"])


if __name__ == "__main__":
    unittest.main()
