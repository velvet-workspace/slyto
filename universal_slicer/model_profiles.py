"""Opt-in compatibility for local slicing from explicitly selected machines."""
import hashlib
import json
import re
import struct
from dataclasses import replace
from pathlib import Path


def sha(data):
    return hashlib.sha256(data).hexdigest()


# OrcaSlicer v2.5.5 resources/profiles/Snapmaker/machine/Snapmaker U1 (0.4 nozzle).
# Read the three exact vendor fields from the installed cache, never from a URL.
U1 = {
    "machine_start_gcode": ("ef9bd8b8316fdba569b0142b68ec13a3d83260a581dcff4089694e347df7a0bd",
                            5508, "6656370446a953f3f7b5b7b18f4566dc1bb26d68581df527596ea94f54e10349"),
    "machine_end_gcode": ("485d67d1dfa8ec829b51d84877b1d028d388aa2ec540bd59e2a9c6eb7e3c3e21",
                          903, "e6155b6a2b8e41a1ee968c2bc8ddcb68b7b1c2c866ad08edf5107832eaed5267"),
    "change_filament_gcode": ("c5f09d22c099a7df2395ed76ed27c99d355eaf7caec7405b4eed2a6ebf2a5839",
                              1418, "515a2e6b21430e3b650826ea9cddb0055ced3f633ea8d2313cd54d40e4229c58"),
}
CACHE = "9cefc27fd385091ad0a85294c747a86d0a10a16cf4e8b543f421cea84cc45a64"
ECC = "57048661ccef6891c9ba88a6d23694c8a6abe726dd65a1eedb6c15e5f55d98fd"


def field(raw, length, digest):
    marker = struct.pack("<Q", length)
    offset = raw.find(marker)
    while offset >= 0:
        data = raw[offset + 8:offset + 8 + length]
        if len(data) == length and sha(data) == digest:
            return data.decode("utf-8")
        offset = raw.find(marker, offset + 1)
    raise ValueError("Missing exact Orca U1 template")


def prepare(target, profile, folder, mode):
    identity = (target["name"], target["version"], profile.machine_name, tuple(profile.bed_size_mm))
    src = Path(profile.native_config)
    if sum(Path(p) == src for p in profile.native_settings) != 1:
        raise ValueError("Expected one selected machine configuration")
    m = json.loads(src.read_text(encoding="utf-8-sig"))
    if mode == "orca_u1_04" and identity == ("OrcaSlicer", "2.5.5", "Snapmaker U1 (0.4 nozzle)", (270, 270)):
        if (m.get("printer_model") != "Snapmaker U1" or m.get("printer_variant") != "0.4"
                or m.get("nozzle_diameter") != ["0.4"] * 4):
            raise ValueError("Orca U1 templates require the four 0.4 mm tools")
        cache = Path(target["path"]).parent / "resources/profiles/Snapmaker.opc"
        if cache.stat().st_size != 494576 or sha(raw := cache.read_bytes()) != CACHE:
            raise ValueError("Unrecognized installed Orca U1 cache")
        for key, (before, length, after) in U1.items():
            if sha(m.get(key, "").encode()) != before:
                raise ValueError("Unexpected Snapmaker U1 template: " + key)
            m[key] = field(raw, length, after)
        changed = list(U1)
    elif mode == "ecc2_prime_in_bounds" and identity == (
            "ElegooSlicer", "1.5.3.5", "Elegoo Centauri Carbon 2", (256, 256)):
        if (m.get("printer_model") != "Elegoo Centauri Carbon 2" or m.get("nozzle_diameter") != ["0.4"]
                or m.get("printable_area") != ["0x0", "256x0", "256x256", "0x256"]):
            raise ValueError("Unexpected ECC2 machine geometry")
        start = m.get("machine_start_gcode", "")
        old = "G1 X{print_bed_max[0]*0.5-1} Y-1.2 F20000"
        if sha(start.encode()) != ECC or start.count(old) != 1:
            raise ValueError("Unexpected ECC2 start template")
        m["machine_start_gcode"] = start.replace(old, old.replace("Y-1.2", "Y1.2"))
        changed = ["machine_start_gcode"]
    else:
        raise ValueError("Local compatibility does not match target, machine and bed")
    path = folder / "local-machine.json"
    with path.open("x", encoding="utf-8") as handle:
        json.dump(m, handle, allow_nan=False)
    settings = tuple(str(path) if Path(p) == src else p for p in profile.native_settings)
    return replace(profile, native_config=str(path), native_settings=settings), {
        "mode": mode, "path": str(path), "sha256": sha(path.read_bytes()), "fields": changed,
        "physical_print_authorized": False, "scope": "local_file_only"}


def overhang_args(target, wrapper):
    # Snapmaker 2.4.3 PrintConfig.cpp drops this JSON field as obsolete.
    # Replay only an explicit Slyto edit, including across later copy edits.
    meta = wrapper.get("velvetos")
    if not isinstance(meta, dict) or "snap243_overhang" not in meta:
        return []
    if (target.get("name"), target.get("version")) != ("Snapmaker Orca", "2.4.3"):
        raise ValueError("This profile needs Snapmaker Orca 2.4.3 explicit overhang support")
    value = meta["snap243_overhang"]
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}(?:[.][0-9]{1,9})?%?", value):
        raise ValueError("Expected a single nonnegative native speed or percentage")
    # Normalize only redundant zeros. The engine serializes 25.500 as 25.5.
    number = value.removesuffix("%")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    number = number.lstrip("0") or "0"
    if number.startswith("."):
        number = "0" + number
    return ["--overhang-totally-speed", number + ("%" if value.endswith("%") else "")]
