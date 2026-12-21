"""Opt-in local adapter for a specifically pinned official Orca experimental server."""
from __future__ import annotations
import json, math, pathlib, subprocess, time, urllib.request, urllib.error
from .providers import digest
from .source_settings import _EXCLUDED

PROTOCOL = "2025-11-25"
READ = {"app_state", "object_list", "plate_list", "filament_list", "settings_get", "plate_slice_stats", "settings_list", "settings_list_pages", "project_get_settings", "plate_get_settings", "preset_list"}
WRITE = {"project_import", "settings_set", "object_rename", "plate_rename", "plate_lock", "object_set_height_ranges"}
def schema(name, description, properties, required):
    return {"name":name,"description":description,"inputSchema":{"type":"object","properties":properties,"required":required,"additionalProperties":False},
            "outputSchema":{"type":"object","required":["status"],"additionalProperties":True},
            "annotations":{"readOnlyHint":name.endswith("_read"),"destructiveHint":False,"openWorldHint":False}}
DEFINITIONS = [
    schema("orca_experimental_read","Read the opt-in live experimental Orca instance; native estimates, not actual printing.",
           {"action":{"enum":sorted(READ)},"keys":{"type":"array","items":{"type":"string"},"maxItems":200},"category":{"enum":["process","printer","filament","object","region"]},
            "detail":{"type":"boolean"},"offset":{"type":"integer","minimum":0},"limit":{"type":"integer","minimum":1,"maximum":500},
            "plate":{"type":"integer","minimum":0},"object":{"type":"integer","minimum":0},"target":{"enum":["global","object","part","height_range"]},"part":{"type":"integer","minimum":0},"min_z":{"type":"number","minimum":0},"max_z":{"type":"number","minimum":0}},["action"]),
    schema("orca_experimental_write","Import a workspace model or change process settings on the isolated live experimental Orca instance.",
           {"action":{"enum":sorted(WRITE)},"paths":{"type":"array","minItems":1,"maxItems":16,"items":{"type":"string"}},
            "values":{"type":"object","minProperties":1,"maxProperties":200,"additionalProperties":{"type":["string","number","boolean","null"]}},
            "object":{"type":"integer","minimum":0},"target":{"enum":["global","object","part","height_range"]},"part":{"type":"integer","minimum":0},"min_z":{"type":"number","minimum":0},"max_z":{"type":"number","minimum":0},"plate":{"type":"integer","minimum":0},"name":{"type":"string","minLength":1,"maxLength":128},"locked":{"type":"boolean"},"ranges":{"type":"array","maxItems":100,"items":{"type":"object","additionalProperties":False,"required":["min_z","max_z"],"properties":{"min_z":{"type":"number","minimum":0},"max_z":{"type":"number","minimum":0}}}}},["action"]),
    schema("orca_experimental_slice","Slice the selected active plate, obtain native estimates, and export fresh G-code. Never sends to a printer.",
           {"output":{"type":"string"}},["output"]),
]
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None
class Experimental:
    def __init__(self, datadir, binary, sha, workspace):
        self.datadir=pathlib.Path(datadir).resolve(strict=True)
        self.binary=pathlib.Path(binary).resolve(strict=True)
        self.workspace=pathlib.Path(workspace).resolve(strict=True)
        if digest(self.binary).lower()!=sha.lower():
            raise ValueError("Experimental binary pin mismatch")
        self.pin=sha.lower()
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        self.identity=self._binding()
        self.counter=0
        self._request("ping")
    def _binding(self):
        p=self.datadir/"mcp"/"server.json"
        if not p.is_file() or p.is_symlink() or p.stat().st_size>4096:
            raise ValueError("No bounded experimental server record")
        v=json.loads(p.read_text(encoding="utf-8"))
        pid,port,token=v["pid"],v["port"],v["token"]
        if type(pid) is not int or pid<1 or type(port) is not int or not 1024<=port<=65535 or not isinstance(token,str) or len(token)<32:
            raise ValueError("Invalid experimental server record")
        script="""[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$v=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$p=Get-Process -Id $v.pid -ErrorAction Stop
$l=Get-NetTCPConnection -State Listen -LocalPort $v.port -ErrorAction Stop
if(-not ($l | Where-Object {$_.OwningProcess -eq $v.pid -and $_.LocalAddress -eq '127.0.0.1'})){throw 'Listener mismatch'}
if($l | Where-Object {$_.LocalAddress -ne '127.0.0.1'}){throw 'Nonlocal listener'}
@{pid=$p.Id;path=$p.Path;start=$p.StartTime.ToUniversalTime().Ticks;session=$p.SessionId}|ConvertTo-Json -Compress
"""
        proc=subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",script],input=json.dumps({"pid":pid,"port":port}),text=True,encoding="utf-8",capture_output=True,check=True,timeout=15,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        process=json.loads(proc.stdout)
        if pathlib.Path(process["path"]).resolve()!=self.binary or process["session"]<1:
            raise ValueError("Experimental live process mismatch")
        return (pid,port,token,process["start"])
    def _request(self, method, params=None, timeout=120):
        self.counter+=1
        body={"jsonrpc":"2.0","id":self.counter,"method":method}
        if params is not None: body["params"]=params
        _,port,token,_=self.identity
        req=urllib.request.Request(f"http://127.0.0.1:{port}/mcp",data=json.dumps(body).encode(),
            headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream",
                     "Authorization":"Bearer "+token,"MCP-Protocol-Version":PROTOCOL})
        try:
            with self.opener.open(req,timeout=timeout) as resp:
                raw=resp.read(32*1024*1024+1)
        except (urllib.error.URLError,TimeoutError) as e:
            raise RuntimeError("Native endpoint unavailable; inspect state before retrying") from None
        if len(raw)>32*1024*1024: raise ValueError("Native reply exceeds bound")
        response=json.loads(raw)
        if response.get("id")!=self.counter or "error" in response: raise RuntimeError("Native JSON-RPC request failed")
        return response["result"]
    def _raw(self, tool, args):
        result=self._request("tools/call",{"name":tool,"arguments":args},timeout=600)
        if result.get("isError"): raise RuntimeError("Native tool returned an error: "+tool)
        return json.loads(next(x["text"] for x in result["content"] if x["type"]=="text"))
    def _call(self, name, args):
        result=self._raw("tool_call",{"tool":name,"args":args})
        end=time.monotonic()+600
        while result.get("status")=="running" and "job" in result and time.monotonic()<end:
            result=self._raw("app_wait",{"for":"job","job":result["job"],"timeout_s":45})
        if result.get("status") in {"running","blocked_by_dialog","failed","error","cancelled"}:
            raise RuntimeError("Native operation incomplete; inspect app state before retrying")
        return result
    def _path(self, value, output=False):
        p=pathlib.Path(value)
        if not p.is_absolute(): raise ValueError("Absolute workspace path required")
        if p.is_symlink(): raise ValueError("Symlinks are not accepted")
        p=p.resolve(strict=not output)
        if not p.is_relative_to(self.workspace): raise ValueError("Path outside job workspace")
        if output and (p.exists() or not p.parent.is_dir() or p.suffix.lower()!=".gcode"):
            raise ValueError("Fresh .gcode output path required")
        if not output and (not p.is_file() or p.suffix.lower() not in {".stl",".3mf",".obj",".drc"}):
            raise ValueError("Native model file required")
        return p
    @staticmethod
    def _scope(a):
        target=a.get("target","global")
        fields={"global":set(),"object":{"object"},"part":{"object","part"},"height_range":{"object","min_z","max_z"}}
        if target not in fields:raise ValueError("Unsupported setting target")
        supplied=set(a)&{"object","part","min_z","max_z"}
        if supplied!=fields[target]:raise ValueError("Explicit exact native scope coordinates required")
        if target=="height_range" and not (math.isfinite(a["min_z"]) and math.isfinite(a["max_z"]) and 0<=a["min_z"]<a["max_z"]):raise ValueError("Invalid height range")
        return {"target":target,**{k:a[k] for k in supplied}} if target!="global" else {}
    def run(self, name, a):
        if self._binding()!=self.identity: raise ValueError("Experimental process identity changed")
        if name=="orca_experimental_read":
            action=a["action"]; args={}
            def require_allowed(allowed):
                if set(a)-({"action"} | set(allowed)):raise ValueError("Unexpected read arguments")
            def keys():
                if not a.get("keys") or any(_EXCLUDED.search(k) for k in a["keys"]):raise ValueError("Explicit nonsensitive setting keys required")
                return a["keys"]
            if action=="settings_get":
                require_allowed({"keys","category","target","object","part","min_z","max_z"})
                category=a.get("category","process")
                if category not in {"process","printer","filament"}:raise ValueError("Invalid preset category")
                scope=self._scope(a)
                if scope and category!="process":raise ValueError("Overrides require process category")
                args={"type":category,"keys":keys(),**scope}
            elif action=="settings_list":
                require_allowed({"category","offset","limit"})
                category=a.get("category","process")
                args={"type":category,"offset":a.get("offset",0),"limit":a.get("limit",100)}
            elif action=="settings_list_pages":
                require_allowed({"category"});args={"type":a.get("category","process")}
            elif action=="preset_list":
                require_allowed({"category","offset","limit"})
                category=a.get("category","process")
                if category not in {"process","printer","filament"}:raise ValueError("Invalid preset category")
                args={"type":category,"offset":a.get("offset",0),"limit":a.get("limit",100)}
            elif action in {"project_get_settings","plate_get_settings"}:
                require_allowed({"keys"} | ({"plate"} if action=="plate_get_settings" else set()))
                args={"keys":keys(),"include_meta":False}
                if action=="plate_get_settings":
                    if "plate" not in a:raise ValueError("Explicit plate required")
                    args["plate"]=a["plate"]
            elif action=="object_list":
                require_allowed({"detail","offset","limit","plate"})
                args={k:a[k] for k in ("detail","offset","limit","plate") if k in a}
            elif set(a)!={"action"}:raise ValueError("Unexpected read arguments")
            data=self._call(action,args)
            if action in {"settings_list","settings_get","project_get_settings","plate_get_settings"}:
                if not isinstance(data.get("items"),list):raise ValueError("Native setting values missing")
                data=dict(data,items=[x for x in data["items"] if isinstance(x.get("key"),str) and not _EXCLUDED.search(x["key"])])
            return {"status":"ok","native":data,"method":"official_orca_experimental_live"}
        if name=="orca_experimental_write":
            action=a["action"]
            if action=="project_import" and set(a)=={"action","paths"}:
                paths=[self._path(v) for v in a["paths"]]
                before=[digest(p) for p in paths]
                data=self._call(action,{"paths":[str(p) for p in paths]})
                if data.get("added")!=len(paths) or before!=[digest(p) for p in paths]:
                    raise ValueError("Import could not be verified")
            elif action=="settings_set" and set(a)<={"action","values","target","object","part","min_z","max_z"}:
                values=a["values"]
                if any(_EXCLUDED.search(k) for k in values):raise ValueError("Sensitive setting keys excluded")
                scope=self._scope(a)
                if not scope and any(v is None for v in values.values()):raise ValueError("Global reset not enabled")
                data=self._call(action,{"type":"process","values":values,**scope})
                read=self._call("settings_get",{"type":"process","keys":list(values),**scope})
                found={x["key"]:x for x in read["items"]}
                def same(k,v):
                    if k not in found:return False
                    row=found[k]
                    if v is None:return row.get("value") is None and row.get("source")!=scope.get("target")
                    if row.get("value") is None or str(row["value"])!=str(v):return False
                    return not scope or (row.get("source")==scope["target"] and str(row.get("effective"))==str(v))
                if not all(same(k,v) for k,v in values.items()):raise ValueError("Native setting readback mismatch")
                data={"change":data,"readback":read}
            elif action=="object_set_height_ranges" and set(a)=={"action","object","ranges"}:
                ranges=sorted(a["ranges"],key=lambda r:r["min_z"])
                if any(not (math.isfinite(r["min_z"]) and math.isfinite(r["max_z"]) and 0<=r["min_z"]<r["max_z"]) for r in ranges) or any(x["max_z"]>y["min_z"] for x,y in zip(ranges,ranges[1:])):
                    raise ValueError("Explicit nonoverlapping height ranges required")
                data=self._call(action,{"object":a["object"],"ranges":ranges})
                read=self._call("object_list",{"detail":True})
                objects=[o for plate in read.get("plates",[]) for o in plate.get("objects",[])]+read.get("outside",[])
                selected=[o for o in objects if o.get("index")==a["object"]]
                if not selected:raise ValueError("Object missing from readback")
                found=sorted((r["min_z"],r["max_z"]) for r in selected[0].get("layer_config_ranges",[]))
                wanted=[(r["min_z"],r["max_z"]) for r in ranges]
                if len(found)!=len(wanted) or any(not (math.isclose(x[0],y[0],rel_tol=0,abs_tol=1e-6) and math.isclose(x[1],y[1],rel_tol=0,abs_tol=1e-6)) for x,y in zip(found,wanted)):
                    raise ValueError("Height range readback mismatch")
                data={"change":data,"readback":read}
            elif action=="object_rename" and set(a)=={"action","object","name"}:
                data=self._call(action,{"object":a["object"],"name":a["name"],"silent":True})
                read=self._call("object_list",{"detail":True})
                objects=[o for plate in read.get("plates",[]) for o in plate.get("objects",[])]+read.get("outside",[])
                if not any(o.get("index")==a["object"] and o.get("name")==a["name"] for o in objects):raise ValueError("Native object rename readback mismatch")
                data={"change":data,"readback":read}
            elif action in {"plate_rename","plate_lock"} and set(a)==({"action","plate","name"} if action=="plate_rename" else {"action","plate","locked"}):
                field="name" if action=="plate_rename" else "locked"
                args={"plate":a["plate"],field:a[field]}
                if action=="plate_rename":args["silent"]=True
                data=self._call(action,args)
                read=self._call("plate_list",{})
                if not any(o.get("index")==a["plate"] and o.get(field)==a[field] for o in read.get("items",[])):raise ValueError("Native plate readback mismatch")
                data={"change":data,"readback":read}
            else: raise ValueError("Unexpected write arguments")
            return {"status":"verified","native":data,"method":"official_orca_experimental_live"}
        if name=="orca_experimental_slice":
            output=self._path(a["output"],True)
            sliced=self._call("plate_slice",{})
            stats=self._call("plate_slice_stats",{})
            summary=stats.get("summary",{})
            for key in ("time_s","filament_g","layers"):
                value=summary.get(key)
                if type(value) not in (int,float) or not math.isfinite(value) or value<=0:
                    raise ValueError("Native slice statistics missing or invalid: "+key)
            exported=self._call("project_export",{"format":"gcode","path":str(output),"overwrite":False})
            if not output.is_file() or output.is_symlink() or output.stat().st_size==0: raise ValueError("Native G-code missing")
            return {"status":"verified","native_slice":sliced,"statistics":stats,"native_export":exported,
                    "artifact":{"path":str(output),"sha256":digest(output),"size_bytes":output.stat().st_size},
                    "printer_sent":False,"method":"official_orca_experimental_live","limitations":["Native estimated time/material; export hash verified, independent G-code safety validation not performed. No physical print."]}
        raise ValueError("Unrecognized experimental operation")
