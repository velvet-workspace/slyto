# Third-party notices and attribution

Slyto is an independent integration for third-party slicer applications. The applications, their names and their respective source projects belong to their respective rights holders. No endorsement or official partnership is implied.

## Reused source and catalogs

The following attributions summarize the repository's existing provenance and do not replace upstream license terms or copyright notices.

- **OrcaMCP** ([source](https://github.com/okets/OrcaMCP/tree/54345988af9bb7a120f53915f0085a6a3ab149a7)): pinned schema catalog and derived inventory, not the complete application or native C++ implementation. See [provenance](universal_slicer/upstream/provenance.json), [publication changes](universal_slicer/upstream/publication-provenance.json) and [AGPL text](universal_slicer/upstream/LICENSE-AGPL-3.0.txt).
- **OrcaSlicer** ([source](https://github.com/OrcaSlicer/OrcaSlicer)): official inspector builders reused in the optional Orca script plugin, with modifications to the adapter. The plugin identifies itself as AGPL-3.0. See [plugin source](universal_slicer/plugins/velvetos_universal_control.py) and [pinned provenance](universal_slicer/plugins/provenance.json).
- **Bambu Studio, OrcaSlicer, PrusaSlicer, QIDI Studio, Snapmaker Orca **: definitions used in the [source settings catalog](universal_slicer/upstream/source-settings-catalog.json); the catalog records individual source URLs, revisions and hashes. Keep these data and upstream attribution together. [QIDI AGPL text](universal_slicer/upstream/LICENSE-QIDI-AGPL-3.0.txt).

- **ElegooSlicer** ([pinned source](https://github.com/elegooofficial/ElegooSlicer/tree/3f1042e9e44c4ad10a721d7c9432c8fe15205202)): literal settings catalog data from v1.5.3.5, not native implementation. Upstream [AGPL-3.0 license](https://github.com/elegooofficial/ElegooSlicer/blob/3f1042e9e44c4ad10a721d7c9432c8fe15205202/LICENSE.txt); [retained license text](universal_slicer/upstream/LICENSE-ELEGOO-AGPL-3.0.txt).

## Native applications and dependencies

Native slicers are separately installed; they are not relicensed by Slyto. See [requirements and dependencies](docs/DEPENDENCIES.md) for declared package requirements. Verify the licenses of exact resolved versions and retain all required notices in each release. This attribution inventory is not an exhaustive audit of the entire dependency tree.

## Project license status

No project-wide license has been granted in this repository at this time. Rights in original Slyto material are retained by the applicable rights holders. This statement does not restrict rights already granted under third-party licenses, alter upstream terms, or waive any applicable source-distribution obligations. The project-wide licensing decision remains pending.
