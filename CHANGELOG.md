# Changelog

## 0.3.0a61 - Native Orca statistics and shared catalog bounds

- Export the original OrcaSlicer 2.5.5 statistics alongside validated local G-code. Verify the generator before publishing the pair. Plate selection support is unchanged.
- Source 123 existing numeric limits from agreeing vendor catalogs. Preserve the existing scopes, aliases, exceptions and public schemas.

## 0.3.0a60 - Preserve verified geometry on paint inspection errors

- Return partial evidence when the optional native paint call raises a runtime error after a successful mesh comparison. Bounds mismatches and changed inputs still fail.

## 0.3.0a59 - Flash STL import and native compatibility

- Import one STL into a saved Flash Studio Desktop 1.7.26 project using project_transform_copy and an explicit Adventurer 5M 0.4 mm single-filament profile. Flash performs the transform, settings export, project export and reopen. Slyto stages a centered plate with mesh-derived previews. Scale and quarter turns are supported up to 200,000 facets within the preview budget. Select a centered XY profile for local slicing. Bare CLI export and assembly-list import remain guarded.
- Re-encode attribute-free zero-header binary STL in an isolated directory for Flash project import and the ECC2 local profile mode. Check every float exactly. Require the matching ECC2 geometry and the four 0.4 mm U1 nozzles.
- Normalize redundant zeros on explicit Snapmaker Orca 2.4.3 overhang speeds for G-code readback. Keep the Slyto profile wrapper with the process file.

## 0.3.0a58 - Saved projects and local model compatibility

- OrcaSlicer 2.5.5 X-Plus 5 accepts model-dependent progress and layer counts only within the known startup block. All seven original line-specific motion diagnostics remain in raw validation.
- For local STL verification, opt into "orca_u1_04" or "ecc2_prime_in_bounds" via slice_local.local_profile_mode. U1 0.4 uses the installed Orca cache for start, end and tool-change templates. The ECC2 fixture moves its prime line to Y +1.2 mm. These copies are for offline evaluation only. Keep the original profiles for hardware review.
- Snapmaker Orca 2.4.3 ignores overhang_totally_speed in JSON. Retain the Slyto wrapper to replay its explicit single-value edit through the native CLI. Check settings export and the G-code settings footer.
- Flash Studio Desktop 1.7.26 uses project_transform_copy for saved 3MF projects with model and process metadata. Use mesh_transform_copy for STL output. Direct mesh-to-project and assembly exports are blocked because they can crash the vendor DLL.

## 0.3.0a57 - Snapmaker Orca process profile copies

- Check the full native export for unrelated changes, including retraction overrides outside the editable process profile. Report additional key names without publishing their values.
- Explain how to pass an explicit installation ID when a shared HTTP relay cannot use a previous selection.
- For Snapmaker Orca 2.4.3, preserve the single flow variant when the native engine exports a scalar process preset as a one-element array. Keep explicit arrays and strict readback checks.

## 0.3.0a56 - Repair one defect in native_inspect

- `universal_slicer/native_inspect.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a55 - Shared HTTP relays

- Add opt-in per-call state isolation for relays that share a single MCP connection. Direct HTTP and stdio clients keep their existing selection behavior.

## 0.3.0a54 - Independent HTTP sessions

- Keep the selected slicer, process profiles, working copy and GUI bindings local to each HTTP session.
- Preserve shared workspace evidence and serialized operations across clients.
- Enable internal bridge density edits for Snapmaker Orca 2.4.3 and Flash Studio Desktop 1.7.26, plus internal bridge filtering for Flash Studio Desktop 1.7.26.

## 0.3.0a53 - Native Process profiles and coverage reporting

- Add exact release checks for bridge, seam, wipe and shell edits on Snapmaker Orca 2.4.3, ElegooSlicer 1.5.3.5, Anycubic Slicer Next 2.0.0.7 and Flash Studio Desktop 1.7.26. The supported keys vary by target.
- Allow explicit arrays for untyped scalar presets when the native engine exports the same number of elements. Validate every value on reopen.
- Separate unresolved writes from keys with both successful and failed attempts in the live coverage summary.

## 0.3.0a52 - OrcaSlicer 2.5.5 and Flash Studio Desktop 1.7.26

- Read bundled Orca Process presets from version 2 vendor caches and nested JSON presets.
- Add the Orca 2.5.5 settings catalog and qualify bridge, seam, wipe and shell changes.
- Adapt the original X-Plus 5 chamber placeholder on a temporary machine copy. Retain raw clearance diagnostics for the exact OEM startup during local slicing.
- Support Flash Studio Desktop 1.7.26 Process presets.
- Report provider launch errors with their command and operating system reason.

## 0.3.0a51 - Repair one defect in providers

- `universal_slicer/providers.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a50 - Repair one defect in providers

