"""Live transport regressions with a mocked Orca host, never native support proof.

The real adapter exchanges files in a temporary directory. No application,
desktop, network, or printer is accessed; the small 3MF is a test fixture.
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import live_bridge as bridge


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8"))


def read_json(path):
    return json.loads(Path(path).read_bytes())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class _DeferredWindow:
    """close() deliberately leaves queued callbacks possible, as CallAfter does."""

    def __init__(self):
        self.close_requested = False
        self.messages = []

    def is_open(self):
        return True

    def close(self):
        self.close_requested = True

    def post(self, value):
        self.messages.append(value)


class _LiveFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="live-control-contract-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / "task"
        self.data = self.workspace / "isolated-data"
        package = self.data / "orca_plugins" / "test-package"
        package.mkdir(parents=True)
        plugin_path = package / bridge.PLUGIN.name
        plugin_path.write_bytes(bridge.PLUGIN.read_bytes())

        self.window = _DeferredWindow()
        orca = ModuleType("orca")
        orca.script = SimpleNamespace(ScriptPluginCapabilityBase=object)
        orca.base = object
        orca.plugin = lambda cls: cls
        orca.register_capability = Mock()
        orca.ExecutionResult = SimpleNamespace(success=Mock(), failure=Mock())
        orca.PluginResult = SimpleNamespace(RecoverableError="recoverable")
        orca.host = SimpleNamespace(ui=SimpleNamespace(create_window=Mock(return_value=self.window)))
        self.orca = orca
        spec = importlib.util.spec_from_file_location("test_owned_orca_control", plugin_path)
        self.plugin_module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"orca": orca, "numpy": None}):
            spec.loader.exec_module(self.plugin_module)
        self.control = self.plugin_module.VelvetUniversalControl()
        self.loop = asyncio.new_event_loop()
        self.worker = self.loop.create_task(self.control.execute())
        self.addCleanup(self.close_worker)
        self.pump_worker()
        self.control.dispatch = Mock(return_value={"mock_host": True})

    def pump_worker(self):
        self.loop.run_until_complete(asyncio.sleep(0))

    def close_worker(self):
        self.control.on_close()
        if not self.worker.done():
            self.loop.run_until_complete(self.worker)
        self.loop.close()

    def native_presets(self):
        """Small native host substitute; checks transport/threading, not support."""
        self.native_calls = []
        self.ignore_native_changes = False
        self.fail_native_commit = False
        self.stop_during_staging = False
        self.reorder_native_keys = False
        self.presets = {}
        collections, editors = {}, {}
        for category, attribute in (("process", "prints"), ("printer", "printers"), ("filament", "filaments")):
            values = {"wall_loops": "2", "layer_height": "0.2", "filament_flow_ratio": "1"}
            preset = SimpleNamespace(name="Fixture " + category, is_dirty=False, values=values,
                                     config_value=values.get)
            self.presets[category] = preset
            collections[attribute] = SimpleNamespace(edited_preset=lambda p=preset: p,
                                                     selected_preset_name=lambda p=preset: p.name)
            def begin(*args, category=category, preset=preset):
                self.assertIs(asyncio.current_task(), self.control.worker_task,
                              "Native transaction must run on Orca's invocation, not the UI poll")
                self.native_calls.append(("begin", category, args))
                old_name = preset.name
                slot = args[0] if category == "filament" else -1
                name = args[1] if category == "filament" else args[0]
                if name:
                    preset.name = name
                staged = {}
                def commit():
                    self.native_calls.append(("commit", category, dict(staged)))
                    if self.fail_native_commit:
                        raise ValueError("Native validation rejected the batch")
                    if not self.ignore_native_changes:
                        preset.values.update(staged)
                        preset.is_dirty = True
                    return SimpleNamespace(category=category, target_name=preset.name,
                        selection_changed=old_name != preset.name, slot_number=slot,
                        slot_assignment_changed=False, shared_slots=[1, 2] if category == "filament" else [],
                        keys=list(reversed(staged)) if self.reorder_native_keys else list(staged), dirty=preset.is_dirty)
                def stage(key, value):
                    staged[key] = value
                    if self.stop_during_staging:
                        self.control.on_close()
                return SimpleNamespace(set=stage, commit=commit)
            editors[category] = SimpleNamespace(begin_update=begin)
        bundle = SimpleNamespace(**collections, current_filament_presets=lambda: [self.presets["filament"]] * 2)
        self.orca.host.preset_bundle = lambda: bundle
        self.orca.host.preset = SimpleNamespace(**editors)

    def preset_arguments(self, **updates):
        return {"category": "process", "preset_name": "", "slot_number": None,
                "changes": {"wall_loops": "3"}, **updates}

    def request(self, operation="state", arguments=None, **overrides):
        identity = uuid.uuid4().hex
        value = {"protocol": bridge.PROTOCOL, "request_id": identity,
                 "operation": operation, "arguments": {} if arguments is None else arguments,
                 "expected_pid": os.getpid(), "panel_epoch": self.control.panel_epoch, **overrides}
        path = self.control.io_root / "requests" / (identity + ".json")
        write_json(path, value)
        return path, self.control.io_root / "responses" / path.name

    def poll(self):
        self.control.on_message({"command": "poll"})


class LivePluginContractTests(_LiveFixture):
    def test_stale_epoch_or_process_is_rejected_before_dispatch(self):
        for changed in ({"panel_epoch": "0" * 32}, {"expected_pid": os.getpid() + 1}):
            with self.subTest(changed=changed):
                request, response_path = self.request(**changed)
                self.poll()
                response = read_json(response_path)
                self.assertEqual(response["status"], "error")
                self.assertIn("Stale request", response["error"])
                self.assertEqual(response["request_sha256"], sha(request))
                self.control.dispatch.assert_not_called()
                before = response_path.read_bytes()
                self.poll()
                self.assertEqual(response_path.read_bytes(), before)

    def test_queued_poll_after_stop_does_not_dispatch(self):
        _, response_path = self.request()
        self.control.on_message({"command": "stop"})
        self.assertTrue(self.window.close_requested)
        self.assertTrue(self.window.is_open(), "The close is still deferred in this fixture")
        self.poll()
        self.control.dispatch.assert_not_called()
        self.assertFalse(response_path.exists())
        self.assertFalse(read_json(self.control.io_root / "hello.json")["panel_running"])

    def test_unload_marks_panel_offline_without_a_window_close_callback(self):
        _, response_path = self.request()
        self.assertIsNone(self.control.on_unload())
        self.poll()
        self.control.dispatch.assert_not_called()
        self.assertFalse(response_path.exists())
        self.assertFalse(read_json(self.control.io_root / "hello.json")["panel_running"])

    def assert_terminal_serialization_failure(self, value):
        request, response_path = self.request()
        self.control.dispatch.return_value = value
        self.poll()
        response = read_json(response_path)
        self.assertEqual(response["status"], "error")
        self.assertTrue(response["error"])
        self.assertEqual(response["operation"], "state")
        self.assertEqual(response["request_sha256"], sha(request))
        self.assertNotIn("result", response)
        self.assertLess(response_path.stat().st_size, 4000)
        recorded = response_path.read_bytes()
        self.poll()
        self.control.dispatch.assert_called_once()
        self.assertEqual(response_path.read_bytes(), recorded)

    def test_oversized_response_becomes_one_terminal_error(self):
        self.assert_terminal_serialization_failure({"large": "x" * 8_000_001})

    def test_nan_response_becomes_one_terminal_error(self):
        self.assert_terminal_serialization_failure({"nonfinite": float("nan")})

    def test_response_encoding_is_exact_utf8_without_windows_newline_translation(self):
        path = self.control.io_root / "encoding.json"
        value = {"label": "בדיקת עותק", "rows": [1, 2]}
        self.plugin_module._control_write(path, value)
        expected = (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        self.assertEqual(path.read_bytes(), expected)


class LiveResultContractTests(_LiveFixture):
    def setUp(self):
        super().setUp()
        installation = self.root / "original-installation"
        installation.mkdir()
        executable = installation / "orca-slicer.exe"
        executable.write_bytes(b"Test executable identity; never executed")
        self.target = {"id": "orcaslicer-test", "name": "Orca test fixture", "version": "2.5.2",
                       "family": "orca", "path": str(executable), "installation_root": str(installation)}
        settings = {"app": {key: False for key in ("single_instance", "associate_3mf", "associate_stl",
            "associate_step", "associate_gcode", "sync_system_preset", "sync_user_preset")}}
        write_json(self.data / "OrcaSlicer.conf", settings)
        launch = bridge.windows_ui.prepare_request(self.target, self.workspace, "launch", data_directory=self.data)
        launch_path = self.workspace / "ui-sessions" / launch["attempt_id"] / "request.json"
        write_json(launch_path, launch)
        selected = launch["target"]
        self.binding = {"schema": bridge.windows_ui.SCHEMA, "attempt_id": launch["attempt_id"],
            "target_id": selected["id"], "pid": os.getpid(), "start_time_utc_ticks": 638000000000000000,
            "session": 1, "executable_path": selected["path"], "executable_sha256": selected["sha256"],
            "data_directory": str(self.data), "input": None, "launch_request_sha256": sha(launch_path)}
        self.binding_path = launch_path.with_name("binding.json")
        write_json(self.binding_path, self.binding)
        process = {"pid": self.binding["pid"], "path": selected["path"], "session": 1,
                   "start_time_utc_ticks": self.binding["start_time_utc_ticks"]}
        process_patch = patch.object(bridge, "_process", return_value=process)
        self.process_probe = process_patch.start()
        self.addCleanup(process_patch.stop)

    def prepare_export_response(self):
        self.output = self.workspace / "copies" / "requested.3mf"
        pending = bridge.submit_live(self.target, self.workspace, self.binding_path, "export_copy", {},
                                     output=self.output, timeout=0)
        self.receipt_path = Path(pending["request_receipt"])
        receipt = read_json(self.receipt_path)
        artifact = self.control.io_root / "outputs" / (receipt["request_id"] + ".3mf")
        with zipfile.ZipFile(artifact, "w") as archive:
            archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="r1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/model.model"/>'
                '</Relationships>')
            archive.writestr("3D/model.model", '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                '<resources><object id="1" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/>'
                '<vertex x="20" y="0" z="0"/><vertex x="0" y="30" z="0"/><vertex x="0" y="0" z="10"/>'
                '</vertices><triangles><triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="1" v3="3"/>'
                '<triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/></triangles></mesh></object>'
                '</resources><build><item objectid="1"/></build></model>')
        self.control.dispatch.return_value = {"artifact": {"path": str(artifact), "sha256": sha(artifact)},
                                              "project_identity_and_dirty_state_preserved": True}
        self.poll()
        self.control.dispatch.assert_called_once()
        return receipt, artifact

    def read_result(self):
        return bridge.read_live_result(self.target, self.workspace, self.receipt_path)

    def test_same_hash_copy_resumes_after_receipt_update_was_lost(self):
        _, artifact = self.prepare_export_response()
        with patch.object(bridge, "_write", side_effect=OSError("Simulated lost receipt update")):
            with self.assertRaisesRegex(OSError, "lost receipt"):
                self.read_result()
        self.assertEqual(self.output.read_bytes(), artifact.read_bytes())
        self.assertNotIn("published_artifact", read_json(self.receipt_path))
        self.process_probe.side_effect = AssertionError("Historical reads must not require a live process")
        result = self.read_result()
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["artifact"]["geometry"]["dimensions_mm"], [20, 30, 10])
        self.assertEqual(read_json(self.receipt_path)["published_artifact"]["sha256"], sha(artifact))
        self.control.dispatch.assert_called_once()

    def test_resume_cannot_redirect_export_outside_the_original_workspace(self):
        receipt, _ = self.prepare_export_response()
        outside = self.root / "outside-task.3mf"
        receipt["output"] = str(outside)
        write_json(self.receipt_path, receipt)
        with self.assertRaises(ValueError):
            self.read_result()
        self.assertFalse(outside.exists())
        self.control.dispatch.assert_called_once()

    def test_resume_rejects_changed_request_or_binding_bytes(self):
        receipt, _ = self.prepare_export_response()
        for path in (Path(receipt["request"]["path"]), self.binding_path):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                try:
                    with self.assertRaises(ValueError):
                        self.read_result()
                    self.assertFalse(self.output.exists())
                finally:
                    path.write_bytes(original)
        self.control.dispatch.assert_called_once()

    def test_native_preset_pending_result_resumes_without_repeating_transaction(self):
        self.native_presets()
        pending = bridge.configure_live(self.target, self.workspace, self.binding_path,
                                        "process", {"wall_loops": "3"}, timeout=0)
        self.assertEqual(pending["status"], "pending")
        self.receipt_path = Path(pending["request_receipt"])
        self.poll()
        self.assertFalse(self.native_calls)
        self.pump_worker()
        self.poll()
        for _ in range(2):
            result = self.read_result()
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["scope"], "active_gui_presets")
            self.assertEqual(result["data"]["after"]["values"], {"wall_loops": "3"})
            self.assertFalse(result["readback"]["preset_file_saved"])
        self.assertEqual([call[0] for call in self.native_calls], ["begin", "commit"])

    def test_native_preset_result_cannot_use_success_flags_with_wrong_values(self):
        self.native_presets()
        pending = bridge.configure_live(self.target, self.workspace, self.binding_path,
                                        "process", {"wall_loops": "3"}, timeout=0)
        self.receipt_path = Path(pending["request_receipt"])
        self.poll()
        self.pump_worker()
        self.poll()
        response_path = Path(read_json(self.receipt_path)["response_path"])
        response = read_json(response_path)
        response["result"]["after"]["values"]["wall_loops"] = "2"
        write_json(response_path, response)
        with self.assertRaisesRegex(ValueError, "exact requested values"):
            self.read_result()


class LivePresetContractTests(_LiveFixture):
    def setUp(self):
        super().setUp()
        self.native_presets()

    def complete_request(self, arguments=None):
        request, response = self.request("configure_preset", arguments or self.preset_arguments())
        self.poll()
        self.assertFalse(response.exists())
        self.pump_worker()
        self.poll()
        return request, read_json(response)

    def test_ui_callback_only_enqueues_and_native_worker_commits_then_ui_reads(self):
        _, response = self.complete_request()
        self.assertEqual(response["status"], "verified")
        self.assertEqual(response["result"]["before"]["values"], {"wall_loops": "2"})
        self.assertEqual(response["result"]["after"]["values"], {"wall_loops": "3"})
        self.assertTrue(response["result"]["native_effect_verified"])
        self.control.dispatch.assert_not_called()

    def test_ignored_native_setting_fails_actual_current_preset_readback(self):
        self.ignore_native_changes = True
        _, response = self.complete_request()
        self.assertEqual(response["status"], "effect_unverified")
        self.assertFalse(response["result"]["checks"]["values_match"])

    def test_already_matching_values_are_verified_without_claiming_a_change(self):
        self.presets["process"].values["wall_loops"] = "3"
        _, response = self.complete_request()
        self.assertEqual(response["status"], "verified")
        self.assertEqual(response["result"]["changed_keys"], [])
        self.assertEqual(response["result"]["unchanged_keys"], ["wall_loops"])
        self.assertTrue(response["result"]["same_preset_before_after"])

    def test_native_key_order_does_not_change_json_object_semantics(self):
        self.reorder_native_keys = True
        changes = {"wall_loops": "3", "layer_height": "0.24"}
        _, response = self.complete_request(self.preset_arguments(changes=changes))
        self.assertEqual(response["result"]["transaction"]["keys"], ["layer_height", "wall_loops"])
        self.assertEqual(response["result"]["after"]["values"], changes)
        self.assertTrue(response["result"]["checks"]["committed_keys_match"])
        self.assertEqual(response["status"], "verified")

    def test_current_target_changed_after_commit_is_not_reported_verified(self):
        _, response_path = self.request("configure_preset", self.preset_arguments())
        self.poll()
        self.pump_worker()
        self.presets["process"].name = "User-selected another preset"
        self.poll()
        response = read_json(response_path)
        self.assertEqual(response["status"], "effect_unverified")
        self.assertFalse(response["result"]["checks"]["target_matches"])

    def test_filament_slot_and_shared_preset_are_preserved_in_result(self):
        _, response = self.complete_request(self.preset_arguments(category="filament", slot_number=2,
                                                                 changes={"filament_flow_ratio": "0.98"}))
        self.assertEqual(response["status"], "verified")
        self.assertEqual(self.native_calls[0], ("begin", "filament", (2, "")))
        self.assertEqual(response["result"]["transaction"]["shared_slots"], [1, 2])
        self.assertEqual(response["result"]["after"]["shared_slots"], [1, 2])

    def test_native_commit_failure_retains_selection_side_effect_and_no_false_success(self):
        self.fail_native_commit = True
        _, response = self.complete_request(self.preset_arguments(preset_name="Explicit process"))
        self.assertEqual(response["status"], "error")
        self.assertEqual(response["native_phase"], "commit")
        self.assertTrue(response["selection_may_have_changed"])
        self.assertEqual(response["result"]["after"]["edited_name"], "Explicit process")
        self.assertEqual(response["result"]["after"]["values"], {"wall_loops": "2"})

    def test_stopping_queued_preset_does_not_commit_or_replay_it(self):
        _, response_path = self.request("configure_preset", self.preset_arguments())
        self.poll()
        self.control.on_close()
        self.pump_worker()
        self.poll()
        self.assertFalse(self.native_calls)
        response = read_json(response_path)
        self.assertEqual(response["status"], "error")
        self.assertTrue(response["native_action_may_have_completed"])

    def test_stop_between_staging_and_commit_never_applies_staged_values(self):
        self.stop_during_staging = True
        _, response_path = self.request("configure_preset", self.preset_arguments())
        self.poll()
        self.pump_worker()
        self.assertEqual([call[0] for call in self.native_calls], ["begin"])
        self.assertEqual(self.presets["process"].values["wall_loops"], "2")
        self.assertEqual(read_json(response_path)["status"], "error")

    def test_invalid_serialization_and_slot_contract_fail_before_native_transaction(self):
        for updates in ({"changes": {"wall_loops": 3}}, {"slot_number": 1},
                        {"category": "filament", "slot_number": True}, {"changes": {"access_code": "secret"}}):
            with self.subTest(updates=updates):
                _, response_path = self.request("configure_preset", self.preset_arguments(**updates))
                self.poll()
                self.assertEqual(read_json(response_path)["status"], "error")
                self.assertFalse(self.native_calls)


if __name__ == "__main__":
    unittest.main()
