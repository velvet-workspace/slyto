"""Exact-release, source-declared setting facts; not installed-engine capability proof.

The offline generator consumes pinned upstream PrintConfig.cpp files, extracting
literal registration metadata only. It neither imports upstream implementation
nor executes C++ or interprets conditional/dynamic defaults. The existing MCP
capability tool uses the retained facts without network access at runtime.
"""
from __future__ import annotations

import argparse
import bisect
from functools import lru_cache
import hashlib
import json
import math
import re
from pathlib import Path

CATALOG_PATH = Path(__file__).with_name("upstream") / "source-settings-catalog.json"
# Names and versions are the exact identifiers emitted by native discovery.
SOURCES = {
    "orca": ("OrcaSlicer", "2.5.2", "OrcaSlicer/OrcaSlicer", "f92a7c065c5718b8ef1baac1cd704df2911238f4", "42a2d1fc"),
    "bambu": ("Bambu Studio", "02.09.02.65", "bambulab/BambuStudio", "v02.09.02.65", "07bca056"),
    "snapmaker": ("Snapmaker Orca", "2.4.2", "Snapmaker/OrcaSlicer", "e8f1aa06d6881c87083fcb79c674479dae22b6a7", "1f9de0b2"),
    "prusa": ("PrusaSlicer", "2.9.7", "prusa3d/PrusaSlicer", "version_2.9.7", "3bd4ae0a"),
    "qidi": ("QIDI Studio", "02.07.02.73", "QIDITECH/QIDIStudio", "403b619d56147160bb883e94f95a7951245bc6d0", "683c4841"),
}
SOURCES.update({'orca254': ('OrcaSlicer', '2.5.4', 'OrcaSlicer/OrcaSlicer', '74449c731fb5ebcbb13dd950aa2016feef83a76c', 'd2c507b24299a777e6cedb5ab5de7fdff3bad456'), 'prusa298': ('PrusaSlicer', '2.9.8', 'prusa3d/PrusaSlicer', '9d6d12461f0ac466fa3f923a266a6ba818ef464a', '3bd4ae0a67d2f4d993b2af3a1bf4574fc294db4f'), 'snapmaker243': ('Snapmaker Orca', '2.4.3', 'Snapmaker/OrcaSlicer', '4e2cec3ab81a332c18b27d05e69ddbc63438189a', '32f6da7a388bb3101ecc6e4b10a27df124027cce')})
SOURCES["orca255"] = ("OrcaSlicer", "2.5.5", "OrcaSlicer/OrcaSlicer", "3c88cf761ea11187b6b7fb48b2e0dd85ddf8a49a", "a114bf9ffd7d367eb8921cfe12c53ab876101dd3")
SOURCES["elegoo1535"] = ("ElegooSlicer", "1.5.3.5", "elegooofficial/ElegooSlicer", "3f1042e9e44c4ad10a721d7c9432c8fe15205202", "90b64eab5e3aeb7bab450a2ee535d41d10cb4205")
_LITERAL = r'"(?:\\.|[^"\\])*"'
# Preserve line/column offsets, and do not treat comment-like text in literals
# as comments or registration-like text in literals as registrations.
_LEX = re.compile(r'R"(?P<raw_delim>[^\s()\\]{0,16})\(.*?\)(?P=raw_delim)"|'
                  + _LITERAL + r"|'(?:\\.|[^'\\])*'|//[^\n]*|/\*.*?\*/", re.S)
_REGISTER = re.compile(r'\badd\s*\(\s*"([A-Za-z_][A-Za-z0-9_-]*)"\s*,\s*(co[A-Za-z0-9_]+)\s*\)')
_STATEMENT = re.compile(r'\s*def\s*->\s*('
                        r'[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^;<>]+>)?)'
                        r'((?:' + _LITERAL + r"|[^;\"']|'(?:\\.|[^'\\])*')*);")
_NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
# No host connection, credential, token, account or command-script metadata.
# These are omitted even from source-only discovery, not just native values.
_EXCLUDED = re.compile(r'(?:password|passwd|secret|credential|api.?key|access.?token|'
                       r'auth.?token|access.?code|print.?host|printhost|api.?token|'
                       r'private.?key|ca.?file|client.?cert|username|user.?name|'
                       r'(?:^|_)(?:before_layer|between_objects|color_change|end_filament|end|layer|pause_print|start_filament|start|template_custom|toolchange|machine_start|machine_end|filament_start|filament_end|change_filament|custom|timelapse)_?gcode(?:$|_)|'
                       r'post_process|postprocess|custom_script|^delete-after-load$)', re.I)


def _strip_comments(source):
    spans = []
    def replace(match):
        value = match.group()
        if value.startswith(("//", "/*")):
            return "".join("\n" if c == "\n" else " " for c in value)
        spans.append((match.start(), match.end()))
        return value
    return _LEX.sub(replace, source), spans


def _literal(value):
    try:
        value = json.loads(value)
    except ValueError:
        return None
    return value if isinstance(value, str) and len(value) <= 100 and all(ord(c) >= 32 for c in value) else None


def _number(value):
    if not re.fullmatch(_NUMBER, value):
        return None
    try:
        number = int(value) if re.fullmatch(r"[+-]?[0-9]+", value) else float(value)
    except (ValueError, OverflowError):
        return None
    try:
        if not math.isfinite(number):
            return None
    except OverflowError:
        return None
    return int(number) if isinstance(number, int) or number.is_integer() else number


def _unique(metadata, key, value):
    """Conflicting literal assignments are ambiguous, never last-wins."""
    if value is not None:
        values = metadata.setdefault(key, [])
        if value not in values:
            values.append(value)


def _literal_vector_default(tail, kind):
    """Explicit nonempty C++ initializer lists for exact nonnullable types.

    Do not interpret expressions, macros, implicit size constructors,
    nullable sentinels, strings, or percent/absolute compound values.
    """
    constructors = {
        "coFloats": "Floats", "coInts": "Ints",
        "coBools": "Bools", "coPercents": "Percents",
    }
    constructor = constructors.get(kind)
    if constructor is None:
        return None
    match = re.fullmatch(
        r'\(\s*new\s+ConfigOption' + constructor
        + r'\s*\{([^{}]*)\}\s*\)', tail)
    if not match:
        return None
    raw = match[1].strip()
    if raw.endswith(","):
        raw = raw[:-1].rstrip()
    if not raw:
        return None
    parts = [part.strip() for part in raw.split(",")]
    if len(parts) > 128 or any(not part for part in parts):
        return None
    result = []
    for part in parts:
        if kind == "coBools":
            if part not in ("true", "false", "0", "1"):
                return None
            result.append(part in ("true", "1"))
            continue
        # Leading-zero integer tokens may be octal in C++; do not guess.
        if re.fullmatch(r'[+-]?0[0-9]+', part):
            return None
        if kind == "coInts" and not re.fullmatch(r'[+-]?[0-9]+', part):
            return None
        value = _number(part)
        if value is None or (kind == "coInts" and not -2147483648 <= value <= 2147483647):
            return None
        result.append(value)
    return result


def _literal_float_or_percent_default(tail, kind):
    """Preserve the native absolute/percentage discriminator, not an effective value."""
    pair = r"\s*(" + _NUMBER + r")\s*,\s*(true|false|0|1)\s*"
    def parse(raw):
        match = re.fullmatch(pair, raw)
        if not match or re.fullmatch(r"[+-]?0[0-9]+", match[1]):
            return None
        number = _number(match[1])
        if number is None:
            return None
        return {"value": number, "percent": match[2] in ("true", "1")}

    if kind == "coFloatOrPercent":
        match = re.fullmatch(r"\(\s*new\s+ConfigOptionFloatOrPercent\s*(?:\(([^()]*)\)|\{([^{}]*)\})\s*\)", tail)
        return parse(match[1] if match[1] is not None else match[2]) if match else None
    if kind != "coFloatsOrPercents":
        return None
    match = re.fullmatch(r"\(\s*new\s+ConfigOptionFloatsOrPercents\s*\{(.*)\}\s*\)", tail, re.S)
    if not match:
        return None
    raw = match[1].strip()
    item = re.compile(r"FloatOrPercent\s*(?:\(([^()]*)\)|\{([^{}]*)\})\s*")
    result = []
    while raw:
        entry = item.match(raw)
        if not entry or len(result) >= 128:
            return None
        value = parse(entry[1] if entry[1] is not None else entry[2])
        if value is None:
            return None
        result.append(value)
        raw = raw[entry.end():].strip()
        if raw:
            if not raw.startswith(","):
                return None
            raw = raw[1:].strip()
    return result or None