- `universal_slicer/providers.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a49 - Repair one defect in cad_profile_helpers

- `universal_slicer/cad_profile_helpers.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a48 - Repair one defect in native_inspect

- `universal_slicer/native_inspect.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a47 - Repair one defect in version_cache

- `universal_slicer/version_cache.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a46 - Repair one defect in installed_process

- `universal_slicer/installed_process.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a45 - Repair one defect in facade

- `universal_slicer/facade.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a44 - Repair one defect in native_inspect

- `universal_slicer/native_inspect.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a43 - Repair one defect in facade

- `universal_slicer/facade.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a42 - Repair one defect in version_cache

- `universal_slicer/version_cache.py`: one defect that the automatic audit of the installed file found, with a test.

## 0.3.0a41 - Preserve native coverage evidence and add Elegoo source metadata

- Add the exact ElegooSlicer 1.5.3.5 source settings catalog (814 retained declarations), with pinned upstream source identity and license notice. Source metadata alone is not native exposure or control evidence.
- Preserve native-verified setting keys when a source catalog is incomplete, and retain failed-only attempts in a separate paginated diagnostic instead of counting them as exposed or controlled.
- Add typed saved-profile controls `wipe_into_infill` and `wipe_into_objects` for exact PrusaSlicer 2.9.8. Both passed isolated native MCP save/reopen on the PR #53 candidate; this is not proof of per-object purge behavior.
- No GUI parity or physical print capability is claimed. Production metrics and the two candidate controls must be read back after installation.

## 0.3.0a40 - Exact literal native enum registration support

