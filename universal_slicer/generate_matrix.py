#!/usr/bin/env python3
"""Build a tool × installed slicer × version evidence matrix using stdlib only.

Source code, advertised APIs and a successful --help command never establish
operation support. A positive cell needs a matching successful execution receipt
and its retained, nonempty evidence file. This validates receipt integrity and
scope; the operation runner remains responsible for verifying the actual result.
Retained native failures remain visible without counting as verified support.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


STATUSES = {"untested", "unsupported", "partial", "adapter", "native", "reused"}
FULL_SUPPORT = {"adapter", "native", "reused"}
EXECUTED_SUPPORT = FULL_SUPPORT | {"partial"}
PRINTER_EFFECTS = {"send_to_printer", "print_printer_file", "printer_control"}
NONEXECUTION_SCOPES = {
    "source", "source_only", "static_analysis", "code_only", "cli_help",
    "schema", "manifest", "capability_probe", "discovery_only", "not_executed",
}
COPY_SCOPES = {"file", "file_only", "project_file", "project_copy", "saved_copy", "offline_project", "cli_project_copy"}
UNKNOWN_VERSIONS = {"unknown", "unavailable", "unverified", "not_detected"}
NATIVE_EXECUTION_PHASES = (
    ("execution",), ("readback", "execution"), ("mesh", "execution"), ("paint", "execution"),
    ("settings_before", "execution"), ("native_copy", "execution"),
    ("native_copy", "readback", "execution"), ("settings_after", "execution"),
)


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def source_tools(inventory: Any) -> list[dict[str, Any]]:
    if isinstance(inventory, dict) and "server_tools" in inventory:
        raw = inventory["server_tools"] + inventory.get("bridge_tools", [])
    elif isinstance(inventory, dict):
        raw = inventory.get("tools", [])
    else:
        raw = inventory
    tools = [{"name": t} if isinstance(t, str) else t for t in raw]
    names = [t["name"] for t in tools]
    if len(names) != len(set(names)):
        raise ValueError("The source inventory contains duplicate tool names")
    if len(names) != 117:
        raise ValueError(f"Expected the pinned OrcaMCP inventory of 117 tools, got {len(names)}; update provenance deliberately")
    return tools


def extra_tools(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, dict):
        value = value.get("tools", value.get("additional_tools", []))
    return [{"name": t} if isinstance(t, str) else t for t in value]


def installation_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        value = value.get("installations", [])
    result = []
    seen = set()
    for entry in value:
        sid = entry.get("slicer_id", entry.get("id"))
        version = entry.get("version") or "unknown"
        if not sid:
            raise ValueError("Each installation needs a nonempty slicer_id/id")
        identity = (str(sid), str(version))
        if identity in seen:
            raise ValueError(f"Duplicate installation identity {identity}; use distinct slicer_id values for distinct installs")
        seen.add(identity)
        result.append({**entry, "slicer_id": identity[0], "version": identity[1]})
    return result


def receipt_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        if "receipts" in value:
            return value["receipts"]
        if {"slicer_id", "version", "tool"} <= value.keys():
            return [value]
        raise ValueError("Evidence must be a receipt, a list, or an object containing receipts")
    return value


def evidence_file(receipt: dict[str, Any], evidence_root: Path) -> tuple[dict[str, Any] | None, str | None]:
    raw = receipt.get("evidence_path")
    if not isinstance(raw, str) or not raw.strip():
        return None, "missing evidence_path"
    path = Path(raw)
    if not path.is_absolute():
        path = evidence_root / path
    if not path.is_file():
        return None, "evidence file does not exist in the supplied evidence root"
    data = path.read_bytes()
    if not data:
        return None, "evidence file is empty"
    digest = hashlib.sha256(data).hexdigest()
    expected = receipt.get("evidence_sha256")
    if expected and expected.lower() != digest:
        return None, "evidence SHA256 mismatch"
    return {"path": raw, "sha256": digest, "bytes": len(data)}, None


def negative_execution_attempt(receipt: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Select a real native phase underlying an unsuccessful tool receipt.

    Return ({phase_path, execution}, None), or (None, rejection_reason). Only
    known wrapper paths are examined. Failed/timed-out phases take precedence;
    a completed phase may instead underlie a failed semantic readback. Identity
    and retained-file/hash validation remain the caller's responsibility.
    """
    if receipt.get("success") is not False:
        return None, "receipt is not an explicit unsuccessful outcome"
    for key in ("method", "scope"):
        value = receipt.get(key)
        if not isinstance(value, str) or not value:
            return None, "execution receipt needs nonempty method and scope"
        if value.lower().replace("-", "_").replace(" ", "_") in NONEXECUTION_SCOPES:
            return None, "source/advertisement/probe evidence is not an executed target operation"
    result = receipt.get("result")
    if not isinstance(result, dict):
        return None, "unsuccessful result has no retained native execution attempt"
    if result.get("plan_only") is True or result.get("status") in {"planned", "not_run", "not_executed"}:
        return None, "plan/probe is not an executed target operation"
    candidates = []
    for path in NATIVE_EXECUTION_PHASES:
        owner = result
        for key in path[:-1]:
            owner = owner.get(key) if isinstance(owner, dict) else None
        if not isinstance(owner, dict) or owner.get("plan_only") is True or owner.get("status") in {"planned", "not_run", "not_executed"}:
            continue
        if any(str(owner.get(key, "")).lower().replace("-", "_").replace(" ", "_") in NONEXECUTION_SCOPES
               for key in ("method", "scope")):
            continue
        execution = owner.get(path[-1])
        if not isinstance(execution, dict) or execution.get("status") not in {"completed", "failed", "timed_out"}:
            continue
        argv = execution.get("argv")
        if not isinstance(argv, list) or not argv or any(not isinstance(arg, str) for arg in argv):
            continue
        if execution["status"] in {"completed", "failed"} and type(execution.get("exit_code")) is not int:
            continue
        if any(arg == "-h" or arg.startswith("--help") or arg in {"--version", "-V"} for arg in argv[1:]):
            continue
        candidates.append({"phase_path": "result." + ".".join(path), "execution": copy.deepcopy(execution)})
    failures = [candidate for candidate in candidates if candidate["execution"]["status"] in {"failed", "timed_out"}]
    if not candidates:
        return None, "unsuccessful result has no retained native execution attempt"
    return (failures or candidates)[-1], None


