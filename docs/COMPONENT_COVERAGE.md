# Technical coverage snapshot

Generated from the native runtime evidence. This is a technical report, not the main product support list. See [advanced reference](ADVANCED.md) for live queries.

<!-- SLYTO-COVERAGE-START -->
## Component coverage

Each unique native component is counted once per exact installed slicer version. Exposed means a supported Slyto route; source-only candidates and aliases are not achievements. Read/control require actual evidence. A component verified for both is counted once in each column; the two columns are not additive.

| Slicer | Version | Components exposed | Read verified | Control verified |
|---|---|---:|---:|---:|
| Anycubic Slicer Next | 2.0.0.7 | 354 | 347 | 202 |
| Bambu Studio | 02.09.02.65 | 583 | 544 | 277 |
| ElegooSlicer | 1.5.3.5 | 435 | 428 | 245 |
| Flash Studio Desktop | 1.7.25 | 364 | 364 | 169 |
| OrcaSlicer | 2.5.4 | 651 | 651 | 112 |
| OrcaSlicer (official experimental) | 02.08.01.55 | 1493 | 1491 | 712 |
| PrusaSlicer | 2.9.8 | 231 | 231 | 184 |
| QIDI Studio | 02.07.02.73 | 502 | 495 | 154 |
| Snapmaker Orca | 2.4.3 | 291 | 290 | 144 |

Native inventory remains incomplete for every target; totals are conservative lower bounds, not percentages of the complete slicer. Setting IDs are counted once per target and distinct verified scope, not once per value or handler; saved-project/profile evidence is not live-GUI parity. Composite actions and unqualified scopes remain backlog. No physical printer dispatch is verified.

Use read.coverage with view=components and an exact slicer_id for individual component status. Legacy diagnostics remain available for QA.
<!-- SLYTO-COVERAGE-END -->
