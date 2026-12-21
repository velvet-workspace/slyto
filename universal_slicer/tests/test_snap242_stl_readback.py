"""Offline adapter regressions; fake CLI output is not native capability proof."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_exports as module
from universal_slicer.geometry import inspect_3mf


def native_info(dimensions=(20, 30, 10)):
    lines = []
    for prefix, values in (("size", dimensions), ("min", [-v / 2 for v in dimensions]),
                           ("max", [v / 2 for v in dimensions])):
        lines.extend(f"{prefix}_{axis} = {value}" for axis, value in zip("xyz", values))
    lines.extend(("number_of_facets = 12", "number_of_parts = 1", "volume = 6000", "manifold = yes"))
    return "\n".join(lines) + "\n"


def project_fixture(path):
    vertices = [(0, 0, 0), (20, 0, 0), (20, 30, 0), (0, 30, 0),
                (0, 0, 10), (20, 0, 10), (20, 30, 10), (0, 30, 10)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    mesh = '<vertices>' + ''.join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in vertices) + '</vertices>'
    mesh += '<triangles>' + ''.join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in faces) + '</triangles>'
    model = ('<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter">'
             '<resources><object id="1" type="model"><mesh>' + mesh + '</mesh></object></resources>'
             '<build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 125.5 121 0"/></build></model>')
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        archive.writestr('3D/3dmodel.model', model)
        archive.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="r0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
            '</Relationships>')


class Snap242StlReadbackContracts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='snap242-stl-contract-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.exe = self.root / 'snapmaker-orca.exe'
        self.exe.write_bytes(b'fake executable; never launched')
        self.source = self.root / 'source.3mf'
        project_fixture(self.source)
        self.original = self.source.read_bytes()
        self.target = {'id': 'snapmaker-test', 'name': 'Snapmaker Orca', 'version': '2.4.2',
                       'family': 'orca', 'path': str(self.exe)}
        self.output = self.root / 'out.stl'
        self.info_text = native_info()
        self.info_exit = 0
        self.mutate_output = self.mutate_source = self.multiple_exports = False
        self.calls = []

    def execute(self, argv, run, label, timeout):
        self.calls.append((label, list(argv)))
        stdout, stderr = run / (label + '.stdout.txt'), run / (label + '.stderr.txt')
        stdout.write_text(self.info_text if label == 'mesh-info' else '', encoding='utf-8')
        stderr.write_text('', encoding='utf-8')
        exit_code = self.info_exit if label == 'mesh-info' else 0
        if label == 'stl-export':
            directory = Path(argv[argv.index('--export-stls') + 1])
            (directory / 'native.stl').write_bytes(b'fake native STL, consumed only by fake CLI')
            if self.multiple_exports:
                (directory / 'second.stl').write_bytes(b'second fake STL')
        if label == 'mesh-info':
            if self.mutate_output:
                Path(argv[-1]).write_bytes(b'changed after native inspector input hash')
            if self.mutate_source:
                self.source.write_bytes(self.original + b'changed original fixture')
        if label == 'stl-reopen':
            destination = Path(argv[argv.index('--export-3mf') + 1])
            shutil.copyfile(self.source, destination)
        return {'status': 'completed' if exit_code == 0 else 'failed', 'exit_code': exit_code,
                'argv': list(argv), 'stdout_path': str(stdout), 'stderr_path': str(stderr)}

    def export(self, *, target=None, geometry_reader=inspect_3mf, output=None):
        with patch.object(module.native, '_execute', side_effect=self.execute):
            return module.export_stl(target or self.target, self.source, output or self.output,
                                     self.root, geometry_reader=geometry_reader)

    def assert_original_preserved(self, result):
        self.assertTrue(result['input_unchanged'])
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertEqual(json.loads((Path(result['evidence_directory']) / 'receipt.json').read_text())['status'], result['status'])

    def test_exact_current_route_uses_existing_native_reader_and_no_project_renderer(self):
        with patch.object(module.native, 'build_export_args', side_effect=AssertionError('Raw STL -> 3MF must not run')):
            result = self.export()
        self.assertEqual([label for label, _ in self.calls], ['stl-export', 'mesh-info'])
        self.assertFalse(any('--export-3mf' in argv for _, argv in self.calls))
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(result['verification_scope'], 'native_stl_import_info_dimensions')
        self.assertEqual(result['readback']['status'], 'native_mesh_info_passed')
        self.assertEqual(result['readback']['comparison']['checks'], {'dimensions_mm': True})
        inspection = result['readback']['inspection']
        self.assertEqual(inspection['method'], 'native_cli_mesh_info')
        self.assertTrue(inspection['executable_unchanged'])
        self.assertEqual(inspection['input']['sha256'], result['artifact']['sha256'])
        self.assertTrue(result['readback']['artifact_unchanged'])
        self.assertTrue(Path(inspection['receipt_path']).is_file())
        self.assertNotEqual(inspection['info']['objects'][0]['bbox_mm'], result['input']['geometry']['bbox_mm'])
        self.assert_original_preserved(result)

    def test_other_versions_and_brand_keep_the_original_native_reopen_route(self):
        for index, changes in enumerate(({'version': '2.4.1'}, {'version': '2.4.3'}, {'name': 'OrcaSlicer'})):
            with self.subTest(changes=changes):
                self.calls.clear()
                target = {**self.target, **changes}
                result = self.export(target=target, output=self.root / f'other-{index}.stl')
                self.assertEqual(result['status'], 'verified')
                self.assertEqual([label for label, _ in self.calls], ['stl-export', 'stl-reopen'])
                self.assertEqual(result['verification_scope'], 'native_stl_reimport_bounds')
                self.assertEqual(result['readback']['status'], 'native_reopen_passed')
                self.assertNotIn('inspection', result['readback'])
                self.assert_original_preserved(result)

    def test_failed_info_preserves_execution_and_does_not_fall_back(self):
        self.info_exit = 17
        result = self.export()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['readback']['inspection']['execution']['exit_code'], 17)
        self.assertEqual([label for label, _ in self.calls], ['stl-export', 'mesh-info'])
        self.assertTrue(self.output.exists())
        self.assert_original_preserved(result)

    def test_unreadable_native_info_is_not_success_from_process_exit_alone(self):
        self.info_text = 'native logging without mesh measurements\n'
        result = self.export()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['readback']['execution']['exit_code'], 0)
        self.assertEqual(result['readback']['inspection']['status'], 'failed')
        self.assert_original_preserved(result)

    def test_changed_dimensions_fail_independent_measurement(self):
        self.info_text = native_info((21, 30, 10))
        result = self.export()
        self.assertEqual(result['readback']['inspection']['status'], 'verified')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['readback']['comparison']['checks'], {'dimensions_mm': False})
        self.assert_original_preserved(result)

    def test_multiple_native_meshes_are_not_silently_reduced_to_the_first(self):
        self.info_text = native_info() + native_info()
        result = self.export()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['readback']['inspection']['info']['object_count'], 2)
        self.assertIn('exactly one mesh', result['error'])
        self.assert_original_preserved(result)

    def test_missing_independent_geometry_cannot_be_verified(self):
        result = self.export(geometry_reader=None)
        self.assertEqual(result['readback']['inspection']['status'], 'verified')
        self.assertEqual(result['readback']['comparison']['status'], 'unmeasured')
        self.assertEqual(result['status'], 'failed')
        self.assert_original_preserved(result)

    def test_output_mutation_during_native_readback_is_retained_as_failure(self):
        self.mutate_output = True
        result = self.export()
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['readback']['artifact_unchanged'])
        self.assertFalse(result['readback']['inspection']['input_unchanged'])
        self.assertNotEqual(module.native._sha256(self.output), result['artifact']['sha256'])
        self.assert_original_preserved(result)

    def test_original_project_mutation_cannot_leave_a_verified_outer_receipt(self):
        self.mutate_source = True
        result = self.export()
        self.assertEqual(result['readback']['status'], 'native_mesh_info_passed')
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['input_unchanged'])
        retained = json.loads((Path(result['evidence_directory']) / 'receipt.json').read_text())
        self.assertEqual(retained['status'], 'failed')

    def test_existing_output_and_multiple_exports_do_not_reach_native_readback(self):
        self.output.write_bytes(b'keep existing')
        with self.assertRaisesRegex(ValueError, 'Output already exists'):
            self.export()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.output.read_bytes(), b'keep existing')
        self.output.unlink()
        self.multiple_exports = True
        result = self.export()
        self.assertEqual(result['status'], 'multiple_outputs')
        self.assertEqual(len(result['native_artifacts']), 2)
        self.assertEqual([label for label, _ in self.calls], ['stl-export'])
        self.assertFalse(self.output.exists())
        self.assert_original_preserved(result)


if __name__ == '__main__':
    unittest.main()
