# Use, limitations and local data

Slyto is currently an alpha/pre-release integration. It is intended to prepare and inspect print projects with installed native slicers. Operation coverage is version-specific and evolving.

## Before relying on an output

- Work on copies of important projects and profiles; review the resulting settings and native outputs.
- Use only trusted MCP clients with access to the intended workspace. Review requested changes before accepting them, especially when working with a mutable live GUI session.
- Validate printer, nozzle, material, temperatures, geometry, support and toolpath suitability in the native slicer before printing. Native estimates are estimates, not guarantees of actual print time or material usage.
- Slyto does not independently certify G-code or physical safety. Physical printer dispatch is not implemented by default and is not verified in current coverage.

## Network and data handling

Slyto runs locally. The HTTP mode documented in the README binds to loopback; do not forward it directly to the internet. Other local processes may access that endpoint. Use a separate appropriately secured connection for remote clients. Use one controlling client for mutable GUI sessions.

Slyto can read project files, model geometry and slicer settings and create modified files, estimates, artifacts and local evidence. Retain local evidence only as necessary. Remember that a connected MCP host or AI provider may receive tool inputs and outputs according to its own configuration and terms; local execution does not guarantee that the connected model operates locally. Do not share private projects, access tokens or unredacted local logs in public issue reports.

These are operating recommendations, not newly imposed contractual terms or a replacement for the applicable software licenses and printer manufacturer's instructions.
