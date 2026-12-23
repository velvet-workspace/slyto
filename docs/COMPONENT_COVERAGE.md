# Technical coverage snapshot

Evidence snapshot dated 2026-12-23, captured from the local 0.3.0a39 native runtime before the Alpha.40 candidate. These are observed registry counts, not a clean installation or new handlers. The historically unreconciled exposed/read component is included in the raw observed table but is not claimed as a new capability. Candidate Alpha.40 evidence is isolated and excluded from this table. This is a technical report, not the main product support list. See [advanced reference](ADVANCED.md) for live queries.

<!-- SLYTO-COVERAGE-START -->
## Component coverage

Each unique native component is counted once per exact installed slicer version. Exposed means a supported Slyto route; source-only candidates and aliases are not achievements. Read/control require actual evidence. A component verified for both is counted once in each column; the two columns are not additive.

| Slicer | Version | Components exposed | Read verified | Control verified |
|---|---|---:|---:|---:|
| Anycubic Slicer Next | 2.0.0.7 | 354 | 347 | 282 |
| Bambu Studio | 02.09.02.65 | 583 | 544 | 320 |
| ElegooSlicer | 1.5.3.5 | 435 | 428 | 292 |
| Flash Studio Desktop | 1.7.25 | 364 | 364 | 282 |
| OrcaSlicer | 2.5.4 | 655 | 655 | 294 |
| OrcaSlicer (official experimental) | 02.08.01.55 | 1493 | 1491 | 712 |
| PrusaSlicer | 2.9.8 | 231 | 231 | 199 |
| QIDI Studio | 02.07.02.73 | 502 | 495 | 219 |
| Snapmaker Orca | 2.4.3 | 325 | 324 | 251 |

Native inventory remains incomplete for every target; totals are conservative lower bounds, not percentages of the complete slicer. Setting IDs are counted once per target and distinct verified scope, not once per value or handler; saved-project/profile evidence is not live-GUI parity. Composite actions and unqualified scopes remain backlog. No physical printer dispatch is verified.

Use read.coverage with view=components and an exact slicer_id for individual component status. Legacy diagnostics remain available for QA.
<!-- SLYTO-COVERAGE-END -->