def _literal_point_default(tail, kind):
    """Explicit coordinate constructors only; no derived geometry or macros."""
    def point(raw, dimensions):
        parts = [part.strip() for part in raw.split(",")]
        if len(parts) != dimensions or any(re.fullmatch(r"[+-]?0[0-9]+", part) for part in parts):
            return None
        result = []
        for part in parts:
            number = _number(part)
            if number is None:
                return None
            if re.fullmatch(r"[+-]?[0-9]+", part):
                # Unsuffixed decimal C++ integer must fit a signed long long,
                # and conversion to the coordinate's binary64 must be exact.
                if abs(number) > 2**63 - 1 or float(number) != number:
                    return None
            elif number == 0 and any(c in "123456789" for c in re.split(r"[eE]", part)[0]):
                # Do not publish nonzero literals that silently underflow.
                return None
            result.append(number)
        return result

    if kind in ("coPoint", "coPoint3"):
        dimensions = 2 if kind == "coPoint" else 3
        constructor = "Point" if dimensions == 2 else "Point3"
        match = re.fullmatch(
            r"\(\s*new\s+ConfigOption" + constructor
            + r"\s*\(\s*Vec" + str(dimensions) + r"d\s*\(([^()]*)\)\s*\)\s*\)", tail)
        return point(match[1], dimensions) if match else None
    if kind != "coPoints":
        return None
    match = re.fullmatch(r"\(\s*new\s+ConfigOptionPoints\s*\{([^{}]*)\}\s*\)", tail)
    if not match:
        return None
    raw = match[1].strip()
    result = []
    while raw:
        item = re.match(r"Vec2d\s*\(([^()]*)\)\s*", raw)
        if not item or len(result) >= 128:
            return None
        value = point(item[1], 2)
        if value is None:
            return None
        result.append(value)
        raw = raw[item.end():].strip()
        if raw:
            if not raw.startswith(","):
                return None
            raw = raw[1:].strip()
    return result or None