- Recognize literal C++ enum `emplace_back` alongside `push_back`; reject partial lists when an append is dynamic or duplicated. Regenerate the retained catalog using the eight existing pinned source identities and SHA-256 checks. The change adds literal metadata to 42 declarations and removes one incomplete QIDI enum list; source facts alone are not native coverage.
- Candidate native MCP fixture at 7f2616b81f688d12cb53f907eb6d0d74ff3b2426 on OrcaSlicer 2.5.4 verified two distinct saved-profile controls: `brim_type` (auto_brim to brim_ears) and `counterbore_hole_bridging` (none to partiallybridge). Requested effects verified, input and source profiles unchanged, no unrequested changes and no physical print. That commit is an ancestor of the Alpha.40 release candidate; the parser and tests changed afterward, while the regenerated catalog did not. This historical isolated evidence is not an exact-final-HEAD native acceptance result. Post-deploy counts must be read back separately.
- The 2026-12-23 Alpha.39 production runtime readback observed 3,449 exposed / 3,388 read / 2,139 control across eight stable installations; experimental evidence is separate. These are reported registry counts, not a complete inventory or a claim of Alpha.40 installation. The raw observation includes the previously excluded unreconciled Orca component (+1 exposed/read); it is not new capability credit. Relative to the historical reconciled table, the remaining 36 exposed/read components and all 149 control components are unreconciled and unexplained at row level; none receive new table credit. The historical table is unchanged. See the [runtime evidence summary](https://github.com/velvet-workspace/slyto/pull/48#issuecomment-7985728429).

## 0.3.0a39 - OrcaSlicer 2.5.4 native Process evidence

- Record evidence for 90 additional exact-version saved Process controls already supported by the Alpha.38 executable in three isolated native profile-copy and readback batches (32, 32, 26) using the published Alpha.38 wheel and the existing typed route. Original profiles and input hashes unchanged, no unrequested effective changes. One candidate did not qualify for a distinct native effective-value write and was not counted. No physical printing. This is saved-profile evidence, not full GUI or toolpath parity.
- Baseline reconciliation: the prior technical snapshot still showed 146 Orca controls (Alpha.37). Before these three batches, the live Alpha.38 readback was 154 (five already verified companion settings and three Alpha.38 bridge controls). The Orca snapshot therefore rises by 98, of which only 90 are new in these batches. Stable-installation control totals were 1892 in the prior published table, 1900 at the live Alpha.38 baseline, and 1990 after these three batches (1900 + 90). Each count is a unique verified component, not a count of receipts or values.
- Evidence snapshot from the Alpha.38 runtime on 2026-12-22: stable installations 3413 exposed / 3352 read / 1990 control; OrcaSlicer 2.5.4 653 / 653 / 244. The aggregate registry also reports one additional exposed/read component relative to the baseline; its distinct identity has not been reconciled and is not claimed as a new capability. The unresolved component adds no control credit: the control count is 1990 both before and after excluding it. Conservative reconciled totals excluding that component: 3412 exposed / 3351 read / 1990 control; Orca 652 / 652 / 244. Experimental evidence is separate; native inventories remain incomplete.
- Alpha.39 changes the runtime release version metadata and technical evidence snapshot, with no new runtime behavior. Hosted standalone CI additionally pins the macOS ARM64 runner to macos-15 while preserving the existing check name, architecture and test steps. No new handler or bundled runtime receipts are introduced; the published Alpha.38 executable already supported the tested saved-profile route. This snapshot is not proof of Alpha.39 installation or of the same evidence being present on another machine.

## 0.3.0a38 - OrcaSlicer 2.5.4 bridge controls

- Enable exact-version saved Process control of bridge_density, internal_bridge_density and internal_bridge_flow on OrcaSlicer 2.5.4. Existing Orca 2.5.2 and Snapmaker Orca 2.4.2 constraints remain in place.
- Preserve exact installation identity when normalizing typed profile-copy edits; reject unsupported targets before write. Isolated native saved-profile readback verified the three requested controls and preserved source profiles and unrelated effective settings. No physical printing.

## 0.3.0a37 - Native Process evidence increment

- Qualified 24 additional native Process controls relative to Alpha.36's published snapshot using existing routes: Anycubic Slicer Next 2.0.0.7 (+4), Flash Studio Desktop 1.7.25 (+4), Bambu Studio 02.09.02.65 (+1), Snapmaker Orca 2.4.3 (+3), OrcaSlicer 2.5.4 (+12).
- Verified the Anycubic and Flash compound spiral-mode request with its required settings and isolated support-related settings. Bambu and Snapmaker brim type, Snapmaker counterbore bridging and ironing pattern were verified using native saved-profile copies. Inputs and unrelated effective settings were unchanged. These are saved-profile controls, not full live GUI or toolpath parity.
- OrcaSlicer 2.5.4: qualified 12 additional saved-profile controls spanning acceleration, infill, brims, first-layer compensation, ironing and fuzzy skin. Exact source declarations supplied input hypotheses only; actual native export and changed-value readback verified the effects. Two other candidates were rejected by existing version gates; six companion candidates remain unqualified. None are counted.
- Exact-runtime aggregate snapshot: 4,905 exposed, 4,842 read verified, 2,604 control verified. The additional exposed/read component is evidence-backed coverage accounting, not a newly implemented handler. All native inventories remain incomplete. No physical printer dispatch.

## 0.3.0a36 - Stable native Process crosswalk

- Qualified 138 additional stable native Process controls by reusing source-declared family setting types as input hypotheses and verifying through the exact installed native parser; no code duplication, exact saved readback, original inputs preserved, no unrequested effective changes. Per-target delta {'anycubic-slicer-next-d78a4852': 56, 'bambu-studio-7d83e0b3': 1, 'elegooslicer-d1ef30cb': 27, 'flash-studio-desktop-f485f4ba': 52, 'orcaslicer-d15e9367': 0, 'prusaslicer-5bb7965b': 0, 'qidi-studio-49ac3160': 1, 'snapmaker-orca-51a51e71': 1, 'orca-official-experimental:02.08.01.55': 0}; total {'exposed': 4904, 'read_verified': 4841, 'control_verified': 2580}. No physical print.

## 0.3.0a35 - Stable native Process subsets

- Qualified 19 additional stable native Process controls by isolating previously proven native values from mixed-result batches; no code duplication, exact saved readback, original inputs preserved, no unrequested effective changes. Per-target delta {'anycubic-slicer-next-d78a4852': 5, 'bambu-studio-7d83e0b3': 0, 'elegooslicer-d1ef30cb': 5, 'flash-studio-desktop-f485f4ba': 3, 'orcaslicer-d15e9367': 3, 'prusaslicer-5bb7965b': 0, 'qidi-studio-49ac3160': 3, 'snapmaker-orca-51a51e71': 0, 'orca-official-experimental:02.08.01.55': 0}; total {'exposed': 4904, 'read_verified': 4841, 'control_verified': 2442}. No physical print.

## 0.3.0a34 - Stable slicer native Process controls

- Expanded all eight stable native slicer Process routes; existing profile writers, exact native saved readback and preserved original profiles. Delta {'anycubic-slicer-next-d78a4852': 15, 'bambu-studio-7d83e0b3': 21, 'elegooslicer-d1ef30cb': 15, 'flash-studio-desktop-f485f4ba': 54, 'orcaslicer-d15e9367': 19, 'prusaslicer-5bb7965b': 12, 'qidi-studio-49ac3160': 19, 'snapmaker-orca-51a51e71': 69, 'orca-official-experimental:02.08.01.55': 0}, aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 2423}. No physical print. Experimental Orca unchanged. Public roadmap/README managed separately by PR #38.

