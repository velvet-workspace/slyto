"""Native machine profile scalar, bed dimensions and exact startup recognition."""
import hashlib
import json
import re
from pathlib import Path

def scalar(value, fallback=None):
    if isinstance(value, list):
        value = value[0] if value else fallback
    return fallback if value in (None, "") else value

def bed_size(machine: dict) -> tuple[float, float]:
    area = machine.get("printable_area")
    if not isinstance(area, list) or len(area) < 3:
        raise RuntimeError("native machine profile lacks printable_area")
    pts = []
    for raw in area:
        x, y = str(raw).split("x", 1)
        pts.append((float(x), float(y)))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return max(xs) - min(xs), max(ys) - min(ys)


def recognize_h2d_native_startup_clearance(
    validation: dict, *, printer: str, profile_path: Path, gcode_path: Path
) -> dict | None:
    """A single vetted H2D pre-layer calibration move is outside the printable bed.

    Bambu H2D machine-start template contains "G1 X270 Y-0.5 F60000":
    https://github.com/bambulab/BambuStudio/blob/master/resources/profiles/BBL/machine/Bambu%20Lab%20H2D%200.4%20nozzle%20template%20machine_start_gcode.json

    This is NOT a general relaxed motion boundary, firmware safety proof, or
    license to whitelist unrecognized vendor G-code. If any prerequisite or
    another bounds error is present, return None and preserve validator failure.
    """
    if printer != "h2d" or not isinstance(validation, dict) or validation.get("ok") is not False:
        return None
    errors = validation.get("errors")
    if not isinstance(errors, list) or len(errors) != 1 or not isinstance(errors[0], str):
        return None
    match = re.fullmatch(
        r"Line (\d+): Y=-0\.5 is outside Y motion range 0\.0\.\.320\.0 mm\.",
        errors[0],
    )
    if match is None:
        return None
    line_number = int(match.group(1))
    try:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        machine = profile["machine"]
        if (
            profile.get("backend") != "orcaslicer"
            or machine.get("name") != "Bambu Lab H2D"
            or tuple(machine.get("bed_size_mm", [])) != (350.0, 320.0)
        ):
            return None
        # A relative native_config is beside the profile file, not the caller's
        # working directory; an absolute path is unchanged by the join.
        native_machine = (profile_path.parent / profile["native_config"]).resolve(strict=True)
        native_data = json.loads(native_machine.read_text(encoding="utf-8"))
        start_code = native_data.get("machine_start_gcode", "")
        if isinstance(start_code, list):
            start_code = "\n".join(str(value) for value in start_code)
        if not isinstance(start_code, str):
            return None
        canonical = "G1 X270 Y-0.5 F60000"
        normalize = lambda line: " ".join(line.split(";", 1)[0].upper().split())
        if canonical not in (normalize(line) for line in start_code.splitlines()):
            return None
        lines = gcode_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not 1 <= line_number <= len(lines):
            return None
        if normalize(lines[line_number - 1]) != canonical:
            return None
        first_layer = next((
            i for i, line in enumerate(lines, 1)
            if re.fullmatch(r"\s*;\s*layer num/total_layer_count:\s*1/\d+\s*", line)
        ), None)
        if first_layer is None or line_number >= first_layer:
            return None
        # The exact official command has no extrusion axis; never allow an
        # arbitrary outside-bed move, and never change the G-code bytes.
        updated = dict(validation)
        updated["raw_validator_ok"] = False
        updated["raw_validator_errors"] = list(errors)
        updated["ok"] = True
        updated["errors"] = []
        updated["warnings"] = list(updated.get("warnings", [])) + [
            "One exact H2D native machine-start calibration move Y=-0.5 was "
            "recognized outside printable-bed bounds before layer 1; "
            "all other moves still undergo strict bounds checks. "
            "This is offline validation, not print authorization."
        ]
        updated["manufacturer_startup_exception"] = {
            "command": canonical,
            "line": line_number,
            "first_layer_line": first_layer,
            "native_machine_profile_sha256": hashlib.sha256(native_machine.read_bytes()).hexdigest(),
            "scope": "only this pre-layer nonextruding machine-start move",
            "manufacturer_reference": (
                "https://github.com/bambulab/BambuStudio/blob/master/resources/profiles/BBL/machine/"
                "Bambu%20Lab%20H2D%200.4%20nozzle%20template%20machine_start_gcode.json"
            ),
        }
        return updated
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None
