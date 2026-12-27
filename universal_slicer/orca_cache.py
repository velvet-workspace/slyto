"""Read the Process section of Orca 2.5.5 vendor caches (PresetCacheFormat v2).

Wire layout from OrcaSlicer v2.5.5 src/libslic3r/PresetCacheFormat.cpp,
Preset.hpp and Config.hpp. Only explicit values are returned, no inheritance.
"""
import io
import math
import struct
import zlib


class Reader:
    def __init__(self, raw):
        self.stream = io.BytesIO(raw)
        self.budget = 2000000

    def take(self, n):
        if n > 2**21:
            raise ValueError("Oversized preset field")
        b = self.stream.read(n)
        if len(b) != n:
            raise ValueError("Truncated preset")
        return b

    def number(self, fmt):
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))[0]

    def count(self, fmt="Q"):
        n = self.number(fmt)
        self.budget -= n
        if n > 65536 or self.budget < 0:
            raise ValueError("Excessive preset count")
        return range(n)

    def string(self):
        return self.take(self.number("Q")).decode("utf-8")

    def strings(self):
        return [self.string() for _ in self.count()]

    def skip_vendor(self):
        for _ in self.count():
            for _ in range(6):
                self.string()
            for _ in self.count():
                for _ in range(3):
                    self.string()
                self.take(1)
                self.string()
                for _ in range(3):
                    self.strings()
                for _ in range(9):
                    self.string()
            self.strings()
            self.strings()

    def scalar(self, kind):
        if kind in (1, 4, 5):
            value = self.number("d")
            percentage = kind == 4 or (kind == 5 and self.number("B"))
            if not math.isfinite(value):
                return None
            return format(value, ".15g") + ("%" if percentage else "")
        if kind == 2:
            return str(self.number("i"))
        if kind == 3:
            return self.string()
        if kind in (6, 7):
            self.take(16 if kind == 6 else 24)
            return None
        if kind == 8:
            b = self.number("B")
            return str(b) if b in (0, 1) else None
        if kind == 9:
            i = self.number("H")
            if i == 0:
                self.take(4)
                return None
            if i >= len(self.enums):
                raise ValueError("Invalid enum")
            return self.enums[i]
        raise ValueError("Unknown option type")

    def option(self, kind):
        if kind in (9, 0x4009):
            items = [self.scalar(9) for _ in self.count("I")]
            if kind == 9:
                if len(items) != 1:
                    raise ValueError("Invalid scalar enum")
                return items[0]
            return items
        if kind & 0x4000:
            return [self.scalar(kind ^ 0x4000) for _ in self.count()]
        return self.scalar(kind)


def process_entries(raw, vendor):
    if len(raw) < 24 or len(raw) > 32 * 1024 * 1024:
        raise ValueError("Invalid vendor cache size")
    magic, version, size, checksum, body = struct.unpack_from("<4sIQII", raw)
    if (magic != b"ZCRO" or version != 2 or body != 2 or size != len(raw) - 20
            or zlib.crc32(raw[20:]) != checksum):
        raise ValueError("Invalid vendor cache")
    r = Reader(raw[24:])
    if r.string() != vendor or not r.string():
        raise ValueError("Wrong vendor or missing version")
    keys = r.strings()
    kinds = [r.number("H") for _ in r.count()]
    if len(kinds) != len(keys):
        raise ValueError("Invalid dictionary")
    r.enums = r.strings()
    r.skip_vendor()
    entries = []
    for _ in r.count("I"):
        name, subpath = r.string(), r.string()
        values = {}
        for _ in r.count("I"):
            i = r.number("H")
            if i >= len(keys) or keys[i] in values:
                raise ValueError("Invalid process option")
            values[keys[i]] = r.option(kinds[i])
        r.string()
        r.strings()
        for _ in range(4):
            r.string()
        r.strings()
        if not subpath.startswith("process/") or ".." in subpath.split("/"):
            raise ValueError("Invalid process selector")
        entries.append((subpath, values))
    return entries
