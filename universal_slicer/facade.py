"""Four public MCP tools; the existing operation registry remains authoritative."""
from __future__ import annotations

import copy
import jsonschema

SLICE = {"slice_local", "orca_experimental_slice"}
READ_EXTRA = {"project_live_result"}
GROUPS = ("read", "write", "slice", "print")
CATALOG_SCHEMA = {"type":"object","properties":{"group":{"enum":list(GROUPS)},"operation":{"type":"string"},"include_schema":{"type":"boolean"}},"additionalProperties":False}

class Facade:
    def __init__(self, service):
        self.service = service
        self.operations = {g: {} for g in GROUPS}
        for op in service.tools():
            name = op["name"]
            group = "slice" if name in SLICE else "read" if op.get("annotations", {}).get("readOnlyHint") or name in READ_EXTRA else "write"
            if name in self.operations[group]:
                raise ValueError("Duplicate operation: " + name)
            self.operations[group][name] = copy.deepcopy(op)

    def tools(self):
        notes = {
            "read": "Inspect native slicers, projects, settings or results. Use operation=catalog to discover exact argument schemas.",
            "write": "Modify native project copies or owned live sessions. Read operation=catalog with its operation name for the exact schema.",
            "slice": "Generate native G-code and estimated time/material; consult catalog for exact operation inputs.",
            "print": "Report actual printer-dispatch availability. No physical dispatch backend is verified in this release.",
        }
        result = []
        for group in GROUPS:
            names = sorted(self.operations[group])
            names += ["catalog", "coverage"] if group == "read" else ["status"] if group == "print" else []
            result.append({"name": group, "description": notes[group],
                "inputSchema": {"type":"object","properties":{"operation":{"type":"string","enum":names},"arguments":{"type":"object","default":{}}},
                    "required":["operation"],"additionalProperties":False},
                "outputSchema":{"type":"object","required":["status"],"additionalProperties":True},
                "annotations":{"readOnlyHint": group in {"read","print"},"destructiveHint":False,"openWorldHint":False}})
        return result

    def catalog(self, a):
        jsonschema.validate(a, CATALOG_SCHEMA)
        rows = []
        unfiltered = not a.get("group") and not a.get("operation")
        for group, ops in self.operations.items():
            if a.get("group") and group != a["group"]:
                continue
            for name, op in ops.items():
                if a.get("operation") and name != a["operation"]:
                    continue
                row = {"group":group,"operation":name,"description":op["description"]}
                if a.get("include_schema") or a.get("operation"):
                    row["inputSchema"] = op["inputSchema"]
                    if "outputSchema" in op:
                        row["outputSchema"] = op["outputSchema"]
                rows.append(row)
        if unfiltered or (a.get("operation") == "catalog" and a.get("group", "read") == "read"):
            rows.append({"group":"read","operation":"catalog","description":"Discover exact operation names, group membership and input schemas.","inputSchema":copy.deepcopy(CATALOG_SCHEMA)})
        if unfiltered or (a.get("operation") == "coverage" and a.get("group", "read") == "read"):
            from .coverage import QUERY_SCHEMA
            rows.append({"group":"read","operation":"coverage","description":"Evidence-backed operation and setting coverage by exact slicer version.","inputSchema":QUERY_SCHEMA})
        status_group = a.get("group") in (None, "", "print")
        status_op = a.get("operation") in (None, "", "status")
        if status_group and status_op and (unfiltered or a.get("group") == "print" or a.get("operation") == "status"):
            rows.append({"group":"print","operation":"status","description":"Report actual printer-dispatch availability. No physical dispatch backend is verified in this release.","inputSchema":{"type":"object","additionalProperties":False}})
        if a.get("operation") and not rows:
            raise ValueError("Unknown operation in catalog")
        return {"status":"ok","public_tools":list(GROUPS),"operation_count":sum(map(len,self.operations.values())),"operations":rows,"physical_print_available":False,"meta_operations":["catalog","coverage","status"]}

    def call(self, name, payload):
        operation = payload["operation"]
        args = payload.get("arguments", {})
        if name == "read" and operation == "coverage":
            from .coverage import coverage
            return coverage(self.service, self.operations, args)
        if name == "read" and operation == "catalog":
            return self.catalog(args)
        if name == "print" and operation == "status":
            jsonschema.validate(args, {"type":"object","additionalProperties":False})
            return {"status":"ok","available":False,"reason":"No verified physical printer dispatch backend; use slice for offline G-code and estimates."}
        definition = self.operations.get(name, {}).get(operation)
        if definition is None:
            raise ValueError(f"Operation {operation!r} is not available under {name!r}")
        jsonschema.validate(args, definition["inputSchema"])
        return self.service.call(operation,args)
