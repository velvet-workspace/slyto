import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from universal_slicer import flash_project as flash, model_profiles, stl_compat
from universal_slicer.geometry import inspect_3mf


class Staging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "shape.stl"
        points = [(0,0,0), (1,0,0), (0,2,0), (0,0,3)]
        rows = [(0,2,1), (0,1,3), (0,3,2), (1,2,3)]
        self.data = bytes(80) + struct.pack("<I",4) + b"".join(
            struct.pack("<12fH",0,0,0,*points[i],*points[j],*points[k],0) for i,j,k in rows)
        self.src.write_bytes(self.data)

    def test_preview_and_plate(self):
        path = self.root / "plate.3mf"
        size, count = flash._seed(self.src, b'{}', path)
        self.assertEqual((size, count), ([1,2,3],4))
        state = inspect_3mf(path)
        self.assertEqual(state["dimensions_mm"], size)
        self.assertEqual(state["triangles"], count)
        self.assertEqual(state["bbox_mm"]["min"], [-.5,-1,0])
        self.assertFalse(state["gcode_embedded"])
        with zipfile.ZipFile(path) as ar:
            self.assertEqual(len([n for n in ar.namelist() if n.endswith(".png")]), 5)
            self.assertEqual(ar.read("Metadata/plate_1.png")[:8], b"\x89PNG\r\n\x1a\n")
        with self.assertRaises(FileExistsError):
            flash._seed(self.src, b'{}', path)

    def test_zero_header_recode(self):
        staged, proof = stl_compat.stage(self.src, self.root)
        self.assertEqual(proof["facets"],4)
        self.assertEqual(self.src.read_bytes(), self.data)
        self.assertEqual(staged.read_text().count("vertex "),12)
        self.assertIn("vertex 0.0 2.0 0.0", staged.read_text())
        with self.assertRaises(FileExistsError):
            stl_compat.stage(self.src, self.root)

    def test_no_loss_of_attributes(self):
        self.src.write_bytes(self.data[:-1]+b"\1")
        with self.assertRaisesRegex(ValueError, "attributes"):
            stl_compat.stage(self.src, self.root)

    def test_no_guessing_text_or_other_headers(self):
        self.src.write_bytes(b"solid example\n")
        self.assertEqual(stl_compat.stage(self.src, self.root), (self.src, None))

    def test_corrupt_and_oversized(self):
        for raw in (self.data[:-1], self.data[:96]+struct.pack("<f", float("nan"))+self.data[100:],
                    self.data[:96]+struct.pack("<f", 301)+self.data[100:]):
            with self.assertRaises(ValueError):
                flash._mesh(raw)

    def test_wrong_target_rejected(self):
        with patch.object(flash.native, "_validate_paths", return_value=(self.src,self.root/"p.3mf",self.root)):
            with self.assertRaises(ValueError):
                flash.project(dict(name="OrcaSlicer",version="2.5.5"),self.src,None,{},self.root)

    def test_decimal_override(self):
        args = model_profiles.overhang_args(dict(name="Snapmaker Orca",version="2.4.3"),
                                             {"velvetos":{"snap243_overhang":"25.500"}})
        self.assertEqual(args, ["--overhang-totally-speed","25.5"])