## 0.3.0a33 - Native global and Prusa Process controls

- Native global Orca Process controls and Prusa 2.9.8 saved profile writer reuse. Verified actual value change and restoration / native save-reopen; delta {'anycubic-slicer-next-d78a4852': 0, 'bambu-studio-7d83e0b3': 0, 'elegooslicer-d1ef30cb': 0, 'flash-studio-desktop-f485f4ba': 0, 'orcaslicer-d15e9367': 0, 'prusaslicer-5bb7965b': 4, 'qidi-studio-49ac3160': 0, 'snapmaker-orca-51a51e71': 0, 'orca-official-experimental:02.08.01.55': 98}, aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 2199}. No physical print.

## 0.3.0a32 - Native source-typed and vector Process controls

- Native multi-preset Process control using existing native profile and official scoped setting writers, verified changed settings and exact source/fixture restoration. New verified control delta by installation: {'anycubic-slicer-next-d78a4852': 9, 'bambu-studio-7d83e0b3': 24, 'elegooslicer-d1ef30cb': 26, 'flash-studio-desktop-f485f4ba': 10, 'orcaslicer-d15e9367': 0, 'prusaslicer-5bb7965b': 0, 'qidi-studio-49ac3160': 0, 'snapmaker-orca-51a51e71': 12, 'orca-official-experimental:02.08.01.55': 125}. Aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 2097}. No physical printing, no new slicing engine.

## 0.3.0a31 - Bambu native vector Process control

- Bambu Studio 02.09.02.65 H2D vector Process setting ['top_solid_infill_flow_ratio'], using exact installed BBL seven-slot preset values and the existing native profile editor. Native before/after readback and input/unrelated settings preserved; aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 1891}. No physical printing.

## 0.3.0a30 - Prusa native Process settings

- Reuse and independently requalify existing PR #25 six exact Prusa 2.9.8 controls: ['extruder_clearance_height', 'extruder_clearance_radius', 'gcode_comments', 'gcode_label_objects', 'gcode_resolution', 'solid_infill_every_layers']. Native saved INI change/reopen, unchanged source and unrelated values. Aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 1890}. No physical printing.

## 0.3.0a29 - Native multipreset Process controls

- Native multi-preset Process control using existing native profile and official scoped setting writers, verified changed settings and exact source/fixture restoration. New verified control delta by installation: {'anycubic-slicer-next-d78a4852': 11, 'bambu-studio-7d83e0b3': 0, 'elegooslicer-d1ef30cb': 42, 'flash-studio-desktop-f485f4ba': 72, 'orcaslicer-d15e9367': 3, 'prusaslicer-5bb7965b': 0, 'qidi-studio-49ac3160': 5, 'snapmaker-orca-51a51e71': 30, 'orca-official-experimental:02.08.01.55': 13}. Aggregate {'exposed': 4904, 'read_verified': 4841, 'control_verified': 1884}. No physical printing, no new slicing engine.

## 0.3.0a28 - Flash native Process profile controls

- Flash Studio Desktop 1.7.25: reuse existing native CLI and Process profile copy implementation. Verified 87 changed Process keys through the installed engine, preserves original profile/model and unrelated eligible keys; Flash coverage {'exposed': 364, 'read_verified': 364, 'control_verified': 87}. Saved 3MF export remains unsupported (native crash); no GUI or physical printing claim.

## 0.3.0a27 - Native scoped Process batches