def assess(receipt: dict[str, Any], evidence_root: Path, source: bool) -> tuple[dict[str, Any] | None, str | None]:
    status = receipt.get("support_status", receipt.get("status"))
    if status is not None and status not in STATUSES:
        return None, f"unknown support_status {status!r}"
    if receipt.get("verified") is False and receipt.get("success") is not False:
        return None, "receipt explicitly marks its outcome unverified"
    evidence, error = evidence_file(receipt, evidence_root)
    if error:
        return None, error
    method = receipt.get("method")
    scope = receipt.get("scope")
    if not isinstance(method, str) or not method or not isinstance(scope, str) or not scope:
        return None, "execution receipt needs nonempty method and scope"
    limitations = receipt.get("limitations", [])
    if isinstance(limitations, str):
        limitations = [limitations]
    limitations = list(limitations)
    if status == "unsupported":
        reason = receipt.get("reason")
        if not reason:
            return None, "unsupported disposition needs an explicit reason"
        return {"status": "unsupported", "method": method, "scope": scope,
                "limitations": limitations, "reason": reason, "evidence": evidence,
                "operation_verified": False}, None
    normalized_scope = scope.lower().replace("-", "_").replace(" ", "_")
    normalized_method = method.lower().replace("-", "_").replace(" ", "_")
    if normalized_scope in NONEXECUTION_SCOPES or normalized_method in NONEXECUTION_SCOPES:
        return None, "source/advertisement/probe evidence is not an executed target operation"
    if receipt.get("success") is False:
        attempt, error = negative_execution_attempt(receipt)
        if error:
            return None, error
        result = receipt["result"]
        execution = attempt["execution"]
        result_limitations = result.get("limitations", [])
        if isinstance(result_limitations, str):
            result_limitations = [result_limitations]
        limitations.extend(result_limitations)
        reason = result.get("error") or receipt.get("error") or receipt.get("reason") or (
            f"Native execution {execution['status']} did not establish verified success"
            + (f" (exit {execution['exit_code']})" if execution.get("exit_code") is not None else ""))
        return {"status": "untested", "method": method, "scope": scope,
                "limitations": list(dict.fromkeys(limitations)), "reason": reason,
                "evidence": evidence, "operation_verified": False, "execution_attempted": True,
                "attempted_result": {"success": False, "receipt_id": receipt.get("receipt_id"),
                    "method": method, "scope": scope, "result_status": result.get("status"),
                    "phase_path": attempt["phase_path"], "execution": execution,
                    "execution_status": execution["status"], "exit_code": execution.get("exit_code"),
                    "error": reason, "limitations": list(dict.fromkeys(limitations)),
                    "timeout_seconds": execution.get("timeout_seconds"), "evidence": evidence}}, None
    if receipt.get("success") is not True:
        return None, "unsuccessful or unconfirmed execution"
    if status == "untested":
        return None, "receipt does not assert tested support"
    status = status or "adapter"
    if source and normalized_scope in COPY_SCOPES:
        status = "partial"
        limitations.append("Verified on a saved project copy; does not establish control of the live GUI project")
    return {"status": status, "method": method, "scope": scope,
            "limitations": list(dict.fromkeys(limitations)), "reason": receipt.get("reason"),
            "evidence": evidence, "operation_verified": True}, None


def coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(row["status"] for row in rows)
    denominator = len(rows)
    full = sum(counts[s] for s in FULL_SUPPORT)
    executed = sum(counts[s] for s in EXECUTED_SUPPORT)
    return {
        "denominator": denominator,
        "full_verified": full,
        "partial_verified": counts["partial"],
        "executed_verified_including_partial": executed,
        "full_verified_percent": round(100 * full / denominator, 4) if denominator else None,
        "executed_verified_percent_including_partial": round(100 * executed / denominator, 4) if denominator else None,
        "counts": {s: counts[s] for s in sorted(STATUSES)},
    }


def generate_matrix(inventory: Any, installations: Any, receipts: Any, *,
                    additional_tools: Any = None, evidence_root: str | Path = ".") -> dict[str, Any]:
    original = source_tools(inventory)
    source_names = {t["name"] for t in original}
    additional = extra_tools(additional_tools)
    extra_names = [t["name"] for t in additional]
    if len(extra_names) != len(set(extra_names)) or source_names.intersection(extra_names):
        raise ValueError("Additional capabilities must have unique names outside the OrcaMCP denominator")
    known = source_names | set(extra_names)
    installs = installation_list(installations)
    identities = {(i["slicer_id"], i["version"]) for i in installs}
    grouped: dict[tuple[str, str, str], list[tuple[int, dict[str, Any]]]] = {}
    rejected = []
    for index, receipt in enumerate(receipt_list(receipts)):
        key = (str(receipt.get("slicer_id", "")), str(receipt.get("version", "")), str(receipt.get("tool", "")))
        if key[:2] not in identities or key[2] not in known:
            rejected.append({"receipt_index": index, "identity": list(key), "reason": "target/version/tool absent from this inventory"})
            continue
        if key[1].lower() in UNKNOWN_VERSIONS:
            rejected.append({"receipt_index": index, "identity": list(key), "reason": "unknown target version cannot prove version-specific support"})
            continue
        grouped.setdefault(key, []).append((index, receipt))
    rows = []
    for installation in installs:
        for tool in original + additional:
            name = tool["name"]
            row = {
                "slicer_id": installation["slicer_id"], "slicer": installation.get("name", installation.get("brand", installation["slicer_id"])),
                "version": installation["version"], "installation_path": installation.get("path", installation.get("executable")),
                "tool": name, "category": tool.get("category"),
                "tool_origin": "orcamcp" if name in source_names else "additional",
                "status": "untested", "method": None, "scope": None, "limitations": [],
                "evidence": [], "operation_verified": False, "reason": "No verified execution receipt for this target/version/tool",
                "verification_state": "not_executed", "attempted_results": [], "mixed_outcomes": False,
            }
            if name in PRINTER_EFFECTS:
                row.update(status="unsupported", reason="authorization_required", policy_excluded=True,
                           target_capability="not_assessed", limitations=["Physical printer execution is outside the authorized project scope; this is not a claim that the slicer lacks the feature"])
                rows.append(row)
                continue
            accepted = []
            for index, receipt in grouped.get((row["slicer_id"], row["version"], name), []):
                result, error = assess(receipt, Path(evidence_root), name in source_names)
                if error:
                    rejected.append({"receipt_index": index, "identity": [row["slicer_id"], row["version"], name], "reason": error})
                else:
                    accepted.append(result)
            if accepted:
                # Keep historical success, while exposing failed native attempts
                # under exactly this target/version/tool rather than its backend.
                failures = [r for r in accepted if r.get("execution_attempted")]
                dispositions = [r for r in accepted if not r.get("execution_attempted")]
                if dispositions:
                    latest = dispositions[-1]
                    full = [r for r in dispositions if r["status"] in FULL_SUPPORT]
                    chosen = latest if latest["status"] == "unsupported" else (full[-1] if full else latest)
                    row.update({k: v for k, v in chosen.items() if k != "evidence"})
                    row["verification_state"] = "verified" if chosen["operation_verified"] else "not_executed"
                else:
                    row.update(method=failures[-1]["method"], scope=failures[-1]["scope"],
                               verification_state="executed_failed",
                               reason="Native execution was attempted without verified success: " + str(failures[-1]["reason"]))
                row["evidence"] = [r["evidence"] for r in accepted]
                row["attempted_results"] = [r["attempted_result"] for r in failures]
                row["limitations"] = list(dict.fromkeys(row["limitations"] + [value for r in failures for value in r["limitations"]]))
                if failures and any(r["operation_verified"] for r in dispositions):
                    row["mixed_outcomes"] = True
                    row["verification_state"] = "verified_with_failures"
                    if row["status"] in FULL_SUPPORT:
                        row["status"] = "partial"
                    row["reason"] = "Historical verified success and retained failed native attempts exist for this target/version/tool"
                    row["limitations"].append("Mixed execution outcomes; historical success does not establish reliable full support")
            rows.append(row)
    summaries = []
    for installation in installs:
        target = [r for r in rows if (r["slicer_id"], r["version"]) == (installation["slicer_id"], installation["version"])]
        summaries.append({"slicer_id": installation["slicer_id"], "version": installation["version"],
                          "orcamcp": coverage([r for r in target if r["tool_origin"] == "orcamcp"]),
                          "additional": coverage([r for r in target if r["tool_origin"] == "additional"])})
    return {
        "format_version": 1,
        "provenance": inventory.get("provenance", {}) if isinstance(inventory, dict) else {},
        "denominators": {"orcamcp_tools_per_installation": len(original), "additional_tools_per_installation": len(additional), "installations": len(installs)},
        "interpretation": {"full_verified": sorted(FULL_SUPPORT), "partial_is_not_full_support": True,
                           "evidence_check": "Exact version/target/tool; retained nonempty evidence file; SHA256 checked when declared. Successful execution establishes support; real negative native attempts are retained separately. Semantic read-back is the operation runner's responsibility.",
                           "untested": "No verified successful operation; verification_state and attempted_results distinguish failed execution from no valid attempt",
                           "mixed_outcomes": "Historical successful proof is retained; a real failure for the same target/version/tool downgrades full support to partial",
                           "physical_printer_tools": "Recorded as unauthorized/unsupported for this task, not as a missing slicer capability",
                           "source_presence_is_support": False},
        "coverage_by_installation": summaries,
        "aggregate": {"orcamcp": coverage([r for r in rows if r["tool_origin"] == "orcamcp"]),
                      "additional": coverage([r for r in rows if r["tool_origin"] == "additional"])},
        "rejected_receipts": rejected,
        "rows": rows,
    }


