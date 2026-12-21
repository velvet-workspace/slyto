"""Mocked live-service dispatch/coverage tests, never native support evidence."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import service as module
from universal_slicer.live_bridge import PRESET_CONFIGURATION_PROPERTIES


class LivePresetServiceContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="live-service-contract-")
        self.addCleanup(temporary.cleanup)
        self.workspace = Path(temporary.name)
        self.target = {"id": "fixture-orca", "name": "Never executed fixture", "version": "2.5.2",
                       "family": "orca", "path": str(self.workspace / "never-started.exe")}
        self.service = module.Service(str(self.workspace))
        self.service.inventory = {"installations": [self.target]}
        self.service.selected = self.target["id"]
        self.binding = str(self.workspace / "fake-owned-binding.json")
        self.service.gui_sessions[self.target["id"]] = self.binding
        self.service.current = {"path": "existing-saved-copy.3mf", "revision": 5, "native_reopen_verified": True}
        self.saved_state = copy.deepcopy(self.service.current)

    def capability(self):
        return next(row for row in self.service.catalog()["additional_capabilities"]
                    if row["name"] == "project_live_configure")

    def test_pending_native_prompt_is_retained_without_success_or_saved_state_change(self):
        payload = {"status": "pending", "method": "supported_native_plugin", "scope": "active_gui_presets",
                   "request_receipt": "retained-request.json", "operation": "configure_preset",
                   "message": "Resume this request without submitting another action."}
        with patch.object(module, "configure_live", return_value=copy.deepcopy(payload)) as configure:
            result = self.service.call("project_live_configure", {"category": "process", "changes": {"wall_loops": "3"}})
        configure.assert_called_once_with(self.target, self.workspace.resolve(), self.binding, "process", {"wall_loops": "3"},
                                          preset_name="", slot_number=None)
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["request_receipt"], "retained-request.json")
        receipt = json.loads(Path(result["receipt_path"]).read_text())
        self.assertFalse(receipt["success"])
        self.assertEqual(receipt["result"]["status"], "pending")
        self.assertEqual(receipt["scope"], "active_gui_presets")
        self.assertEqual(self.capability()["status"], "untested")
        self.assertEqual(self.capability()["evidence"], [])
        self.assertEqual(self.service.current, self.saved_state)

    def test_verified_native_readback_keeps_explicit_slot_target_values_and_mutation_schema(self):
        data = {"requested": {"category": "filament", "preset_name": "Explicit PLA", "slot_number": 2,
                              "changes": {"filament_flow_ratio": "0.98"}},
                "after": {"edited_name": "Explicit PLA", "slot_number": 2,
                          "values": {"filament_flow_ratio": "0.98"}, "shared_slots": [1, 2]},
                "native_effect_verified": True, "changed_keys": ["filament_flow_ratio"]}
        payload = {"status": "verified", "method": "supported_native_plugin", "scope": "active_gui_presets",
                   "request_receipt": "retained-request.json", "operation": "configure_preset", "data": data,
                   "readback": {"status": "verified", "preset_file_saved": False},
                   "limitations": ["Mocked adapter result; no native execution proof."]}
        with patch.object(module, "configure_live", return_value=copy.deepcopy(payload)) as configure:
            result = self.service.call("project_live_configure", data["requested"])
        configure.assert_called_once_with(self.target, self.workspace.resolve(), self.binding, "filament",
                                          {"filament_flow_ratio": "0.98"}, preset_name="Explicit PLA", slot_number=2)
        self.assertEqual(result["data"], data)
        self.assertFalse(result["readback"]["preset_file_saved"])
        receipt = json.loads(Path(result["receipt_path"]).read_text())
        self.assertTrue(receipt["success"])
        self.assertEqual(receipt["tool"], "project_live_configure")
        self.assertEqual(receipt["scope"], "active_gui_presets")
        self.assertEqual(self.service.current, self.saved_state)
        definition = next(tool for tool in self.service.tools() if tool["name"] == "project_live_configure")
        self.assertFalse(definition["annotations"]["readOnlyHint"])
        for key, schema in PRESET_CONFIGURATION_PROPERTIES.items():
            self.assertEqual(definition["inputSchema"]["properties"][key], schema)


if __name__ == "__main__":
    unittest.main()
