"""Regenerate the public aggregate coverage table from a local summary JSON."""
import argparse
import json
from pathlib import Path

START = "<!-- SLYTO-COVERAGE-START -->"
END = "<!-- SLYTO-COVERAGE-END -->"


def render(data):
    if data.get("status") != "ok" or data.get("view") != "summary":
        raise ValueError("Expected a successful coverage summary")
    lines = [START, "## Component coverage", "",
             "Each unique native component is counted once per exact installed slicer version. Exposed means a supported Slyto route; source-only candidates and aliases are not achievements. Read/control require actual evidence. A component verified for both is counted once in each column; the two columns are not additive.", "",
             "| Slicer | Version | Components exposed | Read verified | Control verified |",
             "|---|---|---:|---:|---:|"]
    for row in sorted(data["installations"],key=lambda x:(x["name"],x["version"])):
        c=row["components"]
        if not (0 <= c["read_verified"] <= c["exposed"] and 0 <= c["control_verified"] <= c["exposed"]):
            raise ValueError("Invalid component counts")
        lines.append(f'| {row["name"]} | {row["version"]} | {c["exposed"]} | {c["read_verified"]} | {c["control_verified"]} |')
    lines.extend(["", "Native inventory remains incomplete for every target; totals are conservative lower bounds, not percentages of the complete slicer. Setting IDs are counted once per target and distinct verified scope, not once per value or handler; saved-project/profile evidence is not live-GUI parity. Composite actions and unqualified scopes remain backlog. No physical printer dispatch is verified.", "", "Use read.coverage with view=components and an exact slicer_id for individual component status. Legacy diagnostics remain available for QA.", END])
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
