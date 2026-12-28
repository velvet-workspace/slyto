# Contributing to Slyto

The product aims to expose as many native slicer components as possible through four public MCP tools: read, write, slice and print. Avoid adding a separate top-level tool per feature.

Please open an issue describing the slicer, exact application version, operating system, capability and expected native result. Include a minimal shareable reproduction; omit credentials and proprietary files.

For pull requests, separate feature additions from fixes, preserve version-specific validation, include reproducible tests and distinguish source-derived candidates from native read/control evidence. Preserve all upstream licenses and provenance when reusing external material. Do not claim physical print support based on mock or source-only tests.

The project-wide license is pending. Do not assume public visibility grants an unrestricted license; discuss contribution rights with the maintainers before submitting external code.

## Native capabilities and compatibility

Use existing vendor commands, installed profile discovery and version-matched catalog metadata first.
Manual expansion of the typed setting table is paused. Preserve its current contract, including
aliases, scope restrictions and intentional overrides. Source declarations alone do not prove a
write worked. Test the saved copy with the original engine and check the resulting artifact.
Measure successful tasks and elapsed time on identical inputs. Keep physical printing out of tests.
