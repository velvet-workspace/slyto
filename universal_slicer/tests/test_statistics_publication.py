import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from test_native_statistics_contracts import fixture, m


class StatisticsPublicationContract(unittest.TestCase):
    def run_case(self, mode, valid_gcode=True, version="2.5.2"):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.stl"
            source.write_bytes(b"source")
            exe = root / "fixture.exe"
            exe.write_bytes(b"not executable")
            config = root / "profile.json"
            config.write_text("{}")
            helper_path = root / "helper.py"
            helper_path.write_text("# mock")
            out = root / "out.gcode"
            sidecar = out.with_suffix(".statistics.json")
            run = root / "run"
            run.mkdir()
            datadir = run / "data"
            datadir.mkdir()
            target = {"name":"OrcaSlicer", "version":version, "family":"orca", "path":str(exe)}
            profile = SimpleNamespace(backend="orcaslicer", machine_name="fixture",
                native_config=str(config), native_settings=[], native_filaments=[str(config)])
            helper = Mock()
            helper.load_profile.return_value = profile
            helper.inspect_input.return_value = SimpleNamespace(already_sliced_bambu=False, needs_stl_conversion=False)
            helper.build_backend_command.return_value = [str(exe), "--slice", "0"]
            helper.validate_gcode_file.return_value = {"ok":valid_gcode}
            def execute(*args):
                staged = run / "slice" / "output.gcode"
                staged.write_bytes(b"G1 X1 Y1\n")
                data = fixture()
                if version == "2.5.5" and mode != "wrong_generator":
                    data["generator"] = "OrcaSlicer 2.5.5"
                if mode == "corrupt":
                    data["summary"]["weight"] += 1
                if mode != "missing":
                    staged.with_suffix(".statistics.json").write_text(json.dumps(data))
                if mode == "profile_changed":
                    config.write_text("{\"changed\":true}")
                if mode == "source_changed":
                    source.write_bytes(b"changed fixture")
                return {"status":"completed"}
            result = {"status":"failed", "input":{"sha256":m.native._sha256(source)}}
            with patch.object(m,"_prepare",return_value=(source,out,run,datadir,result)), \
                 patch.object(m,"_load_gcode_tool",return_value=helper), \
                 patch.object(m,"_recognize_startup_clearance"), \
                 patch.object(m.native,"_execute",side_effect=execute):
                result = m.slice_local(target,source,out,root,profile_path=config,
                    gcode_tool_path=helper_path,include_statistics=True)
            self.assertEqual(result["input_unchanged"], mode != "source_changed")
            self.assertTrue((run/"slice"/"output.gcode").exists())
            if mode == "valid" and valid_gcode:
                self.assertEqual(result["status"],"verified")
                self.assertEqual(result["statistics"]["status"],"verified")
                self.assertEqual(out.read_bytes(),b"G1 X1 Y1\n")
                self.assertEqual(sidecar.read_bytes(), (run/"slice"/"output.statistics.json").read_bytes())
            else:
                self.assertEqual(result["status"],"failed")
                self.assertFalse(out.exists(),"failed export left destination G-code")
                self.assertFalse(sidecar.exists(),"failed export left destination statistics")
                self.assertNotIn("artifact",result)

    def test_report_supported_routes_without_unknown_version_inference(self):
        for name, version, supported, plate in (
            ("OrcaSlicer", "2.5.2", True, False), ("OrcaSlicer", "2.5.5", True, False),
            ("Bambu Studio", "02.09.02.65", True, True), ("Snapmaker Orca", "2.4.2", True, False),
            ("OrcaSlicer", "2.5.6", False, False), ("Other", "2.5.5", False, False),
        ):
            with self.subTest(name=name, version=version):
                info = m.statistics_capability(dict(name=name, version=version))
                self.assertEqual(info["supported"], supported)
                self.assertEqual(info["requires_plate_index"], plate)
                self.assertEqual(bool(info["format"]), supported)

    def test_native_255_publication(self):
        for mode in ("valid", "corrupt", "missing", "wrong_generator", "source_changed", "profile_changed"):
            with self.subTest(mode=mode):
                self.run_case(mode, version="2.5.5")
        self.run_case("valid", False, version="2.5.5")

    def test_unverified_version(self):
        with self.assertRaisesRegex(ValueError, "Native statistics unavailable"):
            self.run_case("valid", version="2.5.6")

    def test_corrupt_sidecar(self):
        self.run_case("corrupt")

    def test_missing_sidecar(self):
        self.run_case("missing")

    def test_invalid_gcode(self):
        self.run_case("valid",False)

    def test_profile_changed_before_publication(self):
        self.run_case("profile_changed")

    def test_source_changed_before_publication(self):
        self.run_case("source_changed")

    def test_valid_pair(self):
        self.run_case("valid")

