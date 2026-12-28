import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from universal_slicer import model_profiles as models, native_cli, xplus5


class LocalCopies(unittest.TestCase):
    def test_layer_count_and_progress_preserve_source_positions(self):
        block = [";"] * 112
        block[1] = "SET_PRINT_STATS_INFO TOTAL_LAYER=#"
        signature = xplus5.digest("\n".join(block))
        block[1] = "SET_PRINT_STATS_INFO TOTAL_LAYER=30"
        block.insert(55, "M73 P7 R11")
        with patch.object(xplus5, "MOTION", signature):
            self.assertEqual(xplus5.startup_offsets(block), (51, 74, 91, 93, 95, 96, 108))
            for text in ("M73 P7 R11 X3", "M73 P101 R5", "G1 X9", "M73 P7 R-1"):
                altered = block.copy()
                altered[55] = text
                self.assertIsNone(xplus5.startup_offsets(altered))
            block[1] = "SET_PRINT_STATS_INFO TOTAL_LAYER=#"
            self.assertIsNone(xplus5.startup_offsets(block))

    def test_only_pinned_cache_bytes(self):
        blob = struct.pack("<Q", 3) + b"abc"
        self.assertEqual(models.field(blob, 3, models.sha(b"abc")), "abc")
        with self.assertRaises(ValueError):
            models.field(blob, 3, models.sha(b"xyz"))

    def test_ecc_copy_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "machine.json"
            start = "G1 X{print_bed_max[0]*0.5-1} Y-1.2 F20000"
            path.write_text(json.dumps(dict(machine_start_gcode=start, printer_model="Elegoo Centauri Carbon 2",
                                            nozzle_diameter=["0.4"], printable_area=["0x0","256x0","256x256","0x256"])))
            profile = SimpleNamespace(native_config=str(path), native_settings=(str(path),),
                                      machine_name="Elegoo Centauri Carbon 2", bed_size_mm=(256, 256))
            target = dict(name="ElegooSlicer", version="1.5.3.5")
            with self.assertRaises(ValueError):
                models.prepare(target, profile, root, "ecc2_prime_in_bounds")
            with patch.object(models, "ECC", models.sha(start.encode())), patch.object(models, "replace"):
                with self.assertRaises(ValueError):
                    models.prepare(target, profile, root, "orca_u1_04")
                _, info = models.prepare(target, profile, root, "ecc2_prime_in_bounds")
            self.assertIn("Y1.2 ", Path(info["path"]).read_text())
            self.assertIn("Y-1.2 ", path.read_text())
            self.assertFalse(info["physical_print_authorized"])

    def test_snapmaker_wrapper_is_explicit_numeric_and_versioned(self):
        t = dict(name="Snapmaker Orca", version="2.4.3")
        self.assertFalse(models.overhang_args(t, {"overhang_totally_speed": "25"}))
        def args(v):
            return models.overhang_args(t, {"velvetos": {"snap243_overhang": v}})
        self.assertEqual(args("25"), ["--overhang-totally-speed", "25"])
        for value in ("--load-settings", "NaN", "-1", "1;2", "10 20", ["10"], None):
            with self.assertRaises(ValueError):
                args(value)
        t["version"] = "2.4.2"
        with self.assertRaises(ValueError):
            args("25")

    def test_flash_mesh_never_starts_project_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "box.stl"
            src.write_bytes(b"fixture")
            target = dict(name="Flash Studio Desktop", version="1.7.26", family="orca", path=str(src))
            with patch.object(native_cli, "_execute") as execute:
                with self.assertRaisesRegex(native_cli.NativeCliError, "mesh_transform_copy"):
                    native_cli.run_native(target, src, root / "out.3mf", {}, root)
                execute.assert_not_called()
