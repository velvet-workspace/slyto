# Advanced reference

Saved-project editing, native slicing, G-code and native print estimates are supported as documented by the runtime registry. Live GUI support is version-specific. A physical print is not part of the default deployment. Optional SliceCraft integration uses `--slicecraft-cli PATH` and is not bundled. Existing integrations can use `--legacy-tools` temporarily.

## Native statistics and local recovery

Call `read` with operation `slicer_capabilities`, an explicit `slicer_id`, `detail: "full"`
and `tool_names: ["slice_local"]`. The corresponding additional capability reports
`statistics.supported`, `format` and `requires_plate_index` for the selected installation.
This describes the available adapter. Check the result of each individual export.

For OrcaSlicer 2.5.2 and 2.5.5, set `include_statistics` to true in `slice_local`.
Use `plan_only` first, then set it to false to export. The validated G-code and
the original `.statistics.json` are published together. Plate selection is a
separate capability. Estimates are not measurements of a physical print.

If the HTTP connection is refused **before submission**, use the existing local
entry point on the slicer host with the same workspace and explicit request:

    slyto --workspace PATH --call slice --input-file request.json

The JSON file contains the same operation and arguments as the MCP call.
This runs the local native adapter without an HTTP service. For a timeout or a
lost response, reconcile the original receipt and output files before retrying.
Never send a print job as a fallback.

## Concurrent HTTP clients

Each initialized HTTP session selects its own slicer, profiles, working project and GUI bindings. A reconnect starts without a selected installation. Tools still use the same local workspace, receipt history and serialized execution lock. A session is not a filesystem access boundary.

Use one MCP session per independent client. A proxy that multiplexes several users on one upstream session shares its selections. Pass an explicit `slicer_id`, `source` and `profile` where supported. Use separate upstream sessions for stateful workflows. The experimental app remains a single live application.

## Experimental Orca live adapter (optional)

Normal use does not require an experimental Orca installation. The optional adapter accesses official experimental native loopback MCP capabilities for testing and adoption, with explicit binary and SHA-256 pin.

```sh
slyto --workspace PATH --orca-experimental-datadir DATADIR --orca-experimental-binary EXE --orca-experimental-sha256 SHA256
```

The app is a single mutable live session: use one controlling client. Supported alpha actions include paginated native process/printer/filament values, object and effective object settings, detailed parts/instances, project and plate setting readback, preset discovery, verified object/plate control where qualified, plus the existing import, process edits and native slice/export. The official experimental version is counted separately; eligible object/region catalogs alone are not verified controls. No printer dispatch. Only native estimates and artifact hashes are verified; this is not independent G-code safety validation or full native API coverage.

## Live coverage tracking

Each stable installation reports distinct settings per exact version. The historical `write_failed` count includes any attempted failures. Its two disjoint subsets are `write_mixed` (also verified at least once) and `write_unresolved` (no verified write). A verified key can still fail for other values or profiles. The settings view labels mixed keys `partial`.

For `profile_process_configure_copy`, inspect the profile first. If the process file stores a scalar and the engine returns an array for an untyped key, supply the explicit array with the exported element count. For example, a Snapmaker Orca 2.4.3 process with `default_acceleration` exported as `["10000"]` accepts `["6000"]`. The copy must pass native reload, with all unrelated effective values preserved.

Some settings require explicit companion edits. For spiral mode on an eligible Orca-family process, request `{"spiral_mode":"1","wall_loops":1,"top_shell_layers":0,"sparse_infill_density":0}` together. A PrusaSlicer 2.9.8 profile with `filament_retract_layer_change = 0` can use `{"spiral_vase":true,"perimeters":1,"top_solid_layers":0,"fill_density":"0%"}` with `prusa_profile_configure_copy`. Check the original values first. Prusa requires each requested field to change.

Use `read` with `{"operation":"coverage","arguments":{}}` for a live exact-version summary.

The default inventory selects the newest known numeric installed release per slicer product. Older or unversioned duplicates are listed separately as legacy; raw discovery and exact slicer ID queries retain access. Pass `include_legacy: true` to return all installed versions. Experimental versions remain individually identified. Selection is not an upstream release check and does not transfer native proof between versions.
Pass `view: "operations"` or `view: "settings"` and a discovered `slicer_id` for per-operation/per-key states; `query`, `offset` and `limit` filter and paginate. `view: "official"` exposes the source-only official Orca command inventory. This is not a claim of installed execution parity.

For a migration, run Slyto with repeatable `--evidence-root PATH` options pointing to trusted prior local workspaces. The service reads their receipts without rewriting historical files and matches exact installation IDs and versions. Keep the original files available; relocated copies without a matching original are rejected. Local workspaces, journals and raw project values are not published. Coverage summaries are read-only and remain under the four-tool interface.

To regenerate the table before a release, save the local `read.coverage` summary as JSON, then run `python packaging/update_coverage_readme.py path/to/summary.json`. Only aggregate counts are written to the [technical coverage snapshot](COMPONENT_COVERAGE.md), not the main product README. Generate from the canonical local MCP with its stock receipt workspace and experimental evidence roots; an isolated experimental session is not a substitute for the stock coverage snapshot.
