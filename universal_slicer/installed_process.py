'''Read shipped system process presets, without claiming effective GUI state.'''
import configparser, hashlib, json, re
from pathlib import Path
from .source_settings import _EXCLUDED, CATALOG_PATH
META={"type","settings_id","from","setting_id","instantiation","inherits","compatible_printers","compatible_printers_condition","is_custom_defined","name","print_settings_id","version","description","filename_format","id","base_id","system_name","alias","aliases","renamed_from","compatible_prints","compatible_prints_condition","different_settings_to_system","printer_model","printer_variant","printer_technology"}
QUALIFIED={
 "Anycubic Slicer Next":{"2.0.0.7"},"Bambu Studio":{"02.09.02.65"},
 "ElegooSlicer":{"1.5.3.5"},"Flash Studio Desktop":{"1.7.24","1.7.25","1.7.26"},
 "OrcaSlicer":{"2.5.4","2.5.5"},"PrusaSlicer":{"2.9.8"},
 "QIDI Studio":{"02.07.02.73"},"Snapmaker Orca":{"2.4.3"}}
def _nonfinite(value):
    return isinstance(value,float) and (value!=value or value==float("inf") or value==float("-inf"))
def _eligible(key,value):
    if _nonfinite(value) or isinstance(value,list) and any(_nonfinite(v) for v in value):
        return False
    return (key not in META and not key.endswith("_settings_id") and
            not _EXCLUDED.search(key) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*",key)
            and (isinstance(value,(str,int,float,bool)) or
                 isinstance(value,list) and all(isinstance(v,(str,int,float,bool)) for v in value)))
def _json_presets(root,target):
    # Keep legacy Flashforge filenames addressable; other preset identities are vendor-qualified.
    # Preserve the representative values selected from top-level presets.
    paths=sorted(root.glob("*/process/**/*.json"), key=lambda p:(len(p.relative_to(root).parts),p))
    for path in paths:
        if not path.resolve().is_relative_to(root) or path.stat().st_size>2*1024*1024:continue
        raw=path.read_bytes()
        try:data=json.loads(raw.decode("utf-8-sig"))
        except (ValueError,UnicodeError):continue
        if not isinstance(data,dict) or data.get("type")!="process":continue
        key=path.relative_to(root).as_posix()
        if target["name"]=="Flash Studio Desktop" and path.parent==root/"Flashforge"/"process":
            key=path.name
        yield key,path,raw,data
    if (target["name"], target["version"]) == ("OrcaSlicer", "2.5.5"):
        from .orca_cache import process_entries
        for path in sorted(root.glob("*.opc")):
            if not path.resolve().is_relative_to(root) or not path.is_file():
                continue
            if path.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("Oversized vendor cache")
            raw = path.read_bytes()
            for subpath, data in process_entries(raw, path.stem):
                yield path.name + "#" + subpath, path, raw, data


def _prusa_presets(root,target):
    catalog=json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
    declared=next(v["settings"] for v in catalog.values() if v["name"]==target["name"] and v["version"]==target["version"])
    for path in sorted(root.glob("*.ini")):
        if not path.resolve().is_relative_to(root) or path.stat().st_size>8*1024*1024:continue
        raw=path.read_bytes()
        parser=configparser.ConfigParser(interpolation=None,strict=False)
        try:parser.read_string(raw.decode("utf-8-sig"))
        except (ValueError,UnicodeError,configparser.Error):continue
        for section in parser.sections():
            if section.startswith("print:"):
                yield path.name+"#"+section,path,raw,{k:v for k,v in parser[section].items() if k in declared}
def read_installed(target,profile=None):
    if target.get("version") not in QUALIFIED.get(target.get("name"),set()):
        raise ValueError("Installed process preset reader not yet qualified for this exact slicer/version")
    root=(Path(target["installation_root"])/"resources"/"profiles").resolve(strict=True)
    rows=_prusa_presets(root,target) if target["name"]=="PrusaSlicer" else _json_presets(root,target)
    values={};provenance={};profiles=[];digests={}
    for selector,path,raw,data in rows:
        if profile is not None and selector!=profile:continue
        profiles.append(selector)
        if path not in digests:
            digests[path]=hashlib.sha256(raw).hexdigest()
        digest=digests[path]
        for key,value in data.items():
            if _eligible(key,value) and key not in values:
                values[key]=value
                provenance[key]={"profile":selector,"path":path.relative_to(root).as_posix(),"sha256":digest}
    if profile is not None and len(profiles)!=1:raise ValueError("Choose an exact installed process preset selector")
    if not values:raise ValueError("No original process preset values found")
    return {"status":"verified","method":"installed_native_process_preset_read","scope":"saved_system_process_presets","saved_values":values,"provenance":provenance,"profiles":profiles,"limitations":["Original installed system preset values, not effective live project values. With no selected profile each key is a representative value from an identified preset; no inheritance or write claim. Preset selectors are vendor-qualified or file#section."]}
