"""Focused new-tool dispatch/evidence contracts; all native actions are mocked."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import service as module


class ExtraServiceContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = module.Service(str(self.root))
        self.target = {"id": "fixture-orca", "name": "OrcaSlicer", "version": "2.5.2", "family": "orca", "path": "not-executed.exe"}
        self.service.inventory = {"installations": [self.target]}
        self.service.selected = self.target["id"]
        self.service.current = {"path": "prior.3mf", "slicer_id": self.target["id"], "revision": 1, "sha256": "old"}

    def test_gui_worker_hash_keeps_its_own_path_after_mcp_recording(self):
        raw = self.root / "worker.json"
        raw.write_text('{"status":"verified"}')
        original = raw.read_bytes()
        response = {"status": "verified", "receipt_path": str(raw), "receipt_sha256": module.digest(raw)}
        with patch.object(module, "snapshot_owned", return_value=response):
            result = self.service.call("slicer_gui_snapshot", {"binding": "owned.json"})
        self.assertEqual(result["ui_receipt_path"], str(raw))
        self.assertEqual(result["ui_receipt_sha256"], module.digest(raw))
        self.assertNotEqual(result["receipt_path"], str(raw))
        self.assertNotIn("receipt_sha256", result)
        self.assertEqual(raw.read_bytes(), original)
        saved = json.loads(Path(result["receipt_path"]).read_text())
        self.assertEqual(saved["result"]["ui_receipt_path"], str(raw))

    def test_unverified_face_does_not_advance_current_project(self):
        prior = copy.deepcopy(self.service.current)
        with patch.object(module, "place_on_face_copy", return_value={"status": "effect_unverified", "requested_effects_verified": False}):
            result = self.service.call("project_place_on_face_copy", {"source": "source.3mf", "output": "new.3mf", "mode": "normal", "vector": [1, 0, 0]})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertEqual(self.service.current, prior)
        self.assertFalse(self.service.receipts[-1]["success"])

    def test_verified_preview_does_not_replace_working_project(self):
        prior = copy.deepcopy(self.service.current)
        with patch.object(module, "render_preview", return_value={"status": "verified", "artifact": {"path": "preview.png"}}):
            self.service.call("project_render_preview", {"source": "source.3mf", "output": "new.png"})
        self.assertEqual(self.service.current, prior)
        self.assertTrue(self.service.receipts[-1]["success"])


if __name__ == "__main__":
    unittest.main()
