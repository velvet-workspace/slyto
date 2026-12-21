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
