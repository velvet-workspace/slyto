"""Exact Snap2.4.2 UIA selector contracts; function mocks only, no GUI input."""
from __future__ import annotations

import base64
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


WORKER = Path(__file__).resolve().parents[1] / "windows_ui_worker.ps1"


def observed_nodes():
    shared = {"process_id": 37160, "name": "Get Started", "native_handle": 0,
              "window_handle": 203142, "webview_root": 203124, "enabled": True,
              "offscreen": False, "parent_relation": "UIA_child"}
    link = {**shared, "index": 31, "parent": 25, "depth": 5, "automation_id": "StartBtn",
            "class_name": "NormalBtn swiper-button-next trans", "control_type": "ControlType.Hyperlink",
            "patterns": ["InvokePatternIdentifiers.Pattern", "ValuePatternIdentifiers.Pattern", "ScrollItemPatternIdentifiers.Pattern"]}
    text = {**shared, "index": 39, "parent": 31, "depth": 6, "automation_id": "", "class_name": "",
            "control_type": "ControlType.Text", "patterns": ["TextPatternIdentifiers.Pattern", "ScrollItemPatternIdentifiers.Pattern"]}
    return [link, text]


@unittest.skipUnless(os.name == "nt", "Windows PowerShell exact StartBtn selector contracts")
class SnapStartControlTests(unittest.TestCase):
    def select_cases(self, cases):
        params = {"worker": str(WORKER), "cases": cases}
        encoded = base64.b64encode(json.dumps(params).encode()).decode("ascii")
        script = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('__PARAMS__'))|ConvertFrom-Json
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile($p.worker,[ref]$tokens,[ref]$errors)
if($errors.Count -ne 0){throw 'Worker parse failure'}
foreach($name in @('Refuse','Caption','Snap-SetupControl')){
 $definition=@($ast.FindAll({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true))
 if($definition.Count -ne 1){throw ('Expected one function: '+$name)}
 . ([scriptblock]::Create($definition[0].Extent.Text))
}
$results=@()
foreach($case in $p.cases){
 $selected=$null;$failure=$null
 try{$selected=Snap-SetupControl @{nodes=$case.nodes} 203142 'get_started' ([string]$case.version)}catch{$failure=$_.Exception.Message}
 $results+=@{name=$case.name;selected=$selected;failure=$failure}
}
ConvertTo-Json -InputObject @($results) -Depth 10 -Compress
""".replace("__PARAMS__", encoded)
        with tempfile.TemporaryDirectory(prefix="snap-start-contract-") as temporary:
            path = Path(temporary) / "select.ps1"
            path.write_text(script, encoding="utf-8")
            result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-MTA", "-File", str(path)],
                capture_output=True, text=True, encoding="utf-8", timeout=20, check=True)
        return json.loads(result.stdout)

    def assert_refused(self, result):
        self.assertIsNone(result["selected"], result["name"])
        self.assertTrue((result["failure"] or "").startswith("REFUSED_SNAP_"), result)

    def test_actual_link_and_its_same_label_text_child_select_the_link(self):
        nodes = observed_nodes()
        results = self.select_cases([
            {"name": "actual UIA duplicate", "version": "2.4.2", "nodes": nodes},
            {"name": "only source-backed link", "version": "2.4.2", "nodes": nodes[:1]},
        ])
        for result in results:
            self.assertIsNone(result["failure"])
            self.assertEqual(result["selected"], nodes[0])

    def test_multiple_invokable_start_links_or_reused_indices_are_refused(self):
        link, text = observed_nodes()
        duplicate_link = {**copy.deepcopy(link), "index": 40}
        reused_index = {**copy.deepcopy(text), "index": link["index"]}
        results = self.select_cases([
            {"name": "two source IDs", "version": "2.4.2", "nodes": [link, duplicate_link]},
            {"name": "duplicate index", "version": "2.4.2", "nodes": [link, reused_index]},
        ])
        for result in results:
            self.assert_refused(result)

    def test_wrong_id_noninvokable_wrong_type_or_inactive_link_is_refused(self):
        cases = []
        for name, change in (
            ("wrong ID", {"automation_id": "OtherBtn"}),
            ("not invokable", {"patterns": ["ValuePatternIdentifiers.Pattern"]}),
            ("wrong control type", {"control_type": "ControlType.Button"}),
            ("disabled", {"enabled": False}),
            ("offscreen", {"offscreen": True}),
        ):
            nodes = observed_nodes()
            nodes[0].update(change)
            cases.append({"name": name, "version": "2.4.2", "nodes": nodes})
        for result in self.select_cases(cases):
            self.assert_refused(result)

    def test_unrelated_duplicate_or_additional_same_label_node_is_refused(self):
        cases = []
        for name, change in (
            ("unrelated parent", {"parent": 25}),
            ("different process", {"process_id": 99999}),
            ("different WebView", {"webview_root": 99999}),
            ("not direct UIA child", {"parent_relation": "verified_native_descendant"}),
            ("second invokable control", {"patterns": ["InvokePatternIdentifiers.Pattern"]}),
            ("not Text", {"control_type": "ControlType.Hyperlink"}),
        ):
            nodes = observed_nodes()
            nodes[1].update(change)
            cases.append({"name": name, "version": "2.4.2", "nodes": nodes})
        extra = observed_nodes()
        extra.append({**copy.deepcopy(extra[1]), "index": 40})
        cases.append({"name": "two text copies", "version": "2.4.2", "nodes": extra})
        for result in self.select_cases(cases):
            self.assert_refused(result)

    def test_old_version_and_default_behavior_are_unchanged(self):
        cases = []
        for version in ("2.4.1", ""):
            link, text = observed_nodes()
            link["automation_id"] = "legacy-no-StartBtn-requirement"
            cases.extend([
                {"name": f"old single {version}", "version": version, "nodes": [link]},
                {"name": f"old duplicate {version}", "version": version, "nodes": [link, text]},
            ])
        for result in self.select_cases(cases):
            if result["name"].startswith("old single"):
                self.assertIsNone(result["failure"])
                self.assertEqual(result["selected"]["index"], 31)
            else:
                self.assert_refused(result)
                self.assertEqual(result["failure"], "REFUSED_SNAP_SETUP_LABEL_NOT_UNIQUE")


if __name__ == "__main__":
    unittest.main()