def _metadata(code, end, kind):
    """Only contiguous assignments on the actual registration's def pointer.

    Branches, pointer reassignment, macros and other statements stop extraction.
    A missing field is unknown, not an inferred engine default/constraint.
    """
    values = {}
    enum_values = []
    enum_reset = False
    unknown_default = False
    pos = end
    semicolon = re.match(r'\s*;', code[pos:])
    if not semicolon:
        return {}
    pos += semicolon.end()
    # Limit scanning a malformed or unexpectedly large statement.
    for _ in range(70):
        statement = _STATEMENT.match(code, pos, min(len(code), pos + 18000))
        if not statement:
            break
        pos = statement.end()
        field, tail = statement.groups()
        field = field.strip()
        tail = tail.strip()
        if field in ("sidetext", "category"):
            match = re.fullmatch(r'=\s*(?:L\(\s*)?(' + _LITERAL + r')\s*\)?', tail)
            if match:
                _unique(values, "unit" if field == "sidetext" else "category", _literal(match[1]))
        elif field in ("min", "max"):
            match = re.fullmatch(r'=\s*(' + _NUMBER + r')', tail)
            if match:
                _unique(values, "minimum" if field == "min" else "maximum", _number(match[1]))
        elif field == "mode":
            match = re.fullmatch(r'=\s*(com[A-Za-z0-9_]+)', tail)
            if match:
                _unique(values, "mode_symbol", match[1])
        elif field == "ratio_over":
            match = re.fullmatch(r'=\s*(' + _LITERAL + r')', tail)
            if match:
                _unique(values, "ratio_over", _literal(match[1]))
        elif field == "set_default_value":
            match = re.fullmatch(r'\(\s*new\s+ConfigOption(?:Float|Int|Percent|Bool)\s*\(\s*('
                                 + _NUMBER + r'|true|false)\s*\)\s*\)', tail)
            if match:
                raw = match[1]
                literal = raw == "true" if raw in ("true", "false") else _number(raw)
            else:
                literal = _literal_vector_default(tail, kind)
                if literal is None:
                    literal = _literal_float_or_percent_default(tail, kind)
                if literal is None:
                    literal = _literal_point_default(tail, kind)
            if literal is None:
                unknown_default = True
            else:
                _unique(values, "literal_default", literal)
        elif field == "enum_values":
            match = re.fullmatch(r'\.(?:push_back|emplace_back)\(\s*(' + _LITERAL + r')\s*\)', tail)
            if match:
                literal = _literal(match[1])
                if literal is not None:
                    enum_values.append(literal)
                else:
                    enum_reset = True
            elif re.match(r'\.(?:push_back|emplace_back)\s*\(', tail):
                enum_reset = True
            else:
                match = re.fullmatch(r'=\s*\{\s*((?:' + _LITERAL + r'\s*,?\s*)+)\}', tail)
                if match:
                    enum_reset = enum_reset or bool(enum_values)
                    enum_values = [_literal(v.group()) for v in re.finditer(_LITERAL, match[1])]
        elif field.startswith("set_enum<"):
            # Prusa explicit key/label pairs; labels are not copied.
            enum_values = [_literal(v.group(1)) for v in re.finditer(r'\{\s*(' + _LITERAL + r')\s*,', tail)]
    result = {k: v[0] for k, v in values.items() if len(v) == 1}
    ambiguous = sorted(k for k, v in values.items() if len(v) != 1)
    if unknown_default and "literal_default" in values:
        result.pop("literal_default", None)
        ambiguous = sorted(set(ambiguous) | {"literal_default"})
    if enum_values and not enum_reset and None not in enum_values and len(enum_values) == len(set(enum_values)):
        result["literal_enum_values"] = enum_values
    if ambiguous:
        result["ambiguous_fields"] = ambiguous
    return result


def extract(source):
    code, spans = _strip_comments(source)
    starts = [span[0] for span in spans]
    newlines = [i for i, c in enumerate(code) if c == "\n"]
    rows = {}
    for match in _REGISTER.finditer(code):
        index = bisect.bisect_right(starts, match.start()) - 1
        if index >= 0 and match.start() < spans[index][1]:
            continue
        key, kind = match.groups()
        line = bisect.bisect_left(newlines, match.start()) + 1
        row = {"type": kind, "line": line}
        if "-" in key:
            row["registration_kind"] = "hyphenated_cli_candidate"
        # Only attribute metadata to the conventional def = [this->]add form.
        if re.search(r'\bdef\s*=\s*(?:this\s*->\s*)?$', code[max(0, match.start()-100):match.start()]):
            row.update(_metadata(code, match.end(), kind))
        rows.setdefault(key, []).append(row)
    excluded = sum(bool(_EXCLUDED.search(key)) for key in rows)
    return {
        "registered_key_count": len(rows),
        "excluded_key_count": excluded,
        "settings": {key: declarations for key, declarations in sorted(rows.items()) if not _EXCLUDED.search(key)},
    }


def build(source_dir):
    targets = {}
    for slug, (name, version, repo, ref, prefix) in SOURCES.items():
        data = (Path(source_dir) / (slug + ".cpp")).read_bytes()
        blob = hashlib.sha1(("blob %d\0" % len(data)).encode("ascii") + data, usedforsecurity=False).hexdigest()
        if not blob.startswith(prefix):
            raise ValueError(f"Unexpected source blob for {slug}: {blob}")
        targets[slug] = {"name": name, "version": version,
                         "source": f"https://github.com/{repo}/blob/{ref}/src/libslic3r/PrintConfig.cpp",
                         "git_blob": blob, "sha256": hashlib.sha256(data).hexdigest(),
                         **extract(data.decode("utf-8-sig"))}
    return {"schema": 1, "targets": targets}


