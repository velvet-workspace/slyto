"""Mocked Windows launch contracts; no app, UIA provider, or native slicer runs."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


WORKER = Path(__file__).resolve().parents[1] / "windows_ui_worker.ps1"


@unittest.skipUnless(os.name == "nt", "Windows process-scoped WebView2 environment contracts")
class SnapWebViewIsolationTests(unittest.TestCase):
    def run_mock_launch(self, *, brand="snapmaker", version="2.4.2", inherited=None,
                        fail=False, existing=False, diagnostic=False):
        with tempfile.TemporaryDirectory(prefix="snap-webview-contract-") as temporary:
            root = Path(temporary).resolve(strict=True)
            attempt = root / "attempt"
            attempt.mkdir()
            if existing:
                (attempt / "webview2").mkdir()
                (attempt / "webview2" / "untouched.txt").write_text("existing data", encoding="utf-8")
            params = {"worker": str(WORKER), "attempt": str(attempt), "brand": brand, "version": version,
                      "inherited": inherited, "fail": fail, "diagnostic": diagnostic}
            encoded = base64.b64encode(json.dumps(params).encode("utf-8")).decode("ascii")
            script = r"""
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PARAMS__'))|ConvertFrom-Json
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($p.worker,[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker parse failure'}
foreach($name in @('Refuse','Check-Contained','Write-Record','Start-OwnedSlicerProcess')){
 $definition=@($ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true))
 if($definition.Count -ne 1){throw ('Expected one function: '+$name)}
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
$Utf8=New-Object Text.UTF8Encoding($false)
$RequestSha256='mock-request-sha';$SourceSha256='mock-source-sha'
$script:Captured=$null;$script:Calls=0;$script:MockFail=[bool]$p.fail
function Start-Process {
 param($FilePath,$ArgumentList,$WorkingDirectory,[switch]$PassThru)
 $script:Calls++
 $script:Captured=@{file=$FilePath;arguments=$ArgumentList;working_directory=$WorkingDirectory;pass_thru=[bool]$PassThru;
  user_data=[Environment]::GetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER','Process');
  browser_arguments=[Environment]::GetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS','Process')}
 if($script:MockFail){throw 'MOCK_LAUNCH_FAILED'}
 return [pscustomobject]@{Id=424242}
}
$Request=[pscustomobject]@{target=[pscustomobject]@{id='fixture-id';brand=$p.brand;version=$p.version;path='C:\Fixture\never-executed.exe'};
 data_directory=$p.attempt;diagnostic_webview_accessibility=[bool]$p.diagnostic}
$oldData=[Environment]::GetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER','Process')
$oldArguments=[Environment]::GetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS','Process')
try{
 [Environment]::SetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER',$p.inherited,'Process')
 [Environment]::SetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS','--fixture-inherited-arguments','Process')
 $launch=$null;$failure=$null
 try{$launch=Start-OwnedSlicerProcess $Request '"--datadir" "fixture directory"' $p.attempt}catch{$failure=$_.Exception.Message}
 $receiptPath=Join-Path $p.attempt 'launch-environment.json';$receipt=$null
 if(Test-Path -LiteralPath $receiptPath){$receipt=Get-Content -LiteralPath $receiptPath -Raw|ConvertFrom-Json}
 $marker=Join-Path $p.attempt 'webview2\untouched.txt'
 $observed=@{calls=$script:Calls;captured=$script:Captured;failure=$failure;launch=$launch;receipt=$receipt;
  folder=(Join-Path $p.attempt 'webview2');folder_exists=(Test-Path -LiteralPath (Join-Path $p.attempt 'webview2'));
  original_marker_unchanged=((Test-Path -LiteralPath $marker) -and (Get-Content -LiteralPath $marker -Raw) -ceq 'existing data');
  restored_user_data=[Environment]::GetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER','Process');
  restored_browser_arguments=[Environment]::GetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS','Process')}
 $observed|ConvertTo-Json -Depth 12 -Compress
}finally{
 [Environment]::SetEnvironmentVariable('WEBVIEW2_USER_DATA_FOLDER',$oldData,'Process')
 [Environment]::SetEnvironmentVariable('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS',$oldArguments,'Process')
}
""".replace("__PARAMS__", encoded)
            script_path = root / "mock-launch.ps1"
            script_path.write_text(script, encoding="utf-8")
            process = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-File", str(script_path)],
                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
            return json.loads(process.stdout)

    def assert_isolated(self, observed):
        self.assertEqual(observed["calls"], 1)
        self.assertTrue(observed["folder_exists"])
        self.assertEqual(observed["captured"]["user_data"], observed["folder"])
        self.assertTrue(observed["captured"]["pass_thru"])
        receipt = observed["receipt"]
        self.assertEqual(receipt["status"], "prepared")
        self.assertEqual(receipt["target_version"], "2.4.2")
        self.assertEqual(receipt["request_sha256"], "mock-request-sha")
        self.assertEqual(receipt["source_sha256"], "mock-source-sha")
        isolation = receipt["launch_environment"]["webview_user_data_isolation"]
        self.assertEqual(isolation["directory"], observed["folder"])
        self.assertEqual(isolation["environment_scope"], "Process")
        self.assertFalse(isolation["native_execution_verified"])
        self.assertEqual(isolation["source_commit"], "e8f1aa06d6881c87083fcb79c674479dae22b6a7")
        self.assertEqual(observed["restored_browser_arguments"], "--fixture-inherited-arguments")

    def test_unset_environment_uses_fresh_folder_then_removes_override(self):
        observed = self.run_mock_launch()
        self.assertIsNone(observed["failure"])
        self.assert_isolated(observed)
        self.assertIsNone(observed["restored_user_data"])
        self.assertEqual(observed["launch"]["environment"], observed["receipt"]["launch_environment"])

    def test_inherited_environment_is_restored_after_success(self):
        inherited = r"C:\Fixture\Prior browser data with spaces"
        observed = self.run_mock_launch(inherited=inherited)
        self.assertIsNone(observed["failure"])
        self.assert_isolated(observed)
        self.assertEqual(observed["restored_user_data"], inherited)
        self.assertNotIn(inherited, json.dumps(observed["receipt"]))

    def test_environment_is_restored_when_launch_throws(self):
        for inherited in (None, r"C:\Fixture\Inherited on failure"):
            with self.subTest(inherited=inherited):
                observed = self.run_mock_launch(inherited=inherited, fail=True)
                self.assertEqual(observed["failure"], "MOCK_LAUNCH_FAILED")
                self.assert_isolated(observed)
                self.assertEqual(observed["restored_user_data"], inherited)
                self.assertIsNone(observed["launch"])

    def test_other_versions_and_brands_keep_existing_launch_environment(self):
        inherited = r"C:\Fixture\Existing environment"
        for brand, version in (("snapmaker", "2.4.1"), ("snapmaker", "2.4.3"),
                               ("orca", "2.5.2"), ("bambu", "02.09.02.62")):
            with self.subTest(brand=brand, version=version):
                observed = self.run_mock_launch(brand=brand, version=version, inherited=inherited)
                self.assertIsNone(observed["failure"])
                self.assertEqual(observed["calls"], 1)
                self.assertFalse(observed["folder_exists"])
                self.assertIsNone(observed["receipt"])
                self.assertEqual(observed["captured"]["user_data"], inherited)
                self.assertEqual(observed["restored_user_data"], inherited)
                self.assertEqual(observed["launch"]["environment"]["variables"], {})

    def test_existing_orca_diagnostic_arguments_and_restoration_are_preserved(self):
        inherited = r"C:\Fixture\Unaffected data"
        observed = self.run_mock_launch(brand="orca", version="2.5.2", inherited=inherited, diagnostic=True)
        self.assertIsNone(observed["failure"])
        self.assertFalse(observed["folder_exists"])
        self.assertIsNone(observed["receipt"])
        self.assertEqual(observed["captured"]["user_data"], inherited)
        self.assertEqual(observed["captured"]["browser_arguments"],
                         "--disable-features=HideCursorWhileTyping --force-renderer-accessibility")
        self.assertEqual(observed["restored_browser_arguments"], "--fixture-inherited-arguments")
        self.assertEqual(observed["restored_user_data"], inherited)

    def test_existing_browser_data_is_refused_before_any_launch(self):
        inherited = r"C:\Fixture\Prior data"
        observed = self.run_mock_launch(inherited=inherited, existing=True)
        self.assertEqual(observed["failure"], "REFUSED_WEBVIEW_DATA_DIRECTORY_ALREADY_EXISTS")
        self.assertEqual(observed["calls"], 0)
        self.assertTrue(observed["original_marker_unchanged"])
        self.assertIsNone(observed["receipt"])
        self.assertEqual(observed["restored_user_data"], inherited)
        self.assertEqual(observed["restored_browser_arguments"], "--fixture-inherited-arguments")


if __name__ == "__main__":
    unittest.main()