class StatisticsRollbackContract(unittest.TestCase):
    def run_pair(self, mode):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            gcode=root/"native.gcode"
            stats=root/"native.json"
            gcode.write_bytes(b"G1 X1 Y1")
            stats.write_bytes(b'{"valid":true}')
            out=root/"out.gcode"
            side=root/"out.statistics.json"
            link=m.os.link
            copy=m.shutil.copyfileobj
            calls=[]
            def link_fault(src,dst):
                calls.append(dst)
                if mode=="first_link" and dst==side:
                    raise OSError("injected first link failure")
                if mode in ("second_link", "replacement") and dst==out:
                    if mode=="replacement":
                        side.unlink()
                        side.write_bytes(b"replacement writer")
                    raise OSError("injected second link failure")
                if mode=="collision" and dst==side:
                    side.write_bytes(b"other writer")
                return link(src,dst)
            def copy_fault(src,dst,*args,**kwargs):
                if mode=="copy" and Path(src.name)==stats:
                    dst.write(b"partial")
                    raise OSError("injected copy failure")
                return copy(src,dst,*args,**kwargs)
            with patch.object(m.os,"link",side_effect=link_fault), patch.object(m.shutil,"copyfileobj",side_effect=copy_fault):
                if mode=="success":
                    receipts=m._publish_statistics_pair(gcode,out,stats,side)
                    self.assertEqual(receipts[0]["path"],str(out))
                    self.assertEqual(receipts[1]["native_staged_path"],str(stats))
                    self.assertEqual(out.read_bytes(),gcode.read_bytes())
                    self.assertEqual(side.read_bytes(),stats.read_bytes())
                else:
                    with self.assertRaises((OSError,m.native.NativeCliError)) as failure:
                        m._publish_statistics_pair(gcode,out,stats,side)
                    self.assertFalse(out.exists())
                    if mode=="collision":
                        self.assertEqual(side.read_bytes(),b"other writer")
                    elif mode in ("second_link", "replacement"):
                        self.assertIn("public paths potentially retained", str(failure.exception))
                        self.assertIn(str(side), str(failure.exception))
                        self.assertEqual(side.read_bytes(), b"replacement writer" if mode=="replacement" else stats.read_bytes())
                    else:
                        self.assertFalse(side.exists())
                    if mode=="copy":
                        self.assertFalse(calls)
            self.assertFalse(list(root.glob(".vf-export-*")))
            self.assertEqual(gcode.read_bytes(),b"G1 X1 Y1")
            self.assertEqual(stats.read_bytes(),b'{"valid":true}')

    def test_success(self): self.run_pair("success")
    def test_copy_failure(self): self.run_pair("copy")
    def test_first_link_failure(self): self.run_pair("first_link")
    def test_second_link_failure(self): self.run_pair("second_link")
    def test_collision(self): self.run_pair("collision")

    def test_replacement_preserved(self): self.run_pair("replacement")

    def test_successful_second_link_detects_replaced_sidecar(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gcode, stats = root / "native.gcode", root / "native.json"
            out, side = root / "out.gcode", root / "out.statistics.json"
            gcode.write_bytes(b"G1 X1 Y1")
            stats.write_bytes(b'{"valid":true}')
            link = m.os.link
            def replace_during_publish(src, dst):
                if dst == out:
                    side.unlink()
                    side.write_bytes(b"replacement writer")
                return link(src, dst)
            with patch.object(m.os, "link", side_effect=replace_during_publish):
                with self.assertRaisesRegex(m.native.NativeCliError, "pair changed.*public paths potentially retained"):
                    m._publish_statistics_pair(gcode, out, stats, side)
            self.assertEqual(side.read_bytes(), b"replacement writer")
            self.assertEqual(out.read_bytes(), gcode.read_bytes())
            self.assertFalse(list(root.glob(".vf-export-*")))
