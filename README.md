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
