<p align="center">
  <img src="assets/slyto-hero.svg" alt="Slyto — layered print geometry" width="960">
</p>

<h1 align="center">Your slicers. One AI interface.</h1>

<p align="center">
  <strong>Universal local MCP for AI control of native 3D-printing slicers.</strong>
</p>

<p align="center">
  <a href="https://github.com/velvet-workspace/slyto/releases">Releases</a> &nbsp;·&nbsp;
  <a href="#get-started">Get started</a> &nbsp;·&nbsp;
  <a href="#supported-slicers">Supported slicers</a> &nbsp;·&nbsp;
  <a href="#development-milestones">Status</a> &nbsp;·&nbsp;
  <a href="docs/DEPENDENCIES.md">Requirements</a>
</p>

Slyto connects AI assistants and agents to the **native slicers you already use**, through the [Model Context Protocol (MCP)](https://modelcontextprotocol.io/). Inspect print projects, change supported settings, edit objects or plates, run native slicing and retrieve print estimates and output files through conversation or automation.

Slyto is not another slicing engine. It is an integration layer that works with installed native slicers. Designed for makers, print farms and developers building AI-assisted print preparation.

> **Alpha / active development.** Available operations depend on the installed slicer and exact version. Physical printer dispatch is not currently verified.

## How it works

<img src="assets/slyto-workflow-compact.svg" alt="AI client exchanges requests and results with Slyto, which routes supported operations to native slicers." width="960">

Your MCP-compatible AI client sends requests to the local Slyto server. Slyto discovers the installed slicer, routes supported operations to its native implementation, and returns available results.

## Four tools. One consistent interface.

| Tool | What it does |
| --- | --- |
| `read` | Discover slicers and operation schemas; inspect projects, objects, plates, profiles, settings and results. |
| `write` | Edit projects, settings, models and supported live state. |
| `slice` | Run native slicing and retrieve estimates and output artifacts. |
| `print` | Report printer dispatch availability; physical dispatch is not implemented by default. |

For example, an assistant could receive the request:

> Inspect my print project, change supported wall settings, slice the project and return the estimated time and material.

The assistant discovers the actual available operation schemas, then uses only the supported native operations. Results and capabilities vary by slicer and version.

## Supported slicers

Slyto has verified native read and control routes for these slicer families. Support is feature- and version-specific; this does not mean complete slicer or live-GUI control.

- [OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer)
- [Bambu Studio](https://bambulab.com/en/download/studio)
- [PrusaSlicer](https://www.prusa3d.com/p/prusaslicer/)
- [Snapmaker Orca](https://www.snapmaker.com/en-US/snapmaker-orca)
- [QIDI Studio](https://github.com/QIDITECH/QIDIStudio)
- [Anycubic Slicer Next](https://help.anycubic.com/en/software-and-app/new-page-anycubic-slicer-beta%28orca-version%29)
- [ElegooSlicer](https://github.com/ELEGOO-3D/ElegooSlicer)
- [Flash Studio Desktop (formerly Orca-Flashforge)](https://www.flashforge.com/pages/flash-studio-desktop)

These are the current integration targets. More slicers and platform combinations are evaluated as native capabilities become available. Install the slicer separately. For exact-version operation availability, query the local Slyto catalog and coverage API; see the [advanced reference](docs/ADVANCED.md).

## Development milestones

Slyto is in public alpha. Delivered milestones describe demonstrated capabilities, not full parity across every slicer.

### 🟢 Delivered

- Standalone MCP for native slicers and a unified four-tool interface (physical printing is still status-only).
- Saved project and profile inspection, editing and native slicing on qualified routes.
- Native estimates of time and material, plus export on qualified routes.
- Exact-version capability discovery and evidence-backed verification.
- Verified native control routes across eight slicer families (partial support).

### 🟠 In progress

- Native live settings and scoped object, part and height-range operations.
- Full coverage of Process settings across current stable slicers.
- Public release preparation, including installation and onboarding.

### ⚪ Planned / expanding

- Broader printer and filament settings, model and plate operations, support, modifiers, painting and undo/redo.
- Physical print dispatch and job management (not currently verified).

[Detailed roadmap](docs/ROADMAP.md) · [Release history](CHANGELOG.md) · [Public release checklist](docs/RELEASE_READINESS.md)

## Get started

**Requirements:** Python 3.11+, an installed native slicer and an MCP-compatible client. See [requirements and dependencies](docs/DEPENDENCIES.md).

### 1. Install Slyto

Download a wheel from [Releases](https://github.com/velvet-workspace/slyto/releases) and install it:

```sh
pip install path/to/slyto.whl
```

Or build from the repository with `pip install .`. Native slicers are installed separately.

### 2. Connect your MCP client

- **Local stdio:** run `slyto` (optionally `--workspace PATH`).
- **Local Streamable HTTP:** run `slyto --http 13633`, then connect to:

  `http://127.0.0.1:13633/mcp`

When a relay pools clients onto one MCP connection, start Slyto with `slyto --http 13633 --shared-http`. Each tool call starts with no selected slicer, profile, working project or GUI binding. Pass `slicer_id`, source, profile and a unique output path on each operation that needs them. A selection does not carry over to the next call. Use a dedicated connection without this flag for workflows that need session state. The workspace, evidence and physical devices remain shared. This option does not authenticate users or separate file permissions.

HTTP binds to loopback. Do not forward it directly to the internet; remote access requires a separately secured connection. Use one controlling client for a mutable live GUI session.

### 3. Discover available operations

Call the `read` tool with:

```json
{"operation":"catalog","arguments":{}}
```

Use the returned schemas to discover slicers (operation `slicers_discover`) and invoke supported operations. Call `read` with `{"operation":"coverage","arguments":{}}` for a live exact-version coverage summary.

## Documentation

- [Requirements and dependencies](docs/DEPENDENCIES.md): Python, native slicers, optional components and build requirements.
- [Advanced reference](docs/ADVANCED.md): exact-version coverage queries and migration.
- [Roadmap](docs/ROADMAP.md) · [Release readiness](docs/RELEASE_READINESS.md): milestone and release status.
- [Use, limitations and local data](docs/USE_AND_SAFETY.md): local access, safe preparation and printing limitations.
- [Changelog](CHANGELOG.md): release history.
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md): contributions and issue reporting.

## Licensing and attribution

This standalone distribution contains the isolated slicer implementation, public-source catalogs and tests, not the development workspace's history or operational evidence. Original Slyto material has no project-wide license grant at this time. Third-party licenses remain in effect; see [third-party notices](THIRD_PARTY_NOTICES.md) for source attribution and pinned provenance.

<p align="center">
  <img src="assets/slyto-icon.svg" alt="Slyto mark" width="40"><br>
  <a href="docs/BRAND.md">Brand assets</a> &nbsp;·&nbsp; <a href="https://github.com/velvet-workspace/slyto/issues">Report an issue</a>
</p>
