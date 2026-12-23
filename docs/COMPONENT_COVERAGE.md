# Technical coverage snapshot

Evidence snapshot dated 2026-12-22, captured from the local 0.3.0a38 native runtime and documented in the 0.3.0a39 evidence and CI update (no new runtime handlers). Counts describe the observed evidence registry, not a clean installation or new handlers. The additional exposed/read component relative to the prior aggregate baseline has not been individually reconciled; the table conservatively excludes it (observed registry: Orca 653 exposed / 653 read; reconciled table: 652 / 652). This is a technical report, not the main product support list. See [advanced reference](ADVANCED.md) for live queries.

**Separate live registry observation (2026-12-23, Alpha.39):** 3,449 exposed / 3,388 read / 2,139 control across eight stable installations; experimental excluded. See [runtime evidence summary](https://github.com/velvet-workspace/slyto/pull/48#issuecomment-7985728429). This is a raw readback, not a reconciled update to the historical table below. It includes the previously excluded unreconciled Orca component (+1 exposed/read); the remaining 36 exposed/read components and all 149 control components are unreconciled and unexplained at row level. None of these deltas, including the previously excluded Orca component, receive new table credit. The table remains the prior reconciled snapshot. Isolated Alpha.40 candidate controls (historical native fixture at ancestor 7f2616b81f688d12cb53f907eb6d0d74ff3b2426, not exact-final-HEAD acceptance) `brim_type` and `counterbore_hole_bridging` are excluded from both snapshots.

<!-- SLYTO-COVERAGE-START -->
## Component coverage

Each unique native component is counted once per exact installed slicer version. Exposed means a supported Slyto route; source-only candidates and aliases are not achievements. Read/control require actual evidence. A component verified for both is counted once in each column; the two columns are not additive.

| Slicer | Version | Components exposed | Read verified | Control verified |
|---|---|---:|---:|---:|
| Anycubic Slicer Next | 2.0.0.7 | 354 | 347 | 282 |
| Bambu Studio | 02.09.02.65 | 583 | 544 | 300 |
| ElegooSlicer | 1.5.3.5 | 435 | 428 | 292 |
| Flash Studio Desktop | 1.7.25 | 364 | 364 | 282 |
| OrcaSlicer | 2.5.4 | 652 | 652 | 244 |
| OrcaSlicer (official experimental) | 02.08.01.55 | 1493 | 1491 | 712 |
| PrusaSlicer | 2.9.8 | 231 | 231 | 196 |
| QIDI Studio | 02.07.02.73 | 502 | 495 | 177 |
| Snapmaker Orca | 2.4.3 | 291 | 290 | 217 |

Native inventory remains incomplete for every target; totals are conservative lower bounds, not percentages of the complete slicer. Setting IDs are counted once per target and distinct verified scope, not once per value or handler; saved-project/profile evidence is not live-GUI parity. Composite actions and unqualified scopes remain backlog. No physical printer dispatch is verified.

Use read.coverage with view=components and an exact slicer_id for individual component status. Legacy diagnostics remain available for QA.
<!-- SLYTO-COVERAGE-END -->
