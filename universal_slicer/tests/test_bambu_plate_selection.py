"""Exact Bambu selected-plate result contract; mock evidence is not native QA."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as module

class SelectedBambuPlateContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = {"return_code": 0, "plate_index": 2, "sliced_plates": [{"id": 2}]}
        self.output = self.root / "plate_2.gcode"
        self.output.write_text("G1 X1 Y1\n", encoding="utf-8")
        self.report = self.root / "result.json"
        self.write()
    def write(self):
        self.report.write_text(json.dumps(self.data), encoding="utf-8")
    def test_exact_identity(self):
        path, receipt = module._selected_bambu_plate(self.root, 2)
        self.assertEqual(path, self.output)
        self.assertEqual(receipt["requested_index"], 2)
        self.assertEqual(receipt["native_plate_id"], 2)
    def test_mismatched_native_index(self):
        self.data["plate_index"] = 1
        self.write()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_wrong_id(self):
        self.data["sliced_plates"][0]["id"] = 1
        self.write()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_ambiguous_native_report(self):
        self.data["sliced_plates"].append({"id": 1})
        self.write()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_extra_gcode(self):
        (self.root / "plate_1.gcode").write_text("G1", encoding="utf-8")
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_missing_native_report(self):
        self.report.unlink()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_nonzero_native_return(self):
        self.data["return_code"] = -2
        self.write()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_bool_is_not_plate_id(self):
        self.data["plate_index"] = True
        self.data["sliced_plates"][0]["id"] = True
        self.write()
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 1)
    def test_empty_output(self):
        self.output.write_bytes(b"")
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_wrong_output_name(self):
        self.output.rename(self.root / "wrong.gcode")
        with self.assertRaises(ValueError):
            module._selected_bambu_plate(self.root, 2)
    def test_invalid_index_rejected_early(self):
        target = {"name": "Bambu Studio", "version": "02.09.02.65", "family": "orca"}
        for i in (0, -1, True, 1.5, "1"):
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, "positive 1-based integer"):
                module.slice_local(target, "source.3mf", "out.gcode", self.root,
                    profile_path="profile.json", gcode_tool_path="helper.py", plate_index=i)
    def test_wrong_version_rejected_early(self):
        target = {"name": "Bambu Studio", "version": "02.09.02.62", "family": "orca"}
        with self.assertRaisesRegex(ValueError, "only for saved 3MF"):
            module.slice_local(target, "source.3mf", "out.gcode", self.root,
                profile_path="profile.json", gcode_tool_path="helper.py", plate_index=1)

    def test_malformed_report_typed_error(self):
        self.report.write_text("{", encoding="utf-8")
        with self.assertRaises(module.native.NativeCliError):
            module._selected_bambu_plate(self.root, 2)
    def test_symlink_report_rejected(self):
        from unittest.mock import patch
        original = Path.is_symlink
        with patch.object(Path, "is_symlink", lambda p: p == self.report or original(p)):
            with self.assertRaises(module.native.NativeCliError):
                module._selected_bambu_plate(self.root, 2)
    def test_noninteger_native_fields(self):
        for field in ("return_code", "plate_index", "id"):
            for value in (True, 2.0, "2"):
                with self.subTest(field=field, value=value):
                    self.data = {"return_code": 0, "plate_index": 2, "sliced_plates": [{"id": 2}]}
                    if field == "id":
                        self.data["sliced_plates"][0]["id"] = value
                    else:
                        self.data[field] = value
                    self.write()
                    with self.assertRaises(module.native.NativeCliError):
                        module._selected_bambu_plate(self.root, 2)

    def test_duplicate_identity_fields_rejected(self):
        for payload in (
            '{"return_code":1,"return_code":0,"plate_index":2,"sliced_plates":[{"id":2}]}',
            '{"return_code":0,"plate_index":1,"plate_index":2,"sliced_plates":[{"id":2}]}',
            '{"return_code":0,"plate_index":2,"sliced_plates":[{"id":1,"id":2}]}',
        ):
            with self.subTest(payload=payload):
                self.report.write_text(payload, encoding="utf-8")
                with self.assertRaises(module.native.NativeCliError):
                    module._selected_bambu_plate(self.root, 2)
