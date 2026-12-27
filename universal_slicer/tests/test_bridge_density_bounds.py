"""Exact target bridge-density bounds and readback contract."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_configure as m

class BridgeDensityBounds(unittest.TestCase):
    def test_exact_native_bounds(self):
        for name,version,limits in [("OrcaSlicer","2.5.2",(125,125)),("OrcaSlicer","2.5.4",(125,125)),("OrcaSlicer","2.5.5",(125,125)),("Snapmaker Orca","2.4.2",(120,100))]:
            target={"name":name,"version":version}
            for key,limit in zip(("bridge_density","internal_bridge_density"),limits):
                with self.subTest(name=name,key=key):
                    spec=m.normalize_changes({key:limit},target=target)[key]
                    self.assertTrue(m.setting_matches(f"{limit}%",spec))
                    self.assertFalse(m.setting_matches(f"{limit-1}%",spec))
                    for invalid in (9,limit+1):
                        with self.assertRaises(m.native.NativeCliError):
                            m.normalize_changes({key:invalid},target=target)
    def test_other_percent_and_unsupported_target(self):
        with self.assertRaises(m.native.NativeCliError):
            m.normalize_changes({"sparse_infill_density":101})
        for key in ("bridge_density","internal_bridge_density"):
            with self.assertRaises(m.native.NativeCliError):
                m.normalize_changes({key:100},target={"name":"Bambu Studio","version":"02.09.02.65"})
            self.assertEqual(m.CHANGE_PROPERTIES[key]["maximum"],125)

    def test_254_numeric_only(self):
        target = {"name": "OrcaSlicer", "version": "2.5.4"}
        spec = m.normalize_changes({"internal_bridge_flow": 0.9}, target=target)
        self.assertTrue(m.setting_matches("0.9", spec["internal_bridge_flow"]))
        for key, value in (("thick_internal_bridges", True), ("dont_filter_internal_bridges", "limited"),
                           ("internal_bridge_flow", 2.1)):
            with self.assertRaises(m.native.NativeCliError):
                m.normalize_changes({key: value}, target=target)
