from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from universal_slicer import xplus5


class XPlus5Tests(unittest.TestCase):
    def test_unknown_template_is_untouched(self):
        from types import SimpleNamespace
        with TemporaryDirectory() as temp:
            p = Path(temp) / 'machine.json'
            p.write_text('{"machine_start_gcode":"[chamber_temperatures]"}')
            profile = SimpleNamespace(machine_name=xplus5.MODEL, bed_size_mm=(320,320),
                                      native_settings=(str(p),), native_config=str(p))
            self.assertEqual(xplus5.prepare(profile, Path(temp)), (profile, None))

    def test_recognition_is_bound_to_block_and_exact_errors(self):
        lines = [';===== PRINT_PHASE_INIT ====='] + [';'] * 134 + [
            'SET_PRINT_MAIN_STATUS MAIN_STATUS=printing', ';LAYER_CHANGE']
        moves = [(52,'Y',327),(78,'Y',338),(96,'Y',-2),(98,'X',-2),
                 (100,'X',-1),(101,'X',-2),(115,'Y',-1)]
        errors = [f'Line {i}: {axis}={n}.0 is outside {axis} motion range 0.0..320.0 mm.'
                  for i, axis, n in moves]
        with TemporaryDirectory() as temp, patch.object(xplus5, 'START', xplus5.digest('\n'.join(lines[:-1]))):
            p = Path(temp) / 'test.gcode'
            for block, failures, expected in [(lines, errors, True), (lines, errors+['extra'], False),
                    (lines[:10]+['G1 X999']+lines[11:], errors, False),
                    (lines, errors[:-1]+['Line 200: unexpected motion'], False)]:
                p.write_text('\n'.join(block))
                raw = dict(ok=False, errors=failures)
                r = dict(xplus5_compatibility=dict(template=xplus5.CURRENT), raw_validation=raw,
                         validation=raw, startup_recognition={})
                xplus5.recognize(r, p)
                self.assertEqual(r['validation']['ok'], expected)
                self.assertFalse(r['raw_validation']['ok'])
