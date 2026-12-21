"""Read actual installed Flash Studio system process preset files (not live GUI state)."""
import json,hashlib,re
from pathlib import Path
from .source_settings import _EXCLUDED
META={"type","from","setting_id","instantiation","inherits","compatible_printers","compatible_printers_condition","is_custom_defined","name","print_settings_id","version","description","filename_format"}
def read_installed(target,profile=None):
    if target.get("name")!="Flash Studio Desktop" or target.get("version") not in {"1.7.24","1.7.25"}:
        raise ValueError("Installed process preset reader qualified only for Flash Studio Desktop 1.7.24 and 1.7.25")
    root=(Path(target["installation_root"])/"resources"/"profiles"/"Flashforge"/"process").resolve(strict=True)
    files=sorted(root.glob("*.json"))
    if profile is not None:
        files=[p for p in files if p.name==profile]
        if len(files)!=1:raise ValueError("Choose an exact installed process preset filename")
    values={};provenance={};profiles=[]
    for path in files:
        if not path.resolve().is_relative_to(root) or path.stat().st_size>2*1024*1024:continue
        raw=path.read_bytes()
        data=json.loads(raw.decode("utf-8-sig"))
        if data.get("type")!="process":continue
        profiles.append(path.name)
        for key,value in data.items():
            if key in META or _EXCLUDED.search(key) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*",key):continue
            if not isinstance(value,(str,int,float,bool,list)) or value is None:continue
            if key not in values:
                values[key]=value
                provenance[key]={"profile":path.name,"sha256":hashlib.sha256(raw).hexdigest()}
    if not values:raise ValueError("No original process preset values found")
    return {"status":"verified","method":"installed_native_process_preset_read","scope":"saved_system_process_presets","saved_values":values,"provenance":provenance,"profiles":profiles,"limitations":["Original installed system preset values, not effective live project values. With no selected profile each key is a representative value from an identified preset; no inheritance or write claim."]}
