"""Local file compatibility for the Orca 2.5.5 Qidi X-Plus 5 0.4 mm profile."""
import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

# Exact template in OrcaSlicer v2.5.5 resources/profiles/Qidi/machine/
# Qidi X-Plus 5 0.4 nozzle.json and its older spelling in the saved profile.
OLD = "4fcb2397b36689bd0160fec5893bb1d79988ebcf15edf42fa644b930b2c31ac5"
CURRENT = "a6eddc0bf2f431c432b29aaa534cde5ff4c1a5ae2a0c051d40b36af143c52660"
# Complete emitted startup block for the verified PLA profile, before any layer.
START = "4bdbbacdfebb3d29f59692db3078ba99c0021feba2555388a048d4d639d53e56"
MODEL = "X-Plus 5 0.4 nozzle"


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def prepare(profile, directory):
    if profile.machine_name != MODEL or tuple(profile.bed_size_mm) != (320, 320):
        return profile, None
    original = Path(profile.native_config)
    if not any(Path(p) == original for p in profile.native_settings):
        return profile, None
    machine = json.loads(original.read_text(encoding="utf-8-sig"))
    template = machine.get("machine_start_gcode", "")
    if digest(template) == CURRENT:
        return profile, {"template": CURRENT, "copied": False}
    if digest(template) != OLD:
        return profile, None
    updated = template.replace("chamber_temperatures", "chamber_temperature")
    if digest(updated) != CURRENT:
        return profile, None
    machine["machine_start_gcode"] = updated
    path = directory / "x-plus5-machine.json"
    with path.open("x", encoding="utf-8") as output:
        json.dump(machine, output, allow_nan=False)
    settings = tuple(str(path) if Path(p) == original else p for p in profile.native_settings)
    return replace(profile, native_config=str(path), native_settings=settings), {
        "template": CURRENT, "copied": True, "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


# Digest of the same verified start, omitting only progress reports and
# replacing the numeric layer count. Keep original one-based line positions.
MOTION = "1ed83545dc075b7ace2668171f2cf2ccc044ef3a4d37f5bce99f372af5a40416"


def startup_offsets(block):
    if digest("\n".join(block)) == START:
        return (52, 78, 96, 98, 100, 101, 115)
    lines, positions = [], []
    for n, line in enumerate(block, 1):
        if re.fullmatch(r"M73 P(?:[0-9]{1,2}|100) R[0-9]{1,8}", line):
            continue
        if re.fullmatch(r"SET_PRINT_STATS_INFO TOTAL_LAYER=[1-9][0-9]{0,7}", line):
            line = "SET_PRINT_STATS_INFO TOTAL_LAYER=#"
        elif line.startswith("SET_PRINT_STATS_INFO TOTAL_LAYER="):
            return None
        lines.append(line)
        positions.append(n)
    if digest("\n".join(lines)) != MOTION or len(lines) < 107:
        return None
    return tuple(positions[i-1] for i in (51, 73, 90, 92, 94, 95, 107))


def recognize(result, candidate):
    """Recognize only these seven service moves in an exact local startup.
    Preserve raw errors and never extend allowed motion for model layers.
    """
    info = result.get("xplus5_compatibility", {})
    if info.get("template") != CURRENT:
        return
    raw = result.get("raw_validation", {})
    errors = raw.get("errors", [])
    if raw.get("ok") is not False or not isinstance(errors, list) or len(errors) != 7:
        return
    with candidate.open("rb") as handle:
        lines = handle.read(65536).decode("utf-8", errors="replace").splitlines()
    begin = ";===== PRINT_PHASE_INIT ====="
    finish = "SET_PRINT_MAIN_STATUS MAIN_STATUS=printing"
    if begin not in lines or finish not in lines or ";LAYER_CHANGE" not in lines:
        return
    a, b = lines.index(begin), lines.index(finish)
    block = lines[a:b+1]
    offsets = startup_offsets(block)
    if not offsets or b >= lines.index(";LAYER_CHANGE"):
        return
    if any(not re.fullmatch(r";.*|M73 P0 R[0-9]+|M106 (?:P2 )?S0|", line) for line in lines[:a]):
        return
    expected = [(52,"Y","327"), (78,"Y","338"), (96,"Y","-2"), (98,"X","-2"),
                (100,"X","-1"), (101,"X","-2"), (115,"Y","-1")]
    matches = [f"Line {a+offset}: {axis}={value}.0 is outside {axis} motion range 0.0..320.0 mm."
               for offset, (_, axis, value) in zip(offsets, expected)]
    if matches != errors:
        return
    result["startup_recognition"].update(status="recognized", template_sha256=CURRENT,
        startup_sha256=digest("\n".join(block)), scope="exact_vendor_startup_local_file_only",
        physical_print_authorized=False)
    result["validation"] = {**raw, "ok": True, "errors": [],
                            "recognized_startup_moves": errors, "physical_print_authorized": False}
