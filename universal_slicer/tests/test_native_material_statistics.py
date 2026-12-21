import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as m

class NativeMaterialStatisticsContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.gcode = self.root / "plate_1.gcode"
        self.native = self.root / "result.json"

    def snap(self, weight="4.81,2.90", density="1.24,1.50", total="7.71"):
        self.gcode.write_text("\n".join([
            "; filament used [mm] = 1613.20,804.30",
            "; filament used [cm3] = 3.88,1.93",
            "; filament used [g] = " + weight,
            "; total filament used [g] = " + total,
            "; CONFIG_BLOCK_START", "; filament_diameter = 1.75,1.75",
            "; filament_density = " + density, "; CONFIG_BLOCK_END", "G1 X1", ""
        ]), encoding="utf-8")
        return m._read_material_statistics({"name":"Snapmaker Orca","version":"2.4.2"}, self.gcode)

    def bambu(self, *, weights="2.48,3.00", duplicate=False, plate=1, version="02.09.02.65"):
        self.gcode.write_text("\n".join([
            "; total filament length [mm]: 831.50,831.50",
            "; total filament volume [cm^3]: 2000,2000",
            "; total filament weight [g]: " + weights, "G1 X1", ""
        ]), encoding="utf-8")
        rows = [{"id":1,"filament_id":"a","total_used_g":2.48,"main_used_g":2.0},
                {"id":1 if duplicate else 2,"filament_id":"b","total_used_g":3.0,"main_used_g":2.5}]
        self.native.write_text(json.dumps({"return_code":0,"plate_index":1,"sliced_plates":[{"id":1,"filaments":rows,"filament_change_times":5}]}), encoding="utf-8")
        return m._read_material_statistics({"name":"Bambu Studio","version":version}, self.gcode, native_result_path=self.native, plate_index=plate)

    def test_snap_different_density(self):
        out=self.snap()
        self.assertEqual([x["slot"] for x in out["filaments"]],[1,2])
        self.assertEqual([x["total_g"] for x in out["filaments"]],[4.81,2.90])
        self.assertEqual(out["weight_g"],7.71)
        self.assertIsNone(out["filaments"][1]["flush_g"])

    def test_snap_zero_density(self):
        with self.assertRaises(ValueError): self.snap(density="1.24,0",weight="4.81,0",total="4.81")

    def test_snap_missing_active_weight(self):
        with self.assertRaises(ValueError): self.snap(weight="4.81",total="4.81")

    def test_snap_wrong_slot_mass_same_total(self):
        with self.assertRaises(ValueError): self.snap(weight="2.90,4.81")

    def test_snap_wrong_total(self):
        with self.assertRaises(ValueError): self.snap(total="7.0")

    def test_bambu_units_and_partitions(self):
        out=self.bambu()
        self.assertEqual([x["volume_mm3"] for x in out["filaments"]],[2000,2000])
        self.assertAlmostEqual(out["weight_g"],5.48)
        self.assertIsNone(out["filaments"][0]["flush_g"])
        self.assertAlmostEqual(out["filaments"][0]["other_g"],0.48)

    def test_bambu_wrong_plate(self):
        with self.assertRaises(ValueError): self.bambu(plate=2)

    def test_bambu_wrong_slot_mass_same_total(self):
        with self.assertRaises(ValueError): self.bambu(weights="3.00,2.48")

    def test_bambu_unverified_version(self):
        with self.assertRaises(ValueError): self.bambu(version="02.09.02.64")

    def test_bambu_duplicate_slot(self):
        with self.assertRaises(ValueError): self.bambu(duplicate=True)

if __name__ == "__main__":
    unittest.main()