def write_matrix(matrix: dict[str, Any], json_path: Path, csv_path: Path) -> None:
    json_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = ["slicer_id", "slicer", "version", "installation_path", "tool", "category", "tool_origin", "status", "operation_verified", "verification_state", "mixed_outcomes", "method", "scope", "reason", "limitations", "evidence", "attempted_results"]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in matrix["rows"]:
            writer.writerow({**row, "limitations": json.dumps(row["limitations"], ensure_ascii=False),
                             "evidence": json.dumps(row["evidence"], ensure_ascii=False),
                             "attempted_results": json.dumps(row["attempted_results"], ensure_ascii=False)})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--installations", type=Path, required=True)
    parser.add_argument("--receipts", type=Path, required=True)
    parser.add_argument("--additional-tools", type=Path)
    parser.add_argument("--evidence-root", type=Path)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--csv-out", type=Path, required=True)
    args = parser.parse_args()
    matrix = generate_matrix(read_json(args.inventory), read_json(args.installations), read_json(args.receipts),
                             additional_tools=read_json(args.additional_tools) if args.additional_tools else None,
                             evidence_root=args.evidence_root or args.receipts.parent)
    write_matrix(matrix, args.json_out, args.csv_out)
    print(json.dumps({"json": str(args.json_out), "csv": str(args.csv_out), "rows": len(matrix["rows"]), "aggregate": matrix["aggregate"], "rejected_receipts": len(matrix["rejected_receipts"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
