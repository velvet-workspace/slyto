"""Evidence-backed local coverage, distinct from upstream source inventories."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import hashlib
import configparser
import json
import jsonschema
import re

from .source_settings import CATALOG_PATH, _safe_serialized_value, _EXCLUDED
from .generate_matrix import assess

QUERY_SCHEMA = {"type":"object","properties":{
    "slicer_id":{"type":"string"},"view":{"enum":["summary","components","operations","settings","official"]},
    "include_legacy":{"type":"boolean","default":False},"query":{"type":"string","maxLength":120},"offset":{"type":"integer","minimum":0},
    "limit":{"type":"integer","minimum":1,"maximum":100}},"additionalProperties":False}


def setting_evidence(receipts, keys, workspace, declarations=None):
    """Only explicit native value reads and verified requested writes count."""
    reads, writes, failed = set(), set(), set()
    for row in receipts:
        name, v = row.get("tool"), row.get("result", {})
        if name not in {"get_config_values","project_export_settings","profile_process_inspect",
                        "profile_process_configure_copy","project_configure_copy","prusa_profile_configure_copy","installed_process_profile_read"}:
            continue
        proof, _ = assess(row, workspace, source=name=="get_config_values")
        if not proof:
            continue
        if proof.get("operation_verified"):
            if name == "get_config_values":
                reads.update(v.get("values", {}))
            elif name == "project_export_settings":
                reads.update(x["key"] for x in v.get("settings_readback", {}).get("settings", [])
                             if x.get("native_readback") == "value_returned")
                # A native export can prove more keys than the original selected
                # readback page. Recheck the exact artifact hash, never source defaults.
                if declarations and v.get("status")=="verified" and v.get("input_unchanged") is True:
                    try:
                        artifact=v["artifact"]
                        path=Path(artifact["path"])
                        raw=path.read_bytes()
                        if hashlib.sha256(raw).hexdigest()==artifact["sha256"]:
                            text=raw.decode("utf-8-sig")
                            if path.suffix.lower()==".ini":
                                parser=configparser.ConfigParser(interpolation=None,strict=False)
                                parser.read_string("[native_profile]\n"+text)
                                vals=dict(parser["native_profile"])
                            else:
                                vals=json.loads(text)
                            if isinstance(vals,dict):
                                reads.update(k for k in keys & vals.keys()
                                             if _safe_serialized_value(vals[k],declarations[k]))
                    except (OSError,ValueError,KeyError,TypeError,configparser.Error):
                        pass
            elif name == "installed_process_profile_read":
                reads.update(v.get("saved_values", {}))
            elif name in {"profile_process_inspect","profile_process_configure_copy","prusa_profile_configure_copy"}:
                reads.update(v.get("effective_values", {}))
            if name in {"project_configure_copy","profile_process_configure_copy","prusa_profile_configure_copy"} and v.get("requested_effects_verified") is True:
                writes.update(set(v.get("requested_changes", {})) & set(v.get("applied_settings", {})))
        elif proof.get("execution_attempted"):
            failed.update(v.get("requested_changes", {}))
    return reads & keys, writes & keys, failed & keys


def runtime_setting_evidence(receipts, workspace):
    """Native profile evidence; failed attempts never imply exposed keys."""
    rows = [r for r in receipts if r.get("tool") in
            {"profile_process_inspect", "profile_process_configure_copy", "prusa_profile_configure_copy", "installed_process_profile_read"}]
    keys = set()
    for row in rows:
        result = row.get("result", {})
        for field in ("effective_values", "requested_changes", "applied_settings", "saved_values"):
            values = result.get(field, {})
            if isinstance(values, dict):
                keys.update(k for k in values if isinstance(k, str)
                            and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", k)
                            and not _EXCLUDED.search(k))
    return setting_evidence(rows, keys, workspace)


def runtime_setting_keys(receipts, workspace):
    """Only verified native profile keys; never claim full source inventory."""
    reads, writes, _ = runtime_setting_evidence(receipts, workspace)
    return reads | writes


def catalog_setting_evidence(receipts, workspace, declarations=None):
    """Keep exact native runtime proof when a lexical source catalog is incomplete."""
    source_keys = set(declarations or {})
    runtime_read, runtime_write, runtime_failed = runtime_setting_evidence(receipts, workspace)
    runtime_keys = runtime_read | runtime_write
    if declarations is None:
        read, write, failed = setting_evidence(receipts, runtime_keys, workspace)
    else:
        read, write, failed = setting_evidence(receipts, source_keys, workspace, declarations)
        runtime_only = runtime_keys - source_keys
        if runtime_only:
            rr, rw, rf = setting_evidence(receipts, runtime_only, workspace)
            read |= rr
            write |= rw
            failed |= rf
    failed |= runtime_failed
    return source_keys, runtime_keys, read, write, failed


# One stable native behavior per ID; aliases share an ID. Saved scope is
# explicit and never implies unsaved GUI parity. Composite handlers are omitted
# until their constituent behavior is independently identified and proved.
COMPONENT_ROUTES = {
    "project.open.saved": {"control": ("project_open_copy","load_project")},
    "project.import.model.saved": {"control": ("load_model",)},
    "project.save.copy": {"control": ("save_project","export_3mf")},
    "project.export.stl": {"control": ("project_export_stl","export_stl")},
    "project.object.geometry.saved": {"read": ("get_object_info","mesh_inspect_native")},
    "project.scene.saved": {"read": ("get_scene_info","project_read_state")},
    "project.object.rotate.saved": {"control": ("rotate_object",)},
    "project.object.scale.saved": {"control": ("scale_object",)},
    "project.object.drop_to_bed.saved": {"control": ("drop_to_bed",)},
    "project.object.place_on_face.saved": {"control": ("project_place_on_face_copy",)},
    "project.paint.saved": {"read": ("project_paint_inspect",), "control": ("project_paint_copy",)},
    "project.material_slots.saved": {"read": ("project_materials_inspect",), "control": ("project_filament_configure_copy",)},
    "project.preview.render": {"read": ("project_render_preview",)},
    "project.slice.gcode": {"control": ("slice_local",)},
}

def scoped_components(receipts, workspace):
    """Recover native component identities from already verified exact-target effects."""
    found={}
    def add(key, direction):
        row=found.setdefault(key,{"key":key,"kind":"scoped_setting" if key.startswith("setting:") else "native_function",
                                  "read_verified":False,"control_verified":False})
        row[direction+"_verified"]=True
    def safe(k):
        return isinstance(k,str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*",k) and not _EXCLUDED.search(k)
    def settings(prefix,values,direction):
        if isinstance(values,dict):
            for k in values:
                if safe(k):add(prefix+k,direction)
    def artifact_ok(v):
        try:
            a=v["artifact"];p=Path(a["path"])
            return p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==a["sha256"]
        except (OSError,ValueError,TypeError,KeyError):return False
    relevant={"project_scoped_configure_copy","project_filament_configure_copy","project_materials_inspect","project_transform_copy"}
    for r in receipts:
        name=r.get("tool")
        if name not in relevant:continue
        proof,_=assess(r,workspace,False)
        if not proof or not proof.get("operation_verified"):continue
        v=r.get("result",{})
        if name=="project_materials_inspect":
            for k,val in (v.get("saved_material_values") or {}).items():
                if safe(k) and isinstance(val,dict) and val.get("present") is True and val.get("value") is not None:
                    add("setting:"+k,"read")
            continue
        if not v.get("requested_effects_verified") or not artifact_ok(v):continue
        if name=="project_scoped_configure_copy" and v.get("source_unchanged") and v.get("native_reopen_verified"):
            for o in v.get("requested_objects",[]):
                settings("setting:object.saved/",o.get("changes"),"control")
                for part in o.get("parts",[]):
                    settings("setting:part.saved/",part.get("changes"),"control")
                if v.get("preserved_unmodified_height_ranges") is True:
                    for h in o.get("height_ranges",[]):
                        settings("setting:height_range.saved/",h.get("settings"),"control")
        elif name=="project_filament_configure_copy" and v.get("source_unchanged") and v.get("native_reopen_verified"):
            settings("setting:",v.get("verified_fields"),"control")
        elif name=="project_transform_copy" and v.get("input_unchanged") and (v.get("requested_effect_check") or {}).get("passed"):
            ops=v.get("requested_operations",{})
            if ops.get("scale",1)!=1:add("native:project.object.scale.saved","control")
            if any(ops.get("rotate_deg",[])):add("native:project.object.rotate.saved","control")
    return list(found.values())


def component_rows(read, write, op_rows, extra_exposed=(), scoped=()):
    """A setting is one native key, not one handler, receipt or alias."""
    rows = [{"key":"setting:"+k, "kind":"setting", "read_verified":k in read,
             "control_verified":k in write}
            for k in sorted(read | write | set(extra_exposed))]
    # Only positive exact-target results establish these narrow routes; generic
    # native actions, unsupported targets and source-only candidates earn no credit.
    proven = {r["name"] for r in op_rows if r["status"] in {"verified","partial"}}
    for key, directions in COMPONENT_ROUTES.items():
        rd=bool(proven.intersection(directions.get("read",())))
        wr=bool(proven.intersection(directions.get("control",())))
        if rd or wr:
            rows.append({"key":"native:"+key,"kind":"native_function","read_verified":rd,"control_verified":wr})
    merged={row["key"]:row for row in rows}
    for row in scoped:
        old=merged.setdefault(row["key"],dict(row))
        for field in ("read_verified","control_verified"):
            old[field]=bool(old[field] or row[field])
    return list(merged.values())

def experimental_history(roots):
    """Historical alpha workflow journals, separate from stock target receipts."""
    rows = []
    for root in roots:
        for path in sorted(root.glob("*/receipts.jsonl")):
            try:
                data = path.read_bytes()
                entries = [json.loads(line) for line in data.decode("utf-8-sig").splitlines() if line.strip()]
                states = [x["result"]["native"] for x in entries if x["tool"]=="read"
                          and x["args"].get("action")=="app_state" and x["result"].get("status")=="ok"]
                versions = {x.get("version") for x in states if x.get("ready")}
                if len(versions)!=1 or None in versions:
                    continue
                verified = set()
                for x in entries:
                    v = x["result"]
                    if x["tool"]=="read" and v.get("status")=="ok" and isinstance(v.get("native"),dict):
                        verified.add("orca_experimental_read")
                    if x["tool"]=="write" and v.get("status")=="verified" and v.get("native",{}).get("readback"):
                        verified.add("orca_experimental_write")
                    if x["tool"]=="slice" and v.get("status")=="verified" and v.get("printer_sent") is False:
                        artifact = v.get("artifact",{})
                        file = Path(artifact.get("path") or x["args"].get("output",""))
                        if file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest()==artifact.get("sha256"):
                            verified.add("orca_experimental_slice")
                rows.append({"version":next(iter(versions)), "operations":sorted(verified),
                             "journal_sha256":hashlib.sha256(data).hexdigest(),
                             "scope":"historical experimental journal; not stock slicer coverage"})
            except (OSError, ValueError, KeyError, TypeError):
                continue
    return rows


def experimental_component_inventory(roots):
    """Verified native official MCP identities, distinct from stable slicer versions."""
    targets={}
    for root in roots:
        for path in sorted(root.glob("*/receipts.jsonl")):
            try:
                entries=[json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
                versions={x["result"]["native"]["version"] for x in entries if x.get("tool")=="read" and x.get("args",{}).get("action")=="app_state" and x.get("result",{}).get("native",{}).get("ready") and x["result"]["native"].get("version")}
                if len(versions)!=1:continue
                version=next(iter(versions));rows=targets.setdefault(version,{})
                def add(key,direction):
                    row=rows.setdefault(key,{"key":key,"kind":"setting" if key.startswith("setting:") else "native_function","read_verified":False,"control_verified":False})
                    row[direction+"_verified"]=True
                def items(data,scope,direction,wanted=None):
                    for item in data.get("items",[]):
                        k=item.get("key")
                        if not isinstance(k,str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*",k) or _EXCLUDED.search(k):continue
                        if wanted is not None and k not in wanted:continue
                        if item.get("value") is None and item.get("effective") is None:continue
                        add("setting:"+scope+"/"+k,direction)
                for x in entries:
                    a=x.get("args",{});r=x.get("result",{});action=a.get("action");n=r.get("native",{})
                    if x.get("tool")=="read" and r.get("status")=="ok":
                        category=a.get("category","process")
                        if action=="settings_list" and category in {"process","printer","filament"}:items(n,category,"read")
                        elif action=="settings_get":
                            scope=a["target"] if a.get("target") in {"object","part","height_range"} else category
                            items(n,scope,"read",set(a.get("keys",[])))
                        elif action in {"project_get_settings","plate_get_settings"}:items(n,"project" if action=="project_get_settings" else "plate","read",set(a.get("keys",[])))
                        elif action=="object_list" and n.get("plates"):
                            objects=[o for p in n["plates"] for o in p.get("objects",[])]
                            if any("name" in o for o in objects):add("native:object.name","read")
                            if any("size" in o or "bbox" in o for o in objects):add("native:object.geometry","read")
                            if any(isinstance(o.get("parts"),list) and o["parts"] for o in objects):add("native:object.parts","read")
                            if any(isinstance(o.get("instances"),list) and o["instances"] for o in objects):add("native:object.instances","read")
                        elif action=="plate_list" and n.get("items"):
                            if any("name" in o for o in n["items"]):add("native:plate.name","read")
                            if any("locked" in o for o in n["items"]):add("native:plate.locked","read")
                        elif action=="preset_list" and isinstance(n.get("items"),list):add("native:preset.list."+category,"read")
                    elif x.get("tool")=="write" and r.get("status")=="verified" and isinstance(n.get("readback"),dict):
                        if action=="settings_set":
                            for direction in ("read","control"):items(n["readback"],a["target"] if a.get("target") in {"object","part","height_range"} else "process",direction,set(a.get("values",{})))
                        elif action=="object_set_height_ranges":
                            for direction in ("read","control"):add("native:object.height_ranges",direction)
                        elif action in {"object_rename","plate_rename","plate_lock"}:
                            key={"object_rename":"native:object.name","plate_rename":"native:plate.name","plate_lock":"native:plate.locked"}[action]
                            for direction in ("read","control"):add(key,direction)
                    elif x.get("tool")=="slice" and r.get("status")=="verified" and r.get("printer_sent") is False:
                        artifact=r.get("artifact",{});f=Path(artifact.get("path",""))
                        if f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest()==artifact.get("sha256"):
                            add("native:plate.slice","control");add("native:project.export.gcode","control");add("native:plate.slice.statistics","read")
            except (OSError,ValueError,KeyError,TypeError,AttributeError):continue
    return {version:sorted(rows.values(),key=lambda r:r["key"]) for version,rows in targets.items() if rows}


def partition_installations(installations):
    """One known newest numeric stable release per product; unknown versions remain visible.
    Experimental inventory is handled separately; exact legacy IDs remain queryable.
    Unversioned duplicates are not active when a known release exists.
    """
    groups = {}
    for target in installations:
        groups.setdefault(target["name"].casefold(), []).append(target)
    current, legacy = [], []
    for group in groups.values():
        known = [x for x in group if re.fullmatch(r"\d+(?:\.\d+)+", str(x.get("version","")))]
        unknown = [x for x in group if x not in known]
        if known:
            def rank(x):
                version = tuple(int(i) for i in x["version"].split("."))
                return (version, x.get("version_source")=="windows_uninstall_registry", x["id"])
            selected = max(known,key=rank)
            current.append(selected)
            legacy.extend(x for x in known if x is not selected)
            legacy.extend(unknown)
        else:
            current.extend(unknown)
    return current, legacy


def coverage(service, operations, args):
    jsonschema.validate(args, QUERY_SCHEMA)
    view = args.get("view","summary")
    if view in {"components","operations","settings"} and not args.get("slicer_id"):
        raise ValueError("Select an exact slicer_id for detailed coverage")
    names = {n for group in operations.values() for n in group}
    # Alpha has its own exact version history, not stock operations.
    stock_names = {n for n in names if not n.startswith("orca_experimental_")}
    service.refresh_receipts()
    inventory = service.discover() if service.inventory is None else service.inventory
    sources = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["targets"]
    official = json.loads(CATALOG_PATH.with_name("official-orca-command-map.json").read_text(encoding="utf-8"))
    def page(rows):
        query = args.get("query","").casefold()
        rows = [x for x in rows if query in str(x.get("key",x.get("name",""))).casefold()]
        offset, limit = args.get("offset",0), args.get("limit",50)
        return {"total":len(rows),"rows":rows[offset:offset+limit],
                "next_offset":offset+limit if offset+limit<len(rows) else None}
    if view=="official":
        return {"status":"ok","view":view,"scope":"source-only mapping; related operations are not parity",
                **page([{"name":x["name"],"group":x["group"],"related_operations":x.get("related_existing_tools",[]),
                         "status":"mapped"} for x in official["commands"]])}
    summaries=[]
    union=set()
    active, legacy = partition_installations(inventory["installations"])
    selected = inventory["installations"] if args.get("slicer_id") or args.get("include_legacy") else active
    for target in selected:
        if args.get("slicer_id") and target["id"]!=args["slicer_id"]:
            continue
        cat=service.catalog(target["id"])
        mapped={x["name"]:x for x in cat["tools"]+cat["additional_capabilities"]}
        rows=[]
        for name in sorted(stock_names):
            x=mapped.get(name,{})
            verification=x.get("verification_state")
            state=("partial" if x.get("evidence") and (x.get("status")=="partial" or verification=="verified_with_failures")
                   else "verified" if x.get("evidence") else "failed" if verification=="executed_failed" else "mapped")
            rows.append({"name":name,"status":state,"evidence_count":len(x.get("evidence",[])),
                         "failure_count":len(x.get("failed_attempts",[])), "scope":x.get("capability_scope","target_or_service"),
                         "limitations":x.get("limitations",[])})
        counts=Counter(x["status"] for x in rows)
        union.update(x["name"] for x in rows if x["status"] in {"verified","partial"})
        entry=next((x for x in sources.values() if (x["name"],x["version"])==(target["name"],target["version"])),None)
        receipts=[r for r in service.receipts if (r.get("slicer_id"),r.get("version"))==(target["id"],target["version"])]
        source_keys, runtime_keys, read, write, failed = catalog_setting_evidence(
            receipts, service.workspace, entry["settings"] if entry else None)
        keys = source_keys | runtime_keys
        summary={"slicer_id":target["id"],"name":target["name"],"version":target["version"],
                 "operations":{"total":len(rows),**{k:counts[k] for k in ("verified","partial","failed","mapped")},
                               "with_evidence":counts["verified"]+counts["partial"]},
                 "settings":{"catalog_available":entry is not None,"mapped":len(source_keys) if entry else None,
                             "runtime_mapped":len(runtime_keys) if entry is None else None,
                             "runtime_only_verified":len((read|write)-source_keys) if entry else None,
                             "read_verified":len(read),"write_verified":len(write),"write_failed":len(failed),
                             "write_mixed":len(write & failed),"write_unresolved":len(failed - write),
                             "excluded":entry["excluded_key_count"] if entry else None}}
        extra = set()
        if target["name"]=="PrusaSlicer" and target["version"]=="2.9.7" and "prusa_profile_configure_copy" in names:
            from .prusa_profile import PROPERTIES
            extra = set(PROPERTIES) & keys
        components = component_rows(read,write,rows,extra,scoped_components(receipts,service.workspace))
        summary["components"] = {"exposed":len(components),
                                 "read_verified":sum(c["read_verified"] for c in components),
                                 "control_verified":sum(c["control_verified"] for c in components)}
        summary["inventory_complete"] = False
        summaries.append(summary)
        if view=="components":
            return {"status":"ok","view":view,"target":summary,**page(components)}
        if view=="operations":
            return {"status":"ok","view":view,"target":summary,**page(rows)}
        if view=="settings":
            settings=[{"key":k,"mapping":"source" if k in source_keys else "runtime","read":"verified" if k in read else "mapped",
                       "write":"partial" if k in write and k in failed else "verified" if k in write else "failed" if k in failed else "mapped"} for k in sorted(keys)]
            return {"status":"ok","view":view,"target":summary,**page(settings),
                    "failed_only":page([{"key":k,"mapping":"attempted","read":"unverified","write":"failed"} for k in sorted(failed-keys)])}
    for version,components in experimental_component_inventory([service.workspace]+service.evidence_roots).items():
        sid="orca-official-experimental:"+version
        if args.get("slicer_id") and args["slicer_id"]!=sid:continue
        c={"exposed":len(components),"read_verified":sum(x["read_verified"] for x in components),"control_verified":sum(x["control_verified"] for x in components)}
        settings=[x for x in components if x["kind"]=="setting"]
        row={"slicer_id":sid,"name":"OrcaSlicer (official experimental)","version":version,"components":c,"inventory_complete":False,
             "settings":{"read_verified":sum(x["read_verified"] for x in settings),"write_verified":sum(x["control_verified"] for x in settings)},
             "operations":{"with_evidence":sum(x["kind"]!="setting" for x in components)}}
        summaries.append(row)
        if view=="components":return {"status":"ok","view":view,"target":row,**page(components)}
        if view in {"operations","settings"}:raise ValueError("Use component detail for official experimental native evidence")
    if args.get("slicer_id") and not summaries:
        raise ValueError("Unknown slicer installation")
    return {"status":"ok","view":view,"scope":"exact installed IDs/versions; components are the primary coverage metric; legacy operation/settings fields are diagnostic compatibility only",
            "stock_operations":len(stock_names),"distinct_operations_with_evidence":len(union),
            "receipt_count":len(service.receipts),"receipt_issues":service.receipt_issues,
            "official_source_commands":len(official["commands"]),
            "installations":summaries,"legacy_installations":[{"slicer_id":x["id"],"name":x["name"],"version":x["version"]} for x in legacy],"experimental_history":experimental_history([service.workspace]+service.evidence_roots),
            "limitations":["Unknown versions cannot inherit proof. Settings counts are conservative, process and saved-export scope only; runtime mapping is not a full source inventory; not all values or GUI scopes.",
                           "Physical printing unavailable. Noncallable/unmapped vendor functions are not included in the implemented-operation denominator."]}