- Expanded native Orca height-range numeric and scoped boolean Process control via live Slyto, verified change and restored inherited values in QA; new 132, qualified {'height_range': 98, 'object': 17, 'part': 17}, {'exposed': 1493, 'read_verified': 1491, 'control_verified': 476}. No physical print.

## 0.3.0a26 - Native height range Process controls

- Native height range creation, settings reads and scoped writes with explicit coordinates and inherited reset; verified {'range_read': 184, 'range_control': 3, 'range_lifecycle': 1}, {'exposed': 1493, 'read_verified': 1491, 'control_verified': 344}. Range removed after isolated QA. No physical print.

## 0.3.0a25 - Native scoped Process batches

- Expanded native Orca scoped numeric Process control via live Slyto, verified change and restored inherited values in QA; new 224, qualified {'object': 143, 'part': 81}, {'exposed': 1308, 'read_verified': 1306, 'control_verified': 340}. No physical print.

## 0.3.0a24 - Native scoped Process controls

- Native Orca object and part setting overrides, exact scope and provenance checks, null reset restoring inherited values; verified {'object': 3, 'part': 3}, {'exposed': 1308, 'read_verified': 1306, 'control_verified': 116}. No physical print.

## 0.3.0a23 - Headless Windows runtime

- Prevent console windows from native subprocesses, discovery, live bridge, gcode slicing and UI automation helpers without disabling slicer GUIs.
- Add a file-logged HTTP-only headless launcher for interactive Windows scheduled tasks.

## 0.3.0a22 - Reuse native official Orca scope operations

- Reuse official settings_get directly for object and part overrides; explicit indices, effective values and provenance. Scoped writes and height-range remain unqualified; the isolated app reported a pending compatibility dialog. Existing global write is unchanged. Exact official version 02.08.01.55: {'exposed': 1308, 'read_verified': 1306, 'control_verified': 110}; stock coverage unchanged. No physical print.

## 0.3.0a21 Ã¢â‚¬â€ Dagu native coverage increment

- Native resolved Process profile copy and readback: 174 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a20 â€” Dagu native coverage increment

- Native resolved Process profile copy and readback: 170 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a19 - Installed Process preset discovery

- Read original vendor Process presets across qualified current stable installations, including Prusa print INI sections and Flash vendor presets. Exact profile selectors, per-key file provenance and native saved values; no live effective or control claim.
- 671 additional unique verified read components through the four-tool MCP. No physical printing.

## 0.3.0a18 â€” Dagu native coverage increment

- Native saved-project write/readback: 150 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a17 - Current stable exact-version coverage

- Active inventory selects one newest installed stable release per product; historical versions and receipts remain accessible separately.
- Exact pinned PrintConfig declarations added for Orca 2.5.4, Prusa 2.9.8 and Snapmaker Orca 2.4.3, with no automatic transfer of proof.
- Prusa 2.9.8: 172 additionally verified native saved-profile controls. Flash 1.7.25 system preset readback; Snapmaker 2.4.3 offline slicing verified. Orca 2.5.4 native settings reads; unresolved write/slicing limitations remain.
- No physical printing.

## 0.3.0a16 - Prusa and Flash Process coverage

- PrusaSlicer 2.9.7: 120 newly verified Process controls on native saved INI copies, with native reopen and unrelated-value preservation.
- Flash Studio Desktop 1.7.24: 235 original installed system Process preset values read through Slyto; live effective profile and control not yet verified.
- Exact-version partial inventories; no physical printing.

## 0.3.0a15 - Process settings coverage increment

- Process settings across native Orca and stock exact-version routes: 44 additional unique verified control identities, with native readback on isolated fixtures or project/profile copies. Prioritize all left-panel settings and modes; complete source inventory is not yet established. No physical printing.

## 0.3.0a14 - Process settings coverage increment

- Official native Orca MCP Process settings: 60 additional unique verified control identities, with native readback and isolated fixture restoration. Prioritize all left-panel settings and modes; complete source inventory is not yet established. No physical printing.

## 0.3.0a13 - Correct aggregate coverage publication

- Preserve the existing verified stock coverage from the canonical live MCP and add the official native experimental row: 3,988 exposed, 3,836 read, 1,022 control across exact versions. The alpha.12 isolated workspace snapshot underreported stock evidence; the live implementation retained it. No change to native actions or physical printing.

## 0.3.0a12 - Official Orca experimental MCP coverage

