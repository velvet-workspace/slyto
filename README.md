# Universal Slicer MCP

Local AI control of installed native 3D printing slicers through Model Context Protocol.

## Start

```sh
pip install .
universal-slicer-mcp --workspace /path/to/jobs
```

Native slicers must be installed separately. Discover supported targets and exact-version capabilities through `slicers_discover` and `slicer_capabilities`.
Saved-project editing, native slicing, G-code and native print estimates are supported as documented by the runtime registry. Live GUI support is version-specific. A physical print is not part of the default deployment.
Optional SliceCraft integration uses `--slicecraft-cli PATH` and is not bundled.

## Sources and scope

This standalone distribution contains only the isolated slicer implementation, public-source catalogs and tests, not the development workspace's history or operational evidence. Upstream licenses, pinned revisions and attribution are retained under `universal_slicer/upstream/` and `universal_slicer/plugins/`.

## Experimental Orca live adapter (alpha)

Start an official experimental Orca build with the native loopback MCP server in a dedicated, signed-out, interactive Windows session. This adapter requires an explicit local data directory, executable and verified SHA-256 pin; never expose the upstream native token.

```sh
universal-slicer-mcp --workspace PATH --orca-experimental-datadir DATADIR --orca-experimental-binary EXE --orca-experimental-sha256 SHA256
```

The opt-in tools are `orca_experimental_read`, `orca_experimental_write`, and `orca_experimental_slice`. The app is a single mutable live session: use one controlling client, not concurrent agents. Supported alpha actions are app/object/plate/filament state, explicit settings readback, process settings edits, workspace model import, native slice/statistics and fresh G-code export. No printer dispatch. Only native estimates and artifact hashes are verified; this is not independent G-code safety validation or full native API coverage.
