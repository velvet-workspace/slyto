import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from universal_slicer.installed_process import read_installed
from universal_slicer.orca_cache import process_entries


def string(value):
    return struct.pack("<Q", len(value)) + value


def example():
    body = struct.pack("<I", 2) + string(b"Sample") + string(b"1.0")
    body += struct.pack("<Q", 2) + string(b"layer_height") + string(b"post_process")
    body += struct.pack("<QHHQQI", 2, 1, 3, 0, 0, 1)
    body += string(b"fast") + string(b"process/fast.json")
    body += struct.pack("<IHdH", 2, 0, 0.16, 1) + string(b"excluded")
    body += bytes(56)
    return struct.pack("<4sIQI", b"ZCRO", 2, len(body), zlib.crc32(body)) + body


class VendorTests(unittest.TestCase):
    def test_exact_selector(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "resources/profiles/Sample.opc"
            path.parent.mkdir(parents=True)
            path.write_bytes(example())
            target = {"name": "OrcaSlicer", "version": "2.5.5", "installation_root": temp}
            result = read_installed(target, "Sample.opc#process/fast.json")
            self.assertEqual(result["saved_values"], {"layer_height": "0.16"})
            self.assertEqual(result["provenance"]["layer_height"]["path"], "Sample.opc")
            with self.assertRaises(ValueError):
                read_installed(target, "../Sample.opc#process/fast.json")

    def test_reject_wrong_vendor_length_and_crc(self):
        raw = example()
        for b, name in ((raw, "Other"), (raw[:-1], "Sample"), (raw[:-1]+b"x", "Sample")):
            with self.assertRaises(ValueError):
                process_entries(b, name)
