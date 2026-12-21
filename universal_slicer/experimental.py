"""Opt-in local adapter for a specifically pinned official Orca experimental server."""
from __future__ import annotations
import json, math, pathlib, subprocess, time, urllib.request, urllib.error
from .providers import digest

PROTOCOL = "2025-11-25"
READ = {"app_state", "object_list", "plate_list", "filament_list", "settings_get", "plate_slice_stats"}
WRITE = {"project_import", "settings_set"}
def schema(name, description, properties, required):
    return {"name":name,"description":description,"inputSchema":{"type":"object","properties":properties,"required":required,"additionalProperties":False},
            "outputSchema":{"type":"object","required":["status"],"additionalProperties":True},
            "annotations":{"readOnlyHint":name.endswith("_read"),"destructiveHint":False,"openWorldHint":False}}
DEFINITIONS = [
    schema("orca_experimental_read","Read the opt-in live experimental Orca instance; native estimates, not actual printing.",
           {"action":{"enum":sorted(READ)},"keys":{"type":"array","items":{"type":"string"},"maxItems":200},"category":{"enum":["process","printer","filament"]}},["action"]),
    schema("orca_experimental_write","Import a workspace model or change process settings on the isolated live experimental Orca instance.",
           {"action":{"enum":sorted(WRITE)},"paths":{"type":"array","minItems":1,"maxItems":16,"items":{"type":"string"}},
            "values":{"type":"object","minProperties":1,"maxProperties":200,"additionalProperties":{"type":["string","number","boolean"]}}},["action"]),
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
        proc=subprocess.run(["powershell","-NoProfile","-NonInteractive","-Command",script],input=json.dumps({"pid":pid,"port":port}),text=True,encoding="utf-8",capture_output=True,check=True,timeout=15)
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
    def run(self, name, a):
        if self._binding()!=self.identity: raise ValueError("Experimental process identity changed")
        if name=="orca_experimental_read":
            action=a["action"]; args={}
            if action=="settings_get":
                if not a.get("keys"): raise ValueError("Explicit setting keys required")
                args={"type":a.get("category","process"),"keys":a["keys"]}
            elif set(a)!={"action"}: raise ValueError("Unexpected read arguments")
            data=self._call(action,args)
            return {"status":"ok","native":data,"method":"official_orca_experimental_live"}
        if name=="orca_experimental_write":
            action=a["action"]
            if action=="project_import" and set(a)=={"action","paths"}:
                paths=[self._path(v) for v in a["paths"]]
                before=[digest(p) for p in paths]
                data=self._call(action,{"paths":[str(p) for p in paths]})
                if data.get("added")!=len(paths) or before!=[digest(p) for p in paths]:
                    raise ValueError("Import could not be verified")
            elif action=="settings_set" and set(a)=={"action","values"}:
                values=a["values"]
                data=self._call(action,{"type":"process","values":values})
                read=self._call("settings_get",{"type":"process","keys":list(values)})
                found={x["key"]:x["value"] for x in read["items"]}
                if any(str(found.get(k))!=str(v) for k,v in values.items()): raise ValueError("Native setting readback mismatch")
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