@lru_cache(maxsize=1)
def _shared_settings():
    """Read the bundled release facts once. Never consult user presets for bounds."""
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    if catalog.get("schema") != 1:
        raise ValueError("Unsupported source settings catalog schema")
    entries = []
    for name in ("orca255", "bambu", "snapmaker243", "elegoo1535"):
        entry = catalog["targets"][name]
        if (entry["name"], entry["version"]) != SOURCES[name][:2]:
            raise ValueError(f"Catalog target mismatch: {name}")
        entries.append(entry["settings"])
    return tuple(entries)


def shared_bound(key, field):
    """Resolve only unambiguous numeric limits shared by the four pinned catalogs."""
    if field not in ("minimum", "maximum"):
        raise ValueError("Expected a numeric limit")
    values = []
    for settings in _shared_settings():
        rows = settings.get(key, ())
        value = rows[0].get(field) if len(rows) == 1 else None
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"Missing or ambiguous {field} for {key}")
        if values and value != values[0]:
            raise ValueError(f"Conflicting {field} for {key}")
        values.append(value)
    return values[0]


def query_settings(target, query, *, change_properties=None, catalog_path=None):
    """Search source facts for the exact installed identity, with bounded pages."""
    if not isinstance(query, dict) or set(query) - {"query", "keys", "offset", "limit"}:
        raise ValueError("Use settings_catalog query, keys, offset or limit")
    search = query.get("query", "")
    keys = query.get("keys")
    offset = query.get("offset", 0)
    limit = query.get("limit", 50)
    if (not isinstance(search, str) or len(search) > 120 or type(offset) is not int or offset < 0
            or type(limit) is not int or not 1 <= limit <= 100
            or (keys is not None and (not isinstance(keys, list) or not 1 <= len(keys) <= 100
                 or any(not isinstance(k, str) or len(k) > 120 for k in keys)))):
        raise ValueError("Invalid settings_catalog query; limit 1..100, offset >= 0, keys 1..100")
    if keys is not None and len(set(keys)) != len(keys):
        raise ValueError("settings_catalog keys must be unique")
    if search and keys is not None:
        raise ValueError("Choose a substring query or explicit keys, not both")
    identity = {k: target.get(k) for k in ("id", "name", "version")}
    catalog = json.loads(Path(catalog_path or CATALOG_PATH).read_text(encoding="utf-8"))
    if catalog.get("schema") != 1:
        raise ValueError("Unsupported source settings catalog schema")
    matches = [entry for entry in catalog["targets"].values()
               if entry["name"] == identity["name"] and entry["version"] == identity["version"]]
    base = {"target": identity, "scope": "source_declaration_only", "native_read_verified": False,
            "native_write_verified": False, "effective_values_available": False,
            "limitations": ["Literal source registrations and contiguous literal metadata only; "
                            "conditional/generated settings, scope groups, inheritance and dependencies are not resolved.",
                            "Source defaults and bounds are not installed preset/effective values; "
                            "source metadata does not authorize native writes."]}
    if len(matches) != 1:
        return {"status": "unsupported", **base, "reason": "No catalog for this exact slicer/version"}
    entry = matches[0]
    settings = entry["settings"]
    requested = set(keys) if keys is not None else None
    found = [key for key in sorted(settings) if (key in requested if requested is not None else search.casefold() in key.casefold())]
    result = []
    for key in found[offset:offset + limit]:
        row = {"key": key, "declarations": settings[key]}
        # Existing typed write contract is a candidate path, not target-specific proof.
        if target.get("family") == "orca" and key in (change_properties or {}):
            row["existing_process_adapter_scopes"] = change_properties[key].get("x-native-scopes", [])
        result.append(row)
    return {"status": "ok", **base, "source": entry["source"], "git_blob": entry["git_blob"],
            "source_sha256": entry["sha256"], "registered_key_count": entry["registered_key_count"],
            "excluded_key_count": entry["excluded_key_count"], "catalog_key_count": len(settings),
            "matched": len(found), "offset": offset, "limit": limit,
            "next_offset": offset + len(result) if offset + len(result) < len(found) else None,
            "missing_keys": sorted(requested - set(found)) if requested is not None else [],
            "settings": result}

