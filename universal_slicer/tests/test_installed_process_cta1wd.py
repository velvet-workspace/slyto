from universal_slicer import installed_process as module
import hashlib, json, tempfile, unittest
from pathlib import Path

class InstalledProcessTests(unittest.TestCase):
    def test_saved_native_values_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()/"resources"/"profiles"/"Flashforge"/"process";root.mkdir(parents=True)
            (root/"a.json").write_text(json.dumps({"type":"process","name":"A","layer_height":"0.2","post_process":"bad","api_key":"secret"}))
            (root/"b.json").write_text(json.dumps({"type":"process","name":"B","layer_height":"0.3","wall_loops":"3"}))
            target={"name":"Flash Studio Desktop","version":"1.7.24","installation_root":str(Path(tmp).resolve())}
            result=module.read_installed(target)
            self.assertEqual(set(result["saved_values"]),{"layer_height","wall_loops"})
            self.assertEqual(result["scope"],"saved_system_process_presets")
            self.assertEqual(module.read_installed(target,"b.json")["saved_values"]["layer_height"],"0.3")
            with self.assertRaises(ValueError):module.read_installed(target,"../a.json")
            with self.assertRaises(ValueError):module.read_installed({**target,"version":"1.7.23"})

    def test_multi_vendor_exact_selectors_and_prusa_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            install=Path(tmp).resolve()
            root=install/"resources"/"profiles"
            for vendor,value in (("First","0.2"),("Second","0.3")):
                p=root/vendor/"process";p.mkdir(parents=True)
                (p/"same.json").write_text(json.dumps({"type":"process","layer_height":value,"wall_loops":"3","api_key":"never","post_process":"never"}))
            target={"name":"Snapmaker Orca","version":"2.4.3","installation_root":str(install)}
            result=module.read_installed(target)
            self.assertEqual(set(result["saved_values"]),{"layer_height","wall_loops"})
            self.assertEqual(module.read_installed(target,"Second/process/same.json")["saved_values"]["layer_height"],"0.3")
            with self.assertRaises(ValueError):module.read_installed(target,"same.json")
            with self.assertRaises(ValueError):module.read_installed(target,"../First/process/same.json")
            (root/"prusa.ini").write_text("[print:sample]\nlayer_height=0.25\nperimeters=3\n[filament:sample]\nfilament_diameter=1.75\n")
            prusa={"name":"PrusaSlicer","version":"2.9.8","installation_root":str(install)}
            result=module.read_installed(prusa,"prusa.ini#print:sample")
            self.assertEqual(result["saved_values"],{"layer_height":"0.25","perimeters":"3"})
            self.assertEqual(Path(result["provenance"]["layer_height"]["path"]).as_posix(),"prusa.ini")

    def test_omit_nonfinite_scalar_and_list_keep_finite_neighbor_and_strict_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            install=Path(tmp).resolve()
            preset=install/"resources"/"profiles"/"Orca"/"process"
            preset.mkdir(parents=True)
            raw=(
                '{"type":"process","layer_height":0.2,"speed":1e999,"neg_speed":-1e999,'
                '"nan_speed":NaN,"speeds":[1.0,1e999],"mixed":[0,"fast",false,NaN],'
                '"zero_height":0,"zero_width":0.0,"spiral_mode":false,"notes":"keep",'
                '"finite_speeds":[0,1.5,-2],"empty_list":[]}'
            )
            path=preset/"draft.json"
            path.write_text(raw,encoding="utf-8")
            target={"name":"OrcaSlicer","version":"2.5.4","installation_root":str(install)}
            result=module.read_installed(target)
            saved=result["saved_values"]
            self.assertEqual(saved["layer_height"],0.2)
            self.assertNotIn("speed",saved)
            self.assertNotIn("neg_speed",saved)
            self.assertNotIn("nan_speed",saved)
            self.assertNotIn("speeds",saved)
            self.assertNotIn("mixed",saved)
            self.assertEqual(saved["zero_height"],0)
            self.assertEqual(saved["zero_width"],0.0)
            self.assertIs(saved["spiral_mode"],False)
            self.assertEqual(saved["notes"],"keep")
            self.assertEqual(saved["finite_speeds"],[0,1.5,-2])
            self.assertEqual(saved["empty_list"],[])
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(result["provenance"]["layer_height"],{
                "profile":"Orca/process/draft.json",
                "path":Path("Orca/process/draft.json").as_posix(),
                "sha256":digest,
            })
            self.assertNotIn("speed",result["provenance"])
            self.assertNotIn("speeds",result["provenance"])
            self.assertEqual(result["status"],"verified")
            self.assertEqual(result["method"],"installed_native_process_preset_read")
            self.assertEqual(result["scope"],"saved_system_process_presets")
            self.assertEqual(result["profiles"],["Orca/process/draft.json"])
            json.dumps(result,allow_nan=False)
            encoded=json.dumps(result,allow_nan=False)
            decoded=json.loads(encoded)
            self.assertEqual(decoded["saved_values"]["layer_height"],0.2)
            self.assertNotIn("speed",decoded["saved_values"])

    def test_finite_preset_output_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            install=Path(tmp).resolve()
            preset=install/"resources"/"profiles"/"Orca"/"process"
            preset.mkdir(parents=True)
            payload={"type":"process","name":"Fine","layer_height":0.2,"speed":60,"wall_loops":3,"spiral_mode":False,"notes":"ok","finite_speeds":[10,20]}
            path=preset/"fine.json"
            path.write_text(json.dumps(payload),encoding="utf-8")
            target={"name":"OrcaSlicer","version":"2.5.4","installation_root":str(install)}
            result=module.read_installed(target)
            self.assertEqual(result["saved_values"],{"layer_height":0.2,"speed":60,"wall_loops":3,"spiral_mode":False,"notes":"ok","finite_speeds":[10,20]})
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(result["provenance"]["speed"]["sha256"],digest)
            self.assertEqual(result["provenance"]["speed"]["profile"],"Orca/process/fine.json")
            self.assertEqual(result["provenance"]["layer_height"]["path"],Path("Orca/process/fine.json").as_posix())
            json.dumps(result,allow_nan=False)