- Adopt official native MCP settings list, preset discovery, object detail, effective object settings, project and plate settings, qualified object/plate controls under the four Slyto tools.
- Report exact official experimental version 02.08.01.55 separately: 811 exposed, 809 read, 6 control. Source-only eligible scopes excluded. No physical printing.

## 0.3.0a11 - Prusa native settings and coverage identity audit

- Verified 26 additional PrusaSlicer 2.9.7 settings over the Slyto facade with native saved profile reopen and source preservation.
- Audited deployed MCP component rows for unique IDs and matching read/control counts. Read/control overlap is intentional and not additive.
- No physical printing.

## 0.3.0a10 â€” Dagu native coverage increment

- Community-derived scoped native write/readback: 31 additional verified native control components across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a9 - Exact scoped component evidence

- Recover object, part, height-range and material settings from retained exact-version, verified native receipts. Recheck saved write artifact hashes and merge aliases. Separate scopes only where independently controlled.
- Reuse prior verified operations rather than repeat tests; 10 object-level setting components recovered, with additional part/height-range counts in the live component view. No physical printing.

## 0.3.0a8 - Native component coverage and Prusa profile control

- Three primary metrics per exact slicer: exposed native components, verified read, verified control. Alias and receipt counts excluded. Incomplete inventory is explicit; no false full-slicer percentages.
- Add native PrusaSlicer 2.9.7 saved INI copy write route with typed settings, reopen verification and source preservation; 31 requested changes verified on isolated fixture. No physical print.
- Component detail via read.coverage view=components; retain legacy diagnostics for QA only.

## 0.3.0a7 â€” Dagu native coverage increment

- Native saved-project write/readback: 86 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a6 - Exact runtime setting coverage

- Count proven native profile keys even when no pinned upstream schema exists; label these runtime-mapped, never full source inventory.
- Reject unproven and sensitive key names; preserve source-mapped counts and exact installation/version isolation.
- Regenerate README: 726 verified setting/installation write pairs. No physical printing.

## 0.3.0a5 â€” Dagu native coverage increment

- Native saved-project write/readback: 85 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a4 â€” Dagu native coverage increment

- Native saved-project write/readback: 351 additional verified setting keys across exact installed versions, with failures retained separately.
- Regenerated aggregate README coverage from the deployed MCP. No physical printer dispatch.

## 0.3.0a3 — native setting verification increment

- Six previously unverified process-setting writes each on OrcaSlicer 2.5.2, Bambu Studio 02.09.02.65 and Snapmaker Orca 2.4.2. Native project copy/reopen and requested readback passed via local four-tool MCP.
- Updated aggregate README coverage: 105 verified setting writes across the mapped exact versions; no physical printing.

## 0.3.0a2 — evidence-backed coverage

- Read coverage summary and paginated operation, setting and official Orca source inventories without adding public tools.
- Read-only historical evidence roots, original receipt validation, duplicate/conflict detection, exact native version evidence reuse.
- Separate conservative native key read/write counts, failures and optional experimental journals.
- Regenerate per-slicer release README table from the local aggregate summary.

## 0.3.0a1 — Slyto local four-tool API

- Four public tools: read, write, slice, print; catalog retains original operation schemas and validation.
- Built-in loopback Streamable HTTP plus stdio, with optional legacy-tool mode for old integrations.
- Native print dispatch remains unavailable; print.status reports this explicitly.
- Accept explicitly selected portable slicer folders independently of their directory names.
- Standalone distribution build recipe and Slyto CLI.

## 0.2.5a1 — experimental Orca live adapter

- Opt-in official native loopback read/write/slice adapter with exact binary pin and interactive process binding.
- Native process setting readback, time/material/layer statistics and fresh G-code export.
- Verified isolated live 3-to-4 wall workflow; no physical print or broad native command dispatch.

## 0.2.4 â€” initial standalone distribution

- Native saved-project and profile read/write, model operations, native CLI slicing, G-code validation.
- Exact-version typed seam gap and wipe speed percentages.
- Explicit plate selection and native statistics export with duplicate JSON keys and XML DTD rejection.
- Reverify both published G-code/statistics hashes after linking; never delete another writer's output.
- Extract existing profile and startup validation helpers to remove the core workspace dependency.
- Existing attribution and upstream source catalogs retained.
- Experimental Orca live integration is a separate opt-in candidate, not part of this baseline.
