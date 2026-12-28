"""Exercise stateful HTTP with the real MCP session manager and identical clients."""
import gc
import json
import weakref
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient

from universal_slicer.server import serve_http
from universal_slicer.service import Service


class HTTPIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Service(tmp.name)
        self.root.inventory = {"installations": [
            {"id": name, "name": name, "path": name, "version": "1.0"}
            for name in ("first", "second")
        ]}

    def test_session_state_is_private_workspace_and_lock_are_shared(self):
        a = self.root.new_session()
        a.selected = "first"
        a.current = {"path": "example"}
        a.revision += 1
        a.profiles["first"] = {"native_config": "example"}
        a.gui_sessions["first"] = "binding"
        b = a.new_session()
        self.assertIsNone(b.selected)
        self.assertIsNone(b.current)
        self.assertEqual(b.revision, 0)
        self.assertFalse(b.profiles)
        self.assertFalse(b.gui_sessions)
        self.assertEqual(vars(self.root).keys(), vars(b).keys())
        self.assertIsNot(a.receipt_issues, b.receipt_issues)
        a.inventory["installations"].clear()
        self.assertEqual(len(b.inventory["installations"]), 2)
        self.assertIs(a.lock, b.lock)
        with a.lock:
            self.assertTrue(b.lock.acquire(blocking=False))
            b.lock.release()
        self.assertNotEqual(a.session_id, b.session_id)
        self.assertIs(a.receipts, b.receipts)
        a.refresh_receipts()
        self.assertIs(a.receipts, b.receipts)

    def test_independent_selection_and_receipts(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), patch("uvicorn.run") as run:
                clients = []
                create = self.root.new_session

                def track():
                    client = create()
                    clients.append(weakref.ref(client))
                    return client

                self.root.new_session = track
                serve_http(self.root, 13633, legacy)
                with TestClient(run.call_args.args[0], base_url="http://127.0.0.1:13633") as http:
                    basic = {"Accept": "application/json, text/event-stream"}

                    def post(headers, method, params, notify=False):
                        data = {"jsonrpc": "2.0", "method": method, "params": params}
                        if not notify:
                            data["id"] = 1
                        response = http.post("/mcp", headers=headers, json=data)
                        response.raise_for_status()
                        return response

                    def connect():
                        result = post(basic, "initialize", {
                            "protocolVersion": "2025-03-26", "capabilities": {},
                            "clientInfo": {"name": "same-relay", "version": "1"},
                        })
                        headers = {**basic, "Mcp-Session-Id": result.headers["mcp-session-id"]}
                        post(headers, "notifications/initialized", {}, True)
                        return headers

                    def select(headers, target):
                        args = {"slicer_id": target}
                        call = {"name": "slicer_select", "arguments": args} if legacy else {
                            "name": "write", "arguments": {"operation": "slicer_select", "arguments": args}}
                        response = post(headers, "tools/call", call).json()["result"]
                        value = json.loads(response["content"][0]["text"])
                        self.assertEqual(value["status"], "ok", value)
                        probe = {"name": "slicer_instances", "arguments": {}} if legacy else {
                            "name": "read", "arguments": {"operation": "slicer_instances", "arguments": {}}}
                        with patch("universal_slicer.service.instances", return_value=[]):
                            reply = post(headers, "tools/call", probe).json()["result"]
                        result = json.loads(reply["content"][0]["text"])
                        receipt = json.loads(Path(result["receipt_path"]).read_text(encoding="utf-8"))
                        self.assertEqual(receipt["slicer_id"], target)
                        return value["previous"], receipt["session_id"]

                    a, b = connect(), connect()
                    previous, first_id = select(a, "first")
                    self.assertIsNone(previous)
                    previous, second_id = select(b, "second")
                    self.assertIsNone(previous)
                    self.assertNotEqual(first_id, second_id)
                    self.assertEqual(select(a, "first"), ("first", first_id))
                    http.delete("/mcp", headers=a).raise_for_status()
                    self.assertEqual(select(b, "second"), ("second", second_id))
                    self.assertIsNone(select(connect(), "first")[0])
                    self.assertIsNone(self.root.selected)
                    gc.collect()
                    self.assertIsNone(clients[0]())
                    self.assertIsNotNone(clients[1]())
                del self.root.new_session

    def test_pooled_http_cannot_reuse_a_previous_selection(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), patch("uvicorn.run") as run:
                serve_http(self.root, 13633, legacy, shared_http=True)
                with TestClient(run.call_args.args[0], base_url="http://127.0.0.1:13633") as http:
                    headers = {"Accept": "application/json, text/event-stream"}

                    def send(method, params, notify=False):
                        data = {"jsonrpc": "2.0", "method": method, "params": params}
                        if not notify:
                            data["id"] = 1
                        response = http.post("/mcp", headers=headers, json=data)
                        response.raise_for_status()
                        return response

                    hello = send("initialize", {
                        "protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "relay", "version": "1"},
                    })
                    headers["Mcp-Session-Id"] = hello.headers["mcp-session-id"]
                    send("notifications/initialized", {}, True)

                    def call(group, operation, **args):
                        if legacy:
                            params = {"name": operation, "arguments": args}
                        else:
                            params = {"name": group, "arguments": {"operation": operation, "arguments": args}}
                        reply = send("tools/call", params).json()["result"]
                        return json.loads(reply["content"][0]["text"])

                    sessions = set()
                    for name in ("first", "second"):
                        result = call("write", "slicer_select", slicer_id=name)
                        self.assertIsNone(result["previous"])
                        fields = {"selected_profile": {"machine_name": name}}
                        with patch.object(Service, "_load_profile", return_value=fields) as probe:
                            missing = call("write", "slicer_profile_select", profile="unused.json")
                            self.assertEqual(missing["status"], "error", missing)
                            self.assertIn("exact installation", missing["error"])
                            self.assertIn("slicer_id", missing["error"])
                            probe.assert_not_called()
                            value = call("write", "slicer_profile_select", slicer_id=name, profile="test.json")
                            self.assertEqual(value["profile"], fields["selected_profile"])
                            probe.assert_called_once()
                            receipt = json.loads(Path(value["receipt_path"]).read_text(encoding="utf-8"))
                            self.assertEqual(receipt["slicer_id"], name)
                            sessions.add(receipt["session_id"])
                    self.assertEqual(len(sessions), 2)
                    self.assertIsNone(self.root.selected)
