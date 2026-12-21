"""Community-discovered percent settings, checked against exact native sources."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_configure as m

class CommunityPercentSettings(unittest.TestCase):
    def test_exact_targets_and_serialization(self):
        for name, version in [("OrcaSlicer", "2.5.2"), ("Snapmaker Orca", "2.4.2"), ("Bambu Studio", "02.09.02.65")]:
            target = {"name": name, "version": version}
            changes = m.normalize_changes({"seam_gap": 20, "wipe_speed": 60}, target=target)
            for key, value in [("seam_gap", "20%"), ("wipe_speed", "60%")]:
                self.assertEqual(changes[key]["serialized_value"], value)
                self.assertTrue(m.setting_matches(value, changes[key]))
                self.assertFalse(m.setting_matches(value[:-1], changes[key]))
    def test_invalid_values_and_targets(self):
        target = {"name": "OrcaSlicer", "version": "2.5.2"}
        for key, val in [("seam_gap", -1), ("seam_gap", 101), ("wipe_speed", 0), ("wipe_speed", 101)]:
            with self.assertRaises(m.native.NativeCliError):
                m.normalize_changes({key: val}, target=target)
        for wrong in (None, {"name": "OrcaSlicer", "version": "2.6.0"}):
            with self.assertRaises(m.native.NativeCliError):
                m.normalize_changes({"seam_gap": 20}, target=wrong)
        with self.assertRaises(m.native.NativeCliError):
            m.normalize_changes({"seam_gap": 20}, target=target, scope="object")
