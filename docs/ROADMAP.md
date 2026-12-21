# Slyto development roadmap

Status is evidence-based and descriptive, not a release-date commitment. The public project is an alpha; "delivered" means the stated subset exists and has been demonstrated, not complete parity with every slicer or OS.

## Delivered

| Milestone | Evidence |
| --- | --- |
| Native slicer integration foundation (December 2026) | [0.2.4 standalone alpha](https://github.com/velvet-workspace/slyto/releases/tag/v0.2.4): saved project/profile read and write, model operations, native CLI slicing, G-code validation and native statistics. |
| Native live integration pilot | [0.2.5 alpha.1](https://github.com/velvet-workspace/slyto/releases/tag/v0.2.5-alpha.1): qualified official native Orca live read, write and slice workflow. Optional and exact-version-specific. |
| Four-tool local MCP facade | [0.3.0 alpha.1](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.1): typed operation catalog, local stdio and Streamable HTTP. The print tool reports availability, not physical dispatch. |
| Evidence-backed coverage | [alpha.2](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.2) and [alpha.8](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.8): exact-version read/control evidence, deduplication, scoped component identity and live query. |
| Current-version native profile discovery and control | [alpha.17](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.17), [alpha.19](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.19): newest installed stable inventory selection, original installed process presets and verified saved-profile routes. |
| Headless local runtime | [alpha.23](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.23): Windows background launcher and suppressed subprocess console windows; does not remove native GUI requirements. |
| Scoped native settings | [alpha.24–27](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.27): qualified native object, part and height-range read/write and reset for specific versions. |
| Eight native slicer families | [alpha.28](https://github.com/velvet-workspace/slyto/releases/tag/v0.3.0-alpha.28) adds Flash Studio Desktop native profile control; subsequent releases expand multi-preset and source-typed controls. Read/write coverage remains feature-specific. |

See [release history](../CHANGELOG.md) for ongoing increments and the actual released versions. Historical native evidence is not automatically transferred to newer slicer versions.

## In progress

- Expand Process settings (including scoped and inherited settings) on current stable slicer installations; qualify printer and filament settings and presets.
- Expand actual native read/write/execute support for projects, objects, parts, plates, support and modifiers, mesh transforms, painting and preview; preserve original inputs and verify effects.
- Reuse supported upstream/community implementations where suitable; qualify them through the same four-tool interface.
- Extend live-GUI integration when native API/CLI/plugin/IPC routes do not already meet the goal.
- Prepare distribution, onboarding, supported platform matrix, documentation and review evidence for public release.

## Planned

- Expand native and version-specific operation coverage further, including remaining scene, material/color, support/paint and history actions where the slicer makes them available.
- Validate native slicing, artifact export, estimates and recovery for every supported configuration that offers these capabilities.
- Release candidate qualification on clean machines and representative MCP clients, then official public release.
- Native physical printer dispatch and print-job management: a separate capability milestone with explicit permissions and actual safety/qualification requirements. No physical print is claimed today.

No separate Slyto GUI or replacement slicing engine is planned. Slyto uses the installed native slicer. New slicer targets are considered based on actual discovery, compatibility and evidence.

Technical proof remains available from the local MCP coverage endpoint and [technical coverage snapshot](COMPONENT_COVERAGE.md).