def _safe_serialized_value(value, declarations):
    """Preserve supported native serialization; never expose arbitrary text."""
    kinds = {d["type"] for d in declarations}
    if len(kinds) != 1:
        return False
    kind = next(iter(kinds))
    # Native JSON uses comma-delimited scalar points, x-delimited vector
    # members, and comma-delimited groups of x-delimited members.
    def point(raw, separator, dimensions):
        if not isinstance(raw, str) or len(raw) > 192:
            return False
        parts = raw.split(separator)
        return (len(parts) == dimensions
                and all(len(part) <= 64 and _number(part) is not None for part in parts))

    if kind in ("coPoint", "coPoint3"):
        return point(value, ",", 2 if kind == "coPoint" else 3)
    if kind in ("coPoints", "coPointsGroups"):
        if not isinstance(value, list) or len(value) > 128:
            return False
        if kind == "coPoints":
            return all(point(item, "x", 2) for item in value)
        count = 0
        for group in value:
            if not isinstance(group, str) or len(group) > 8192:
                return False
            members = group.split(",")
            count += len(members)
            if count > 512 or not all(point(item, "x", 2) for item in members):
                return False
        return True
    scalar = {"coFloats": "coFloat", "coInts": "coInt",
              "coBools": "coBool", "coPercents": "coPercent",
              "coFloatsOrPercents": "coFloatOrPercent", "coEnums": "coEnum"}.get(kind, kind)
    vector = scalar != kind
    if vector:
        if not isinstance(value, list) or len(value) > 128:
            return False
        values = value
    else:
        values = [value]
    enums = [set(d["literal_enum_values"]) for d in declarations if "literal_enum_values" in d]
    for item in values:
        if scalar == "coEnum":
            if not isinstance(item, str) or len(enums) != len(declarations) or not all(item in options for options in enums):
                return False
        elif scalar == "coBool":
            if type(item) is bool:
                continue
            if type(item) not in (int, str) or str(item) not in ("0", "1", "true", "false"):
                return False
        elif scalar in ("coFloat", "coInt", "coPercent", "coFloatOrPercent"):
            if type(item) not in (int, float, str):
                return False
            raw = str(item)
            if len(raw) > 64:
                return False
            if scalar in ("coPercent", "coFloatOrPercent") and raw.endswith("%"):
                raw = raw[:-1]
            if scalar == "coInt" and not re.fullmatch(r"[+-]?[0-9]+", raw):
                return False
            if _number(raw) is None:
                return False
        else:
            return False
    return scalar in ("coEnum", "coBool", "coFloat", "coInt", "coPercent", "coFloatOrPercent")


def join_native_settings(source_page, values):
    """Join exact source declarations to a successful native saved-project export.

    The caller must supply values from the freshly verified native artifact.
    Source bounds/defaults are not validation of a stored or effective value.
    Unknown and arbitrary string/command values are not returned inline.
    """
    if source_page.get("status") != "ok":
        return source_page
    if not isinstance(values, dict):
        raise ValueError("Native export must contain a settings mapping")
    rows = []
    for source in source_page["settings"]:
        key = source["key"]
        row = dict(source)
        if key not in values:
            row["native_readback"] = "not_exported"
        elif _safe_serialized_value(values[key], source["declarations"]):
            row.update(native_readback="value_returned", native_serialized_value=values[key])
        else:
            row["native_readback"] = "value_not_returned"
        rows.append(row)
    return {**source_page, "scope": "native_saved_project_settings_export",
            "native_read_verified": any(r["native_readback"] != "not_exported" for r in rows),
            "native_write_verified": False, "effective_values_available": False, "settings": rows,
            "native_exported_key_count": sum(r["native_readback"] != "not_exported" for r in rows),
            "inline_value_count": sum(r["native_readback"] == "value_returned" for r in rows),
            "limitations": source_page["limitations"] + [
                "Read verification means only the native saved-project export emitted the requested key.",
                "Only recognized numeric, boolean, coordinate and literal enum values are returned inline; other values remain in the native artifact.",
                "No runtime effective values, GUI state, inheritance resolution or write validation."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("--output", type=Path, default=CATALOG_PATH)
    args = parser.parse_args()
    catalog = build(args.source_dir)
    args.output.write_text(json.dumps(catalog, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n", encoding="utf-8")
    for slug, target in catalog["targets"].items():
        print(slug, target["registered_key_count"], len(target["settings"]), target["excluded_key_count"])
