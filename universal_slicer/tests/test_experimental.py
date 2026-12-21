import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from universal_slicer.experimental import Experimental, DEFINITIONS
from universal_slicer.service import Service

class ExperimentalContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.adapter = Experimental.__new__(Experimental)
        self.adapter.workspace = self.root
        self.adapter.identity = ("test",)
        self.adapter._binding = Mock(return_value=self.adapter.identity)
        self.adapter._call = Mock()

    def tearDown(self):
        self.temp.cleanup()

    def test_opt_in_only(self):
        service = Service(str(self.root))
        self.assertFalse(any(t["name"].startswith("orca_experimental_") for t in service.tools()))
        service.experimental = self.adapter
        self.assertTrue({t["name"] for t in DEFINITIONS} <= {t["name"] for t in service.tools()})

    def test_process_change_requires_readback(self):
        self.adapter._call.side_effect = [{}, {"items":[{"key":"wall_loops","value":"2"}]}]
        with self.assertRaisesRegex(ValueError,"readback mismatch"):
            self.adapter.run("orca_experimental_write",{"action":"settings_set","values":{"wall_loops":4}})

    def test_outside_workspace_rejected(self):
        with self.assertRaises(ValueError):
            self.adapter.run("orca_experimental_slice",{"output":str(self.root.parent/"outside.gcode")})
        self.adapter._call.assert_not_called()

    def test_missing_statistics_rejected_without_export(self):
        self.adapter._call.side_effect=[{},{"summary":{"time_s":60,"filament_g":0,"layers":5}}]
        with self.assertRaisesRegex(ValueError,"statistics"):
            self.adapter.run("orca_experimental_slice",{"output":str(self.root/"x.gcode")})
        self.assertEqual(self.adapter._call.call_count,2)

    def test_slice_has_native_statistics_and_hash(self):
        out=self.root/"x.gcode"
        def call(name,a):
            if name=="plate_slice_stats":
                return {"summary":{"time_s":60,"filament_g":1,"layers":5}}
            if name=="project_export":
                out.write_text("G1 X1 Y1")
            return {}
        self.adapter._call.side_effect=call
        result=self.adapter.run("orca_experimental_slice",{"output":str(out)})
        self.assertEqual(result["status"],"verified")
        self.assertFalse(result["printer_sent"])
        self.assertEqual(len(result["artifact"]["sha256"]),64)

    def test_session_changed_fails_before_dispatch(self):
        self.adapter._binding.return_value=("other",)
        with self.assertRaisesRegex(ValueError,"identity changed"):
            self.adapter.run("orca_experimental_read",{"action":"app_state"})
        self.adapter._call.assert_not_called()

    def test_official_list_preserves_native_pagination(self):
        self.adapter._call.return_value={"items":[{"key":"wall_loops","value":"4"}],"next_offset":1}
        result=self.adapter.run("orca_experimental_read",{"action":"settings_list","category":"process","limit":1})
        self.adapter._call.assert_called_once_with("settings_list",{"type":"process","offset":0,"limit":1})
        self.assertEqual(result["native"]["next_offset"],1)

    def test_plate_lock_requires_readback(self):
        self.adapter._call.side_effect=[{},{"items":[{"index":0,"locked":False}]}]
        with self.assertRaisesRegex(ValueError,"readback mismatch"):
            self.adapter.run("orca_experimental_write",{"action":"plate_lock","plate":0,"locked":True})

    def test_native_part_read_requires_exact_scope(self):
        self.adapter._call.return_value={"items":[{"key":"wall_loops","value":None,"effective":"4"}]}
        self.adapter.run("orca_experimental_read",{"action":"settings_get","target":"part","object":0,"part":0,"keys":["wall_loops"]})
        self.adapter._call.assert_called_once_with("settings_get",{"type":"process","target":"part","object":0,"part":0,"keys":["wall_loops"]})

    def test_native_scoped_write_and_provenance(self):
        self.adapter._call.side_effect=[{},{"items":[{"key":"wall_loops","value":"5","effective":"5","source":"part"}]}]
        r=self.adapter.run("orca_experimental_write",{"action":"settings_set","target":"part","object":0,"part":0,"values":{"wall_loops":"5"}})
        self.assertEqual(r["status"],"verified")
        self.assertEqual(self.adapter._call.call_args_list[0].args[1],{"type":"process","target":"part","object":0,"part":0,"values":{"wall_loops":"5"}})

    def test_native_scoped_write_rejects_wrong_provenance(self):
        self.adapter._call.side_effect=[{},{"items":[{"key":"wall_loops","value":"5","effective":"5","source":"global"}]}]
        with self.assertRaisesRegex(ValueError,"readback mismatch"):
            self.adapter.run("orca_experimental_write",{"action":"settings_set","target":"object","object":0,"values":{"wall_loops":"5"}})

    def test_native_scoped_reset_and_invalid_indices(self):
        with self.assertRaises(ValueError):
            self.adapter.run("orca_experimental_write",{"action":"settings_set","target":"part","object":0,"values":{"wall_loops":"5"}})
        self.adapter._call.assert_not_called()
        self.adapter._call.side_effect=[{},{"items":[{"key":"wall_loops","value":None,"effective":"4","source":"global"}]}]
        r=self.adapter.run("orca_experimental_write",{"action":"settings_set","target":"object","object":0,"values":{"wall_loops":None}})
        self.assertEqual(r["status"],"verified")

    def test_native_range_scope_and_provenance(self):
        scope={"target":"height_range","object":0,"min_z":5,"max_z":10}
        self.adapter._call.side_effect=[{},{"items":[{"key":"wall_loops","value":"5","effective":"5","source":"height_range"}]}]
        r=self.adapter.run("orca_experimental_write",{"action":"settings_set","values":{"wall_loops":"5"},**scope})
        self.assertEqual(r["status"],"verified")
        self.assertEqual(self.adapter._call.call_args_list[0].args[1],{"type":"process","values":{"wall_loops":"5"},**scope})

    def test_native_range_set_requires_exact_readback(self):
        ranges=[{"min_z":5,"max_z":10}]
        self.adapter._call.side_effect=[{},{"plates":[{"objects":[{"index":0,"layer_config_ranges":ranges}]}]}]
        r=self.adapter.run("orca_experimental_write",{"action":"object_set_height_ranges","object":0,"ranges":ranges})
        self.assertEqual(r["status"],"verified")
        self.assertEqual(self.adapter._call.call_args_list[0].args[1],{"object":0,"ranges":ranges})

    def test_native_range_set_rejects_overlaps(self):
        with self.assertRaises(ValueError):
            self.adapter.run("orca_experimental_write",{"action":"object_set_height_ranges","object":0,"ranges":[{"min_z":5,"max_z":10},{"min_z":9,"max_z":11}]})
        self.adapter._call.assert_not_called()
