"""Lossless text staging for zero-header, attribute-free binary STL on affected CLIs."""
import math
import struct
from . import native_cli as native


def stage(source, folder):
    with source.open("rb") as stream:
        if stream.read(80) != bytes(80):
            return source, None
        count_bytes = stream.read(4)
        count = int.from_bytes(count_bytes, "little")
        if not 0 < count <= 200000 or source.stat().st_size != 84 + 50*count:
            raise ValueError("Invalid or oversized binary STL")
        dest = folder / "staged.stl"
        with dest.open("x", encoding="ascii", newline="\n") as output:
            output.write("solid mesh\n")
            for _ in range(count):
                data = stream.read(50)
                if len(data) != 50 or data[48:] != b"\0\0":
                    raise ValueError("Cannot discard STL face attributes")
                coords = struct.unpack_from("<12f", data)
                if not all(math.isfinite(x) for x in coords):
                    raise ValueError("Nonfinite binary STL coordinates")
                values = [str(x) for x in coords]
                if struct.pack("<12f", *map(float, values)) != data[:48]:
                    raise ValueError("STL float round trip failed")
                output.write("facet normal " + " ".join(values[:3]) + "\nouter loop\n")
                for i in (3, 6, 9):
                    output.write("vertex " + " ".join(values[i:i+3]) + "\n")
                output.write("endloop\nendfacet\n")
            output.write("endsolid mesh\n")
    return dest, {"method": "binary_stl_to_ascii_float32_roundtrip", "facets": count,
                  "path": str(dest), "sha256": native._sha256(dest)}
