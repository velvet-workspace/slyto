import sys, tempfile, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as module

class OrcaPlateContract(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.src=self.root/"source.3mf"
        self.out=self.root/"plate_2.gcode"
        self.write_source(11,12)
        self.write_header("12")
    def write_source(self,a,b):
        with zipfile.ZipFile(self.src,"w") as z:
            z.writestr("Metadata/model_settings.config",f'<config><plate><metadata key="plater_id" value="1"/><model_instance><metadata key="identify_id" value="{a}"/></model_instance></plate><plate><metadata key="plater_id" value="2"/><model_instance><metadata key="identify_id" value="{b}"/></model_instance></plate></config>')
    def write_header(self,labels):
        self.out.write_text(f"; HEADER_BLOCK_START\\n; model label id: {labels}\\n; HEADER_BLOCK_END\\nG1 X1 Y1\\n".replace("\\n","\n"),encoding="utf-8")
    def test_valid(self):
        path,proof=module._selected_orca_plate(self.root,self.src,2)
        self.assertEqual(path,self.out)
        self.assertEqual(proof["native_instance_labels"],[12])
    def test_wrong_labels(self):
        self.write_header("11")
        with self.assertRaises(ValueError): module._selected_orca_plate(self.root,self.src,2)
    def test_duplicate_saved_labels(self):
        self.write_source(12,12)
        with self.assertRaises(ValueError): module._selected_orca_plate(self.root,self.src,2)
    def test_extra_output(self):
        (self.root/"plate_1.gcode").write_text("G1")
        with self.assertRaises(ValueError): module._selected_orca_plate(self.root,self.src,2)
    def test_missing_header(self):
        self.out.write_text("G1")
        with self.assertRaises(ValueError): module._selected_orca_plate(self.root,self.src,2)
    def test_missing_plate(self):
        with self.assertRaises(ValueError): module._selected_orca_plate(self.root,self.src,3)

    def test_bad_zip_typed_error(self):
        self.src.write_bytes(b"not zip")
        with self.assertRaises(module.native.NativeCliError):
            module._selected_orca_plate(self.root,self.src,2)
    def test_missing_member_typed_error(self):
        with zipfile.ZipFile(self.src,"w") as z:
            z.writestr("other", "x")
        with self.assertRaises(module.native.NativeCliError):
            module._selected_orca_plate(self.root,self.src,2)
    def test_invalid_xml_typed_error(self):
        with zipfile.ZipFile(self.src,"w") as z:
            z.writestr("Metadata/model_settings.config", "<config>")
        with self.assertRaises(module.native.NativeCliError):
            module._selected_orca_plate(self.root,self.src,2)
    def test_duplicate_metadata_member(self):
        import warnings
        with zipfile.ZipFile(self.src,"a") as z, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            z.writestr("Metadata/model_settings.config",z.read("Metadata/model_settings.config"))
        with self.assertRaises(module.native.NativeCliError):
            module._selected_orca_plate(self.root,self.src,2)
    def test_multiple_label_lines(self):
        self.out.write_bytes(b"; HEADER_BLOCK_START\n; model label id: 12\n; model label id: 12\n; HEADER_BLOCK_END\n")
        with self.assertRaises(module.native.NativeCliError):
            module._selected_orca_plate(self.root,self.src,2)
    def test_crlf_header(self):
        self.out.write_bytes(b"; HEADER_BLOCK_START\r\n; model label id: 12\r\n; HEADER_BLOCK_END\r\n")
        self.assertEqual(module._selected_orca_plate(self.root,self.src,2)[0],self.out)

    def test_dtd_rejected_across_supported_encodings(self):
        with zipfile.ZipFile(self.src) as z:
            xml = z.read("Metadata/model_settings.config").decode("utf-8")
        for encoding in ("utf-8", "utf-16", "utf-16-le", "utf-16-be"):
            with self.subTest(encoding=encoding):
                with zipfile.ZipFile(self.src, "w") as z:
                    z.writestr("Metadata/model_settings.config", xml.encode(encoding))
                self.assertEqual(module._selected_orca_plate(self.root, self.src, 2)[0], self.out)
                for dtd in ("<!DOCTYPE config>", '<!DOCTYPE config [<!ENTITY label "12">]>'):
                    with self.subTest(dtd=dtd):
                        with zipfile.ZipFile(self.src, "w") as z:
                            z.writestr("Metadata/model_settings.config", (dtd + xml).encode(encoding))
                        with self.assertRaises(module.native.NativeCliError):
                            module._selected_orca_plate(self.root, self.src, 2)
