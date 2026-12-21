"""Regenerate the public aggregate coverage table from a local summary JSON."""
import argparse
import json
from pathlib import Path

START = "<!-- SLYTO-COVERAGE-START -->"
END = "<!-- SLYTO-COVERAGE-END -->"


def render(data):
    if data.get("status") != "ok" or data.get("view") != "summary":
        raise ValueError("Expected a successful coverage summary")
    lines = [START, "## Verified coverage", "",
             "Snapshot of exact-version local receipts. Percentages are of implemented stock operations, not all native slicer features. Partial includes saved-copy compatibility and mixed outcomes. Runtime counts are verified native profile keys only, not a complete source inventory. A dash means no source or runtime inventory, not zero settings.",
             "", "| Slicer | Version | Operations with evidence | Verified / partial | Settings mapped | Values read | Writes verified |",
             "|---|---|---:|---:|---:|---:|---:|"]
    for row in sorted(data["installations"],key=lambda x:(x["name"],x["version"])):
        o,s=row["operations"],row["settings"]
        pct=100*o["with_evidence"]/o["total"] if o["total"] else 0
        runtime=s.get("runtime_mapped",0)
        mapped=s["mapped"] if s["catalog_available"] else f"runtime {runtime}" if runtime else "—"
        read=s["read_verified"] if s["catalog_available"] or runtime else "—"
        write=s["write_verified"] if s["catalog_available"] or runtime else "—"
        lines.append(f'| {row["name"]} | {row["version"]} | {o["with_evidence"]}/{o["total"]} ({pct:.1f}%) | {o["verified"]} / {o["partial"]} | {mapped} | {read} | {write} |')
    alpha={}
    for row in data.get("experimental_history",[]):
        alpha.setdefault(row["version"],set()).update(row["operations"])
    lines.extend(["",f'Across installations: {data["distinct_operations_with_evidence"]}/{data["stock_operations"]} implemented stock operations with evidence. {data["official_source_commands"]} official Orca commands mapped from source; not a native verification count.'])
    for version, names in sorted(alpha.items()):
        lines.append(f"- Optional experimental Orca {version}: {len(names)} operation families verified in local journals; separate from stock coverage.")
    lines.extend(["", "No physical printer dispatch is verified. Key-level read/write evidence is conservative and does not imply every value, scope, or dependency works. Live local results may exceed this release snapshot.", END])
    return "\n".join(lines)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot",type=Path)
    p.add_argument("--readme",type=Path,default=Path(__file__).resolve().parents[1]/"README.md")
    args=p.parse_args()
    table=render(json.loads(args.snapshot.read_text(encoding="utf-8-sig")))
    text=args.readme.read_text(encoding="utf-8")
    if START in text and END in text:
        a,b=text.index(START),text.index(END)+len(END)
        text=text[:a]+table+text[b:]
    else:
        text=text.rstrip()+"\n\n"+table+"\n"
    args.readme.write_text(text,encoding="utf-8")


if __name__=="__main__":
    main()
