import unittest
import jsonschema
from universal_slicer.prusa_profile import CHANGES,equivalent,configure
class PrusaProfileTests(unittest.TestCase):
    def test_allowlist(self):
        jsonschema.validate({"layer_height":0.21,"fill_density":"17%"},CHANGES)
        for invalid in ({"post_process":"x"},{"layer_height":"--save"},{"perimeters":-1}):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(invalid,CHANGES)
    def test_numbers(self):
        self.assertTrue(equivalent("0.210",0.21))
        self.assertFalse(equivalent("17","17%"))
    def test_wrong_version(self):
        with self.assertRaises(ValueError):
            configure({"family":"prusa","version":"2.9.6"},"none.ini","out.ini",{"layer_height":0.2},".")
