"""Prusa native saved INI copy; no printer or GUI mutation."""
from pathlib import Path
import configparser
import decimal
import uuid
import jsonschema
from . import native_cli as native
from .native_exports import _publish

INTS={"perimeters","top_solid_layers","bottom_solid_layers","skirts","support_material_threshold","infill_every_layers"}
PERCENT={"fill_density"}
KEYS=set("""layer_height first_layer_height perimeters fill_density top_solid_layers bottom_solid_layers
perimeter_speed external_perimeter_speed infill_speed solid_infill_speed top_solid_infill_speed
travel_speed bridge_speed gap_fill_speed small_perimeter_speed first_layer_speed support_material_speed
support_material_interface_speed skirts skirt_distance brim_width fill_angle support_material_threshold
support_material_spacing support_material_angle infill_every_layers bridge_flow_ratio perimeter_acceleration
infill_acceleration travel_acceleration elefant_foot_compensation""".split())
PROPERTIES={k:({"type":"string","pattern":r"^(100|[0-9]{1,2})(\.[0-9]+)?%$"} if k in PERCENT else
               {"type":"integer" if k in INTS else "number","minimum":0,"maximum":100000}) for k in KEYS}
PROPERTIES.update({'extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'first_layer_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'perimeter_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'external_perimeter_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'infill_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'solid_infill_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'top_infill_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'support_material_extrusion_width': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'infill_overlap': {'type': 'string', 'pattern': '^(100|[0-9]{1,2})(\\.[0-9]+)?%$'}, 'min_skirt_length': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'support_material_contact_distance': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'support_material_bottom_contact_distance': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'support_material_xy_spacing': {'type': 'string', 'pattern': '^(100|[0-9]{1,2})(\\.[0-9]+)?%$'}, 'support_material_interface_layers': {'type': 'integer', 'minimum': 0, 'maximum': 100000}, 'support_material_interface_spacing': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'filament_density': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'filament_diameter': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'filament_cost': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'filament_max_volumetric_speed': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'retract_length': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'retract_speed': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'deretract_speed': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'retract_lift': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'retract_before_travel': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'max_print_speed': {'type': 'number', 'minimum': 0, 'maximum': 100000}, 'max_volumetric_speed': {'type': 'number', 'minimum': 0, 'maximum': 100000}})
CHANGES={"type":"object","properties":PROPERTIES,"additionalProperties":False,"minProperties":1}
def parse(p):
    c=configparser.ConfigParser(interpolation=None,strict=False)
    c.read_string("[native]\n"+p.read_text(encoding="utf-8-sig"))
    return dict(c["native"])
def equivalent(actual,expected):
    if actual is None:return False
    a,b=str(actual),str(expected)
    if a==b:return True
    if a.endswith("%")!=b.endswith("%"):return False
    try:return decimal.Decimal(a.rstrip("%"))==decimal.Decimal(b.rstrip("%"))
    except decimal.InvalidOperation:return False
def configure(target,source,output,changes,workspace):
    jsonschema.validate(changes,CHANGES)
    if native._target_mode(target)!="prusa" or target.get("version")!="2.9.7":
        raise ValueError("Prusa saved profile write is currently qualified only for 2.9.7")
    root=Path(workspace).resolve();src=Path(source).resolve(strict=True);out=Path(output).resolve()
    if src.suffix.lower()!=".ini" or out.suffix.lower()!=".ini" or not src.is_file() or src.stat().st_size>16*1024*1024:
        raise ValueError("Expected bounded native INI input and output")
    if not src.is_relative_to(root) or not out.is_relative_to(root) or out.exists() or src==out:
        raise ValueError("Use a workspace-owned input and fresh workspace output")
    old=parse(src);pre=native._sha256(src)
    if any(k not in old for k in changes):raise ValueError("Requested setting is absent in source")
    if any(equivalent(old[k],v) for k,v in changes.items()):raise ValueError("Each requested setting must actually change")
    run=root/"native-evidence"/uuid.uuid4().hex;run.mkdir(parents=True)
    exe=Path(target["path"]).resolve(strict=True);console=exe.with_name("prusa-slicer-console.exe")
    if console.is_file():exe=console
    datadir=run/"datadir";datadir.mkdir()
    result={"status":"failed","scope":"saved_native_profile","method":"native_prusa_cli_profile_save",
            "requested_changes":changes,"requested_effects_verified":False,"input_unchanged":False,
            "gui_session_modified":False}
    def save(inp,dest,opts,label):
        argv=[str(exe),"--datadir",str(datadir),"--load",str(inp)]+opts+["--save",str(dest)]
        result["execution"]=native._execute(argv,run,label,60)
        if result["execution"]["status"]!="completed" or not dest.is_file():raise ValueError("Native profile save failed")
        return parse(dest)
    try:
        baseline=run/"baseline.ini";staged=run/"changed.ini";reopened=run/"reopened.ini"
        normalized=save(src,baseline,[],"baseline")
        opts=[x for k,v in changes.items() for x in ("--"+k.replace("_","-"),str(v))]
        changed=save(src,staged,opts,"change")
        again=save(staged,reopened,[],"reopen")
        result["input_unchanged"]=native._sha256(src)==pre
        if not result["input_unchanged"] or changed!=again or any(not equivalent(again.get(k),v) for k,v in changes.items()):
            raise ValueError("Native requested value/reopen/source verification failed")
        if {k:v for k,v in normalized.items() if k not in changes}!={k:v for k,v in again.items() if k not in changes}:
            raise ValueError("Unrelated normalized settings changed")
        out.parent.mkdir(parents=True,exist_ok=True)
        result["artifact"]=_publish(reopened,out)
        result.update(status="verified",requested_effects_verified=True,applied_settings={k:again[k] for k in changes},
                      effective_values={k:again[k] for k in changes},native_reopen_verified=True)
    except (OSError,ValueError,configparser.Error,RuntimeError) as e:result["error"]=str(e)
    return result
