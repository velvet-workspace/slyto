"""Optional local Rust paint core; one ABI call per homogeneous batch.

The Python reference remains until the native distribution is qualified.
Earlier ABI 1 libraries remain usable for summaries; remapping uses the
reference when the additive remap symbol is absent.
"""
import ctypes
import os
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=4)
def _load(path):
    library = ctypes.CDLL(path)
    abi = library.vf_slicer_paint_abi
    abi.argtypes = []
    abi.restype = ctypes.c_uint32
    if abi() != 1:
        raise RuntimeError("Unsupported Rust paint core ABI")
    summary = library.vf_slicer_paint_summary
    summary.argtypes = [ctypes.c_void_p, ctypes.c_size_t,
                        ctypes.POINTER(ctypes.c_uint64), ctypes.c_size_t]
    summary.restype = ctypes.c_int
    remap = getattr(library, "vf_slicer_paint_remap", None)
    if remap is not None:
        remap.argtypes = [ctypes.c_void_p, ctypes.c_size_t,
                          ctypes.c_void_p, ctypes.c_size_t,
                          ctypes.c_void_p, ctypes.c_size_t,
                          ctypes.POINTER(ctypes.c_size_t)]
        remap.restype = ctypes.c_int
    return summary, remap


def _selected_library():
    path = os.environ.get("VF_SLICER_RUST_PAINT_LIB")
    if not path:
        return None
    library = Path(path)
    if not library.is_absolute() or not library.is_file():
        raise RuntimeError("Explicit Rust paint library path must exist and be absolute")
    return _load(str(library.resolve()))


def _payload(values):
    chunks = []
    for value in values:
        if value is None or value == "":
            encoded = b""
        elif not isinstance(value, str) or "\x00" in value:
            encoded = b"!"
        else:
            encoded = value.encode("utf-8", errors="replace")
        chunks.append(encoded + b"\0")
    return b"".join(chunks)


def summarize_if_enabled(values):
    """Return counts, invalid count; None means Rust not selected."""
    library = _selected_library()
    if library is None:
        return None
    call = library[0]
    payload = _payload(values)
    out = (ctypes.c_uint64 * 34)()
    if call(payload, len(payload), out, len(out)):
        raise RuntimeError("Rust paint core rejected batch framing")
    return {i: out[i] for i in range(33) if out[i]}, out[33]


def remap_if_enabled(values, mapping):
    """Return remapped strings or None for the reference path.

    The caller validates mapping and channel limits before this call.
    An explicitly selected broken library or malformed batch fails visibly.
    """
    library = _selected_library()
    if library is None or library[1] is None:
        return None
    if not values:
        return []
    payload = _payload(values)
    table = bytes(mapping.get(str(i), 255) for i in range(33))
    # Each input byte (including an empty face's terminator) can contribute
    # at most three hex bytes plus a terminator in the remapped output.
    capacity = 4 * len(payload)
    out = ctypes.create_string_buffer(capacity)
    written = ctypes.c_size_t()
    status = library[1](payload, len(payload), table, len(table), out, capacity,
                        ctypes.byref(written))
    if status == 2:
        raise ValueError("Invalid paint tree in remap batch")
    if status or written.value > capacity:
        raise RuntimeError("Rust paint core rejected remap batch framing")
    raw = ctypes.string_at(out, written.value)
    if not raw.endswith(b"\0"):
        raise RuntimeError("Rust paint core returned malformed remap output")
    rows = raw[:-1].split(b"\0")
    if len(rows) != len(values):
        raise RuntimeError("Rust paint core returned wrong remap row count")
    return [row.decode("ascii") for row in rows]
