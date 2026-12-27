"""Regression checks for the late December stable slicer updates."""
import json
from pathlib import Path
import tempfile
import unittest

from universal_slicer.installed_process import read_installed
from universal_slicer.native_configure import CHANGE_PROPERTIES, normalize_changes
from universal_slicer.source_settings import query_settings


class StableUpdates(unittest.TestCase):
    def test_orca_255_exact_targets_and_catalog(self):
        target = {"name": "OrcaSlicer", "version": "2.5.5", "family": "orca"}
        changes = {"internal_bridge_flow": 0.89, "bridge_density": 114,
                   "internal_bridge_density": 113, "seam_gap": 14,
                   "thick_internal_bridges": False, "dont_filter_internal_bridges": "limited",
                   "wipe_speed": 66, "ensure_vertical_shell_thickness": "ensure_critical_only"}
        page = query_settings(target, {"keys": list(changes)})
        self.assertEqual(page["missing_keys"], [])
        self.assertEqual(page["git_blob"], "a114bf9ffd7d367eb8921cfe12c53ab876101dd3")
        self.assertEqual(set(normalize_changes(changes, target=target)), set(changes))
        for key in changes:
            entries = CHANGE_PROPERTIES[key]["x-native-targets"]
            self.assertTrue(any(t["name"] == "OrcaSlicer" and t["version"] == "2.5.5"
                                for t in entries), key)
            with self.assertRaises(ValueError):
                normalize_changes({key: changes[key]}, target=dict(target, version="unknown"))

    def test_flash_726_exact_selector(self):
        with tempfile.TemporaryDirectory() as root:
            file = Path(root) / "resources/profiles/Flashforge/process/fast.json"
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps({"type": "process", "wall_loops": "4"}))
            target = {"name": "Flash Studio Desktop", "version": "1.7.26", "installation_root": root}
            self.assertEqual(read_installed(target, "fast.json")["saved_values"], {"wall_loops": "4"})
            with self.assertRaises(ValueError):
                read_installed(dict(target, version="unknown"))
