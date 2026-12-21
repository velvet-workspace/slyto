# Requirements and dependencies

## Runtime

- Python 3.11 or later for the Python package; native slicers are installed separately.
- An MCP-compatible client using local stdio or local Streamable HTTP.
- Access to the chosen slicer executable and project/workspace files. GUI support is exact-version and platform dependent.

Direct Python requirements declared in [pyproject.toml](../pyproject.toml):

| Dependency | Minimum | Purpose | Upstream license family |
| --- | --- | --- | --- |
| [mcp](https://github.com/modelcontextprotocol/python-sdk) | 1.29 | MCP server and transports | MIT |
| [jsonschema](https://pypi.org/project/jsonschema/) | 4.20 | Schema validation | MIT |
| [uvicorn](https://pypi.org/project/uvicorn/) | 0.35 | Local HTTP server | BSD |
| [starlette](https://pypi.org/project/starlette/) | 0.47 | ASGI HTTP integration | BSD-3-Clause |

These are declared lower bounds, not a complete lockfile or certification of all future dependency versions. Resolve and record exact installed versions and their transitive licenses for every distributable build.

## Build and optional components

- setuptools >=68 for wheel builds; PyInstaller for the optional portable packaging recipe.
- The included Rust paint core declares Rust edition 2021 and no third-party Cargo dependencies in its current manifest. A Rust toolchain is relevant to rebuilding that component, not a blanket runtime prerequisite.
- The optional Orca script plugin declares Python >=3.12 and NumPy in its script metadata; it uses Orca's own host environment.
- Optional SliceCraft CLI integration is installed separately; it is not bundled.
- Optional experimental Orca adapter requires the explicitly pinned native executable and data directory; normal use does not require it.

## Native slicers

Install slicers from their respective publishers and follow their installation and license terms. Discovery is not a promise of executable control. Use the exact-version coverage table in the [README](../README.md) and query the live registry before relying on a feature. No native slicer executable is provided by this Python package.

## Distribution checklist

For each wheel or portable release, resolve exact dependency versions, record package and license inventory (including transitive imports and bundled components), retain required notices and source obligations, and test the actual installation before claiming compatibility. See [third-party notices](../THIRD_PARTY_NOTICES.md). This document describes declared dependencies, not a finished release SBOM.
