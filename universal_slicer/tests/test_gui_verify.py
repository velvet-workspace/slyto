"""Saved-state false-positive regressions; no GUI process is started."""
import copy
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer.gui_verify import validate_expected, verify_saved_action
from universal_slicer.geometry import inspect_3mf
from universal_slicer.providers import digest


class SavedGuiState(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.artifact = self.root / "saved.3mf"
        # Small valid tetrahedral test fixture; production uses the native writer.
        with zipfile.ZipFile(self.artifact, "w") as archive:
            archive.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
            archive.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
            archive.writestr("3D/3dmodel.model", '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
                '<resources><object id="1" type="model"><mesh><vertices>'
                '<vertex x="0" y="0" z="0"/><vertex x="20" y="0" z="0"/>'
                '<vertex x="0" y="30" z="0"/><vertex x="0" y="0" z="10"/>'
                '</vertices><triangles><triangle v1="0" v2="2" v3="1"/>'
                '<triangle v1="0" v2="1" v3="3"/><triangle v1="0" v2="3" v3="2"/>'
                '<triangle v1="1" v2="2" v3="3"/></triangles></mesh></object></resources>'
                '<build><item objectid="1"/></build></model>')
        self.raw = {"status": "dispatched", "action": "save_as", "functional_effect_verified": False,
            "action_details": {"artifact": {"path": str(self.artifact), "sha256": digest(self.artifact),
                "bytes": self.artifact.stat().st_size}}, "binding": {}, "limitations": ["original scope"]}
        self.fixture_bytes = self.artifact.read_bytes()

    def _write_instances(self, destination, count):
        # Vary only build references in the existing fixture: independent real
        # 3MF before/after states, with no production geometry writer involved.
        with zipfile.ZipFile(io.BytesIO(self.fixture_bytes)) as source, zipfile.ZipFile(destination, "w") as target:
            for entry in source.infolist():
                data = source.read(entry.filename)
                if entry.filename == "3D/3dmodel.model":
                    data = data.replace(b'<item objectid="1"/>', b'<item objectid="1"/>' * count)
                target.writestr(entry, data)
        return {"path": str(destination), "sha256": digest(destination), "bytes": destination.stat().st_size}

    def _composition(self, action, before, after, count=1):
        self.raw["action"] = action
        self.raw["action_details"].update(
            baseline_artifact=self._write_instances(self.root / "before-action.3mf", before),
            artifact=self._write_instances(self.artifact, after), clone_count=count)

    def test_saved_values_verified_without_rewriting_dispatch_evidence(self):
        before = copy.deepcopy(self.raw)
        result = verify_saved_action(self.raw, self.root, self.artifact,
            {"object_count": 1, "instance_count": 1, "dimensions_mm": [20, 30, 10]})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["functional_effect_verified"])
        self.assertEqual(self.raw, before)

    def test_ignored_clone_is_not_verified_by_unchanged_geometry(self):
        self.raw["action"] = "clone_all_save_copy"
        result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 2})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["functional_effect_verified"])
        self.assertFalse(result["saved_state_readback"]["checks"]["instance_count"])

    def test_changed_bytes_cannot_reuse_a_prior_successful_save(self):
        self.artifact.write_bytes(self.artifact.read_bytes() + b"changed")
        result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 1})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["saved_state_readback"]["checks"]["saved_bytes_unchanged"])

    def test_unsupplied_intent_and_failed_dispatch_do_not_become_success(self):
        self.assertEqual(verify_saved_action(self.raw, self.root, self.artifact, None)["status"], "dispatched")
        self.raw["status"] = "failed"
        self.assertEqual(verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 1})["status"], "failed")

    def test_invalid_postconditions_rejected_before_gui_dispatch(self):
        for action, value in [("plugins_dialog", {"object_count": 1}), ("save_as", {}),
                              ("save_as", {"instance_count": True}),
                              ("save_as", {"dimensions_mm": [1, float("nan"), 3]})]:
            with self.subTest(action=action, value=value), self.assertRaises(ValueError):
                validate_expected(action, value)

    def test_different_output_path_cannot_satisfy_requested_save(self):
        result = verify_saved_action(self.raw, self.root, self.root / "different.3mf", {"instance_count": 1})
        self.assertEqual(result["status"], "effect_unverified")

    def test_clone_requires_a_discriminating_count_intent_before_dispatch(self):
        for expected in ({"object_count": 1}, {"dimensions_mm": [20, 30, 10]}):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                validate_expected("clone_all_save_copy", expected)

    def test_unchanged_clone_cannot_pass_even_when_requested_count_matches(self):
        self._composition("clone_all_save_copy", before=1, after=1)
        result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 1})
        self.assertEqual(result["status"], "effect_unverified")
        checks = result["saved_state_readback"]["checks"]
        self.assertTrue(checks["instance_count"])
        self.assertFalse(checks["clone_instance_delta"])

    def test_clone_proves_requested_additional_copies_against_fresh_baseline(self):
        self._composition("clone_all_save_copy", before=2, after=6, count=2)
        result = verify_saved_action(self.raw, self.root, self.artifact, {"object_count": 1, "instance_count": 6})
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["functional_effect_verified"])
        self.assertEqual(result["saved_state_readback"]["before_geometry"]["instance_count"], 2)

    def test_clone_dialog_count_cannot_be_ignored_even_if_output_count_matches(self):
        self._composition("clone_all_save_copy", before=1, after=2, count=2)
        result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 2})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["saved_state_readback"]["checks"]["clone_instance_delta"])

    def test_undo_and_redo_require_change_in_an_explicit_postcondition(self):
        for action in ("undo_save_copy", "redo_save_copy"):
            with self.subTest(action=action):
                self._composition(action, before=1, after=2)
                unchanged = verify_saved_action(self.raw, self.root, self.artifact, {"object_count": 1})
                self.assertEqual(unchanged["status"], "effect_unverified")
                self.assertFalse(unchanged["saved_state_readback"]["checks"]["requested_state_changed"])
                changed = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 2})
                self.assertEqual(changed["status"], "verified")
                self.assertTrue(changed["saved_state_readback"]["checks"]["requested_state_changed"])

    def test_modified_native_baseline_invalidates_edit_proof(self):
        self._composition("clone_all_save_copy", before=1, after=2)
        baseline = self.root / "before-action.3mf"
        baseline.write_bytes(baseline.read_bytes() + b"changed after native save")
        result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 2})
        self.assertEqual(result["status"], "effect_unverified")
        self.assertFalse(result["saved_state_readback"]["checks"]["baseline_bytes_match_artifact"])

    def test_replacement_between_precheck_and_readback_cannot_reuse_save_hash(self):
        def replace_then_read(path):
            self._write_instances(path, 2)
            return inspect_3mf(path)
        with mock.patch("universal_slicer.gui_verify.inspect_3mf", side_effect=replace_then_read):
            result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 2})
        self.assertEqual(result["status"], "effect_unverified")
        checks = result["saved_state_readback"]["checks"]
        self.assertTrue(checks["saved_bytes_unchanged"])
        self.assertTrue(checks["instance_count"])
        self.assertFalse(checks["readback_bytes_match_artifact"])

    def test_replacement_after_readback_is_detected_by_final_digest(self):
        def read_then_replace(path):
            observed = inspect_3mf(path)
            self._write_instances(path, 2)
            return observed
        with mock.patch("universal_slicer.gui_verify.inspect_3mf", side_effect=read_then_replace):
            result = verify_saved_action(self.raw, self.root, self.artifact, {"instance_count": 1})
        self.assertEqual(result["status"], "effect_unverified")
        checks = result["saved_state_readback"]["checks"]
        self.assertTrue(checks["instance_count"])
        self.assertFalse(checks["readback_bytes_match_artifact"])


if __name__ == "__main__":
    unittest.main()
