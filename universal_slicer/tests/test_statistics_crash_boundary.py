import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_native_statistics_contracts import m

CHILD = """
import os, sys
from pathlib import Path
from test_native_statistics_contracts import m
root = Path(sys.argv[1])
limit = int(sys.argv[2])
link = m.os.link
count = 0
def terminate_after_link(src, dst):
    global count
    link(src, dst)
    count += 1
    if count == limit:
        os._exit(71)
m.os.link = terminate_after_link
m._publish_statistics_pair(root/'native.gcode', root/'out.gcode',
                           root/'native.json', root/'out.statistics.json')
"""

class StatisticsCrashBoundary(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gcode = self.root/'native.gcode'
        self.stats = self.root/'native.json'
        self.out = self.root/'out.gcode'
        self.side = self.root/'out.statistics.json'
        self.gcode.write_bytes(b'G1 X1 Y1')
        self.stats.write_bytes(b'{"valid":true}')

    def publish(self):
        return m._publish_statistics_pair(self.gcode, self.out, self.stats, self.side)

    def crash(self, n):
        child = subprocess.run([sys.executable, '-c', CHILD, str(self.root), str(n)],
                               cwd=Path(__file__).parent, capture_output=True, timeout=15)
        self.assertEqual(child.returncode, 71, child.stderr.decode(errors='replace'))
        self.assertEqual(self.gcode.read_bytes(), b'G1 X1 Y1')
        self.assertEqual(self.stats.read_bytes(), b'{"valid":true}')

    def test_process_exit_after_first_link_never_exposes_gcode(self):
        self.crash(1)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.side.read_bytes(), self.stats.read_bytes())

    def test_process_exit_after_second_link_has_complete_pair(self):
        self.crash(2)
        self.assertEqual(self.out.read_bytes(), self.gcode.read_bytes())
        self.assertEqual(self.side.read_bytes(), self.stats.read_bytes())

    def test_no_hardlinks_fails_closed(self):
        with patch.object(m.os, 'link', side_effect=OSError('unsupported')):
            with self.assertRaises(OSError):
                self.publish()
        self.assertFalse(self.out.exists())
        self.assertFalse(self.side.exists())

    def test_gcode_collision_preserves_other_writer(self):
        self.out.write_bytes(b'other writer')
        with self.assertRaises(OSError):
            self.publish()
        self.assertEqual(self.out.read_bytes(), b'other writer')
        self.assertFalse(self.side.exists())

    def test_failed_publication_never_unlinks_public_paths(self):
        link = m.os.link
        unlink = Path.unlink
        def fault_link(src, dst):
            if dst == self.out:
                raise OSError('injected publish failure')
            return link(src, dst)
        def fault_unlink(path, *args, **kwargs):
            if path == self.side:
                raise AssertionError('must never unlink public path')
            return unlink(path, *args, **kwargs)
        with patch.object(m.os, 'link', side_effect=fault_link), \
             patch.object(Path, 'unlink', fault_unlink), \
             patch.object(Path, 'samefile', side_effect=AssertionError('no unsafe identity check')):
            with self.assertRaisesRegex(m.native.NativeCliError, 'public paths potentially retained'):
                self.publish()
        self.assertFalse(self.out.exists())
        self.assertEqual(self.side.read_bytes(), self.stats.read_bytes())
