# Slyto

![Slyto logo](assets/slyto-logo.svg)

**Your slicers. One AI interface.**

Slyto is a universal local [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server that connects AI assistants and agents to installed native 3D-printing slicers. Ask an assistant to inspect a project, adjust supported settings, edit models or plates, run native slicing and retrieve estimates and output files — without manually navigating each slicer's interface for supported operations.

Slyto is an integration layer, not a replacement slicing engine. It uses native slicers and exposes their capabilities through one consistent interface. It is designed for makers, print farms, automation workflows and developers building AI-assisted print preparation.

**Status: Alpha / active development.** Support varies by slicer, version and operation; the verified coverage table below is the source of truth for published counts. Physical print dispatch is not currently verified.

[Releases](https://github.com/velvet-workspace/slyto/releases) · [Changelog](CHANGELOG.md) · [Requirements](docs/DEPENDENCIES.md) · [Use and limitations](docs/USE_AND_SAFETY.md) · [Report an issue](https://github.com/velvet-workspace/slyto/issues)

## How it works

An MCP-compatible AI client connects to Slyto locally. Slyto discovers the installed native slicer, routes a supported operation to the appropriate implementation, and returns the available results. Your existing slicer remains the native source of truth; the connected AI client has its own data-handling configuration.

## Get started

Install the release wheel with Python 3.11+ (`pip install path/to/slyto.whl`), or build from source with `pip install .`. Native slicers are installed separately.

- Local stdio client: command `slyto`, optionally `--workspace PATH`.
- Local Streamable HTTP client: run `slyto --http 13633`, then configure the client with `http://127.0.0.1:13633/mcp`.

HTTP binds to loopback, not the network. Local processes can access this endpoint; do not forward it directly to the internet. Remote clients require a separate secured connection. Use one controlling client for a mutable live GUI session.

## Four tools

| Tool | Purpose |
| --- | --- |
| read | Discover slicers and operation schemas; read projects, objects, plates, profiles, settings and results. |
| write | Edit project, settings, model and supported live state. |
| slice | Run native slicing and retrieve native estimates and artifacts. |
| print | Report printer dispatch availability; physical dispatch is not implemented by default. |

Call `read` with `{"operation":"catalog","arguments":{}}` for the actual available operation schemas. Each existing operation is routed through its corresponding tool, with original validation. For example, use `read` with operation `slicers_discover` and the arguments from the catalog.

Saved-project editing, native slicing, G-code and native print estimates are supported as documented by the runtime registry. Live GUI support is version-specific. A physical print is not part of the default deployment. Optional SliceCraft integration uses `--slicecraft-cli PATH` and is not bundled. Existing integrations can use `--legacy-tools` temporarily.

## Sources, licensing and scope

This standalone distribution contains only the isolated slicer implementation, public-source catalogs and tests, not the development workspace's history or operational evidence. Upstream licenses, pinned revisions and attribution are retained under `universal_slicer/upstream/` and `universal_slicer/plugins/`; see [third-party notices](THIRD_PARTY_NOTICES.md). A project-wide license for original Slyto material has not been granted at this time; third-party licenses remain in effect. See [contributing](CONTRIBUTING.md), [security](SECURITY.md) and [brand assets](docs/BRAND.md).

## Experimental Orca live adapter (optional)

Normal use does not require an experimental Orca installation. The optional adapter accesses official experimental native loopback MCP capabilities for testing and adoption, with explicit binary and SHA-256 pin.

```sh
slyto --workspace PATH --orca-experimental-datadir DATADIR --orca-experimental-binary EXE --orca-experimental-sha256 SHA256
```

The app is a single mutable live session: use one controlling client. Supported alpha actions include paginated native process/printer/filament values, object and effective object settings, detailed parts/instances, project and plate setting readback, preset discovery, verified object/plate control where qualified, plus the existing import, process edits and native slice/export. The official experimental version is counted separately; eligible object/region catalogs alone are not verified controls. No printer dispatch. Only native estimates and artifact hashes are verified; this is not independent G-code safety validation or full native API coverage.

## Live coverage tracking

Use `read` with `{"operation":"coverage","arguments":{}}` for a live exact-version summary.

The default inventory selects the newest known numeric installed release per slicer product. Older or unversioned duplicates are listed separately as legacy; raw discovery and exact slicer ID queries retain access. Pass `include_legacy: true` to return all installed versions. Experimental versions remain individually identified. Selection is not an upstream release check and does not transfer native proof between versions.
Pass `view: "operations"` or `view: "settings"` and a discovered `slicer_id` for per-operation/per-key states; `query`, `offset` and `limit` filter and paginate. `view: "official"` exposes the source-only official Orca command inventory. This is not a claim of installed execution parity.

For a migration, run Slyto with repeatable `--evidence-root PATH` options pointing to trusted prior local workspaces. The service reads their receipts without rewriting historical files and matches exact installation IDs and versions. Keep the original files available; relocated copies without a matching original are rejected. Local workspaces, journals and raw project values are not published. Coverage summaries are read-only and remain under the four-tool interface.

To regenerate the table before a release, save the local `read.coverage` summary as JSON, then run `python packaging/update_coverage_readme.py path/to/summary.json`. Only aggregate counts are written to the public README. Generate from the canonical local MCP with its stock receipt workspace and experimental evidence roots; an isolated experimental session is not a substitute for the stock coverage snapshot.

<!-- SLYTO-COVERAGE-START -->
## Component coverage

Each unique native component is counted once per exact installed slicer version. Exposed means a supported Slyto route; source-only candidates and aliases are not achievements. Read/control require actual evidence. A component verified for both is counted once in each column; the two columns are not additive.

| Slicer | Version | Components exposed | Read verified | Control verified |
|---|---|---:|---:|---:|
| Anycubic Slicer Next | 2.0.0.7 | 280 | 273 | 119 |
| Bambu Studio | 02.09.02.65 | 581 | 542 | 185 |
| ElegooSlicer | 1.5.3.5 | 141 | 134 | 80 |
| Flash Studio Desktop | 1.7.24 | 235 | 235 | 0 |
| OrcaSlicer | 2.4.2 | 8 | 2 | 6 |
| OrcaSlicer | 2.5.2 | 682 | 653 | 184 |
| OrcaSlicer (official experimental) | 02.08.01.55 | 811 | 809 | 110 |
| PrusaSlicer | 2.9.7 | 236 | 228 | 184 |
| QIDI Studio | 02.07.01.57 | 188 | 181 | 93 |
| QIDI Studio | 02.07.02.73 | 502 | 495 | 92 |
| Snapmaker Orca | 2.4.2 | 560 | 519 | 193 |

Native inventory remains incomplete for every target; totals are conservative lower bounds, not percentages of the complete slicer. Setting IDs are counted once per target and distinct verified scope, not once per value or handler; saved-project/profile evidence is not live-GUI parity. Composite actions and unqualified scopes remain backlog. No physical printer dispatch is verified.

Use read.coverage with view=components and an exact slicer_id for individual component status. Legacy diagnostics remain available for QA.
<!-- SLYTO-COVERAGE-END -->
