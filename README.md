# Slyto

Local AI control of installed native 3D printing slicers through Model Context Protocol.

## Start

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

## Sources and scope

This standalone distribution contains only the isolated slicer implementation, public-source catalogs and tests, not the development workspace's history or operational evidence. Upstream licenses, pinned revisions and attribution are retained under `universal_slicer/upstream/` and `universal_slicer/plugins/`.

## Experimental Orca live adapter (optional)

Normal use does not require an experimental Orca installation. The optional adapter accesses official experimental native loopback MCP capabilities for testing and adoption, with explicit binary and SHA-256 pin.

```sh
slyto --workspace PATH --orca-experimental-datadir DATADIR --orca-experimental-binary EXE --orca-experimental-sha256 SHA256
```

The app is a single mutable live session: use one controlling client. Supported alpha actions are app/object/plate/filament state, explicit settings readback, process settings edits, workspace model import, native slice/statistics and fresh G-code export. No printer dispatch. Only native estimates and artifact hashes are verified; this is not independent G-code safety validation or full native API coverage.

## Live coverage tracking

Use `read` with `{"operation":"coverage","arguments":{}}` for a live exact-version summary.
Pass `view: "operations"` or `view: "settings"` and a discovered `slicer_id` for per-operation/per-key states; `query`, `offset` and `limit` filter and paginate. `view: "official"` exposes the source-only official Orca command inventory. This is not a claim of installed execution parity.

For a migration, run Slyto with repeatable `--evidence-root PATH` options pointing to trusted prior local workspaces. The service reads their receipts without rewriting historical files and matches exact installation IDs and versions. Keep the original files available; relocated copies without a matching original are rejected. Local workspaces, journals and raw project values are not published. Coverage summaries are read-only and remain under the four-tool interface.

To regenerate the table before a release, save the local `read.coverage` summary as JSON, then run `python packaging/update_coverage_readme.py path/to/summary.json`. Only aggregate counts are written to the public README.

<!-- SLYTO-COVERAGE-START -->
## Verified coverage

Snapshot of exact-version local receipts. Percentages are of implemented stock operations, not all native slicer features. Partial includes saved-copy compatibility and mixed outcomes. Runtime counts are verified native profile keys only, not a complete source inventory. A dash means no source or runtime inventory, not zero settings.

| Slicer | Version | Operations with evidence | Verified / partial | Settings mapped | Values read | Writes verified |
|---|---|---:|---:|---:|---:|---:|
| Anycubic Slicer Next | 2.0.0.7 | 20/57 (35.1%) | 8 / 12 | runtime 271 | 271 | 112 |
| Bambu Studio | 02.09.02.65 | 18/57 (31.6%) | 13 / 5 | 749 | 540 | 146 |
| ElegooSlicer | 1.5.3.5 | 20/57 (35.1%) | 9 / 11 | runtime 132 | 132 | 73 |
| Flash Studio Desktop | 1.7.24 | 0/57 (0.0%) | 0 / 0 | — | — | — |
| OrcaSlicer | 2.4.2 | 16/57 (28.1%) | 7 / 9 | — | — | — |
| OrcaSlicer | 2.5.2 | 39/57 (68.4%) | 24 / 15 | 948 | 651 | 156 |
| PrusaSlicer | 2.9.7 | 17/57 (29.8%) | 6 / 11 | 545 | 217 | 0 |
| QIDI Studio | 02.07.01.57 | 20/57 (35.1%) | 9 / 11 | runtime 179 | 179 | 86 |
| QIDI Studio | 02.07.02.73 | 21/57 (36.8%) | 8 / 13 | 692 | 493 | 85 |
| Snapmaker Orca | 2.4.2 | 28/57 (49.1%) | 17 / 11 | 753 | 517 | 154 |

Across installations: 41/57 implemented stock operations with evidence. 227 official Orca commands mapped from source; not a native verification count.
- Optional experimental Orca 02.08.01.55: 3 operation families verified in local journals; separate from stock coverage.

No physical printer dispatch is verified. Key-level read/write evidence is conservative and does not imply every value, scope, or dependency works. Live local results may exceed this release snapshot.
<!-- SLYTO-COVERAGE-END -->
