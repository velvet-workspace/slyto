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
