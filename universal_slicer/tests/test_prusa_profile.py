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

    def test_prusa298_process_scalars(self):
        jsonschema.validate({"extruder_clearance_height":21,"extruder_clearance_radius":21,
                             "gcode_comments":True,"gcode_label_objects":"octoprint",
                             "gcode_resolution":0.0135,"solid_infill_every_layers":1},CHANGES)
        for invalid in ({"extruder_clearance_height":-1},{"gcode_comments":"true"},
                        {"gcode_label_objects":"arbitrary"},{"gcode_resolution":-1},
                        {"solid_infill_every_layers":1.5}):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(invalid,CHANGES)
        with self.assertRaisesRegex(ValueError,"2.9.8 native qualification"):
            configure({"family":"prusa","version":"2.9.7"},"none.ini","out.ini",{"gcode_comments":True},".")

    def test_prusa298_remaining_safe_process_properties(self):
        jsonschema.validate({"bottom_fill_pattern":"rectilinear","standby_temperature_delta":-6,
                             "notes":"Slyto profile note","output_filename_format":"[input_filename_base]_slyto.gcode"},CHANGES)
        for invalid in ({"bottom_fill_pattern":"arbitrary"},{"standby_temperature_delta":1501},
                        {"notes":"bad\nperimeters=8"},{"output_filename_format":"../unsafe.gcode"},
                        {"output_filename_format":"C:/unsafe.gcode"},{"gcode_substitutions":"G28"}):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(invalid,CHANGES)
        with self.assertRaisesRegex(ValueError,"2.9.8 native qualification"):
            configure({"family":"prusa","version":"2.9.7"},"none.ini","out.ini",{"bottom_fill_pattern":"rectilinear"},".")

    def test_prusa298_source_declared_process_defaults(self):
        jsonschema.validate({'automatic_extrusion_widths': True, 'automatic_infill_combination': True, 'automatic_infill_combination_max_layer_height': '95%', 'only_one_perimeter_first_layer': True, 'scarf_seam_entire_loop': True, 'scarf_seam_length': 19, 'scarf_seam_max_segment_length': 0.9, 'scarf_seam_on_inner_perimeters': True, 'scarf_seam_only_on_smooth': False, 'scarf_seam_placement': 'contours', 'scarf_seam_start_height': '1%', 'toolchange_ordering': 'cyclic'},CHANGES)

        for invalid in ({"automatic_extrusion_widths":"true"},{"scarf_seam_length":-1},
                        {"scarf_seam_max_segment_length":0.1},{"scarf_seam_placement":"arbitrary"},
                        {"scarf_seam_start_height":"101%"},{"toolchange_ordering":"arbitrary"}):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(invalid,CHANGES)
        with self.assertRaisesRegex(ValueError,"2.9.8 native qualification"):
            configure({"family":"prusa","version":"2.9.7"},"none.ini","out.ini",{"scarf_seam_length":19},".")

    def test_prusa298_seam_gap_distance(self):
        for value in (-0.1, 0.1, "-5%", "10%"):
            jsonschema.validate({"seam_gap_distance":value},CHANGES)
        for value in ("nonsense", "10", True, None):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate({"seam_gap_distance":value},CHANGES)
        with self.assertRaisesRegex(ValueError,"2.9.8 native qualification"):
            configure({"family":"prusa","version":"2.9.7"},"none.ini","out.ini",{"seam_gap_distance":"10%"},".")

    def test_prusa298_bed_temperature_extruder(self):
        for value in (0, 1):
            jsonschema.validate({"bed_temperature_extruder":value},CHANGES)
        for value in (-1, 1.2, True, "1", None):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate({"bed_temperature_extruder":value},CHANGES)
        with self.assertRaisesRegex(ValueError,"2.9.8 native qualification"):
            configure({"family":"prusa","version":"2.9.7"},"none.ini","out.ini",{"bed_temperature_extruder":1},".")

    def test_prusa298_wipe_saved_profile_booleans(self):
        for key in ("wipe_into_infill", "wipe_into_objects"):
            for value in (True, False):
                jsonschema.validate({key: value}, CHANGES)
            for value in (0, 1, "true", None):
                with self.assertRaises(jsonschema.ValidationError):
                    jsonschema.validate({key: value}, CHANGES)
            with self.assertRaisesRegex(ValueError, "2.9.8 native qualification"):
                configure({"family": "prusa", "version": "2.9.7"}, "none.ini", "out.ini", {key: True}, ".")
