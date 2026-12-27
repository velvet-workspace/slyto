import tempfile,json,unittest
from pathlib import Path
from universal_slicer.installed_process import read_installed
class InstalledProcessTests(unittest.TestCase):
    def test_saved_native_values_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"resources"/"profiles"/"Flashforge"/"process";root.mkdir(parents=True)
            (root/"a.json").write_text(json.dumps({"type":"process","name":"A","layer_height":"0.2","post_process":"bad","api_key":"secret"}))
            (root/"b.json").write_text(json.dumps({"type":"process","name":"B","layer_height":"0.3","wall_loops":"3"}))
            target={"name":"Flash Studio Desktop","version":"1.7.24","installation_root":tmp}
            result=read_installed(target)
            self.assertEqual(set(result["saved_values"]),{"layer_height","wall_loops"})
            self.assertEqual(result["scope"],"saved_system_process_presets")
            self.assertEqual(read_installed(target,"b.json")["saved_values"]["layer_height"],"0.3")
            with self.assertRaises(ValueError):read_installed(target,"../a.json")
            with self.assertRaises(ValueError):read_installed({**target,"version":"1.7.23"})

    def test_multi_vendor_exact_selectors_and_prusa_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"resources"/"profiles"
            for vendor,value in (("First","0.2"),("Second","0.3")):
                p=root/vendor/"process";p.mkdir(parents=True)
                (p/"same.json").write_text(json.dumps({"type":"process","layer_height":value,"wall_loops":"3","api_key":"never","post_process":"never"}))
            target={"name":"Snapmaker Orca","version":"2.4.3","installation_root":tmp}
            result=read_installed(target)
            self.assertEqual(set(result["saved_values"]),{"layer_height","wall_loops"})
            self.assertEqual(read_installed(target,"Second/process/same.json")["saved_values"]["layer_height"],"0.3")
            with self.assertRaises(ValueError):read_installed(target,"same.json")
            with self.assertRaises(ValueError):read_installed(target,"../First/process/same.json")
            (root/"prusa.ini").write_text("[print:sample]\nlayer_height=0.25\nperimeters=3\n[filament:sample]\nfilament_diameter=1.75\n")
            prusa={"name":"PrusaSlicer","version":"2.9.8","installation_root":tmp}
            result=read_installed(prusa,"prusa.ini#print:sample")
            self.assertEqual(result["saved_values"],{"layer_height":"0.25","perimeters":"3"})
            self.assertEqual(result["provenance"]["layer_height"]["path"],"prusa.ini")

class NestedProcessTests(unittest.TestCase):
    def test_nested_selector_and_stable_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/"resources"/"profiles"/"Flashforge"/"process"
            nested=base/"A"
            nested.mkdir(parents=True)
            (base/"b.json").write_text(json.dumps({"type":"process","layer_height":"0.2"}))
            (nested/"b.json").write_text(json.dumps({"type":"process","layer_height":"0.3","bridge_angle":"45","api_key":"private","settings_id":"ignored"}))
            target={"name":"Flash Studio Desktop","version":"1.7.25","installation_root":tmp}
            result=read_installed(target)
            selector="Flashforge/process/A/b.json"
            self.assertEqual(result["profiles"],["b.json",selector])
            self.assertEqual(result["saved_values"],{"layer_height":"0.2","bridge_angle":"45"})
            self.assertEqual(result["provenance"]["bridge_angle"]["profile"],selector)
            self.assertEqual(read_installed(target,selector)["saved_values"]["layer_height"],"0.3")
