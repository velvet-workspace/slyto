import importlib.util
import csv
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("generate_matrix", Path(__file__).resolve().parents[1] / "generate_matrix.py")
MATRIX = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MATRIX)
INVENTORY = MATRIX.read_json(Path(__file__).resolve().parents[1] / "upstream" / "orcamcp_tools.json")


class EvidenceMatrixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "readback.json").write_text('{"fixture_only": true, "translation_mm": [10, 0, 0]}')
        self.installations = [{"slicer_id": "test-installation", "version": "1.0"}]
        self.receipt = {"slicer_id": "test-installation", "version": "1.0", "tool": "move_object", "success": True,
                        "method": "test_fixture", "scope": "live_project", "evidence_path": "readback.json"}

    def tearDown(self):
        self.temp.cleanup()

    def matrix(self, receipts, **kwargs):
        return MATRIX.generate_matrix(INVENTORY, self.installations, receipts, evidence_root=self.root, **kwargs)

    def row(self, matrix, name="move_object"):
        return next(r for r in matrix["rows"] if r["tool"] == name)

    def failed_native(self, **changes):
        """Synthetic subprocess evidence for classification tests, never a real run."""
        return {**self.receipt, "success": False, "method": "native_cli_project_copy",
                "result": {"status": "failed", "error": "Native project export did not complete successfully",
                           "limitations": ["Synthetic native failure fixture"],
                           "execution": {"argv": ["fixture-original.exe", "--export-3mf", "fixture.3mf"],
                                         "status": "failed", "exit_code": 3221225477}}, **changes}

    def test_inventory_alone_never_proves_support(self):
        result = self.matrix([])
        self.assertEqual(len(result["rows"]), 117)
        self.assertEqual(result["aggregate"]["orcamcp"]["full_verified"], 0)
        self.assertEqual(self.row(result)["status"], "untested")

    def test_matching_success_needs_retained_evidence(self):
        result = self.matrix([self.receipt])
        self.assertEqual(self.row(result)["status"], "adapter")
        bad = {**self.receipt, "evidence_path": "missing.json"}
        self.assertEqual(self.row(self.matrix([bad]))["status"], "untested")

    def test_version_mismatch_cannot_inherit_support(self):
        result = self.matrix([{**self.receipt, "version": "2.0"}])
        self.assertEqual(self.row(result)["status"], "untested")
        self.assertEqual(len(result["rejected_receipts"]), 1)

    def test_failed_result_and_static_probe_do_not_count(self):
        for change in [{"success": False}, {"success": "true"}, {"scope": "cli_help"}, {"scope": "source_only"}, {"verified": False}]:
            with self.subTest(change=change):
                self.assertEqual(self.row(self.matrix([{**self.receipt, **change}]))["status"], "untested")

    def test_digest_mismatch_invalidates_evidence(self):
        result = self.matrix([{**self.receipt, "evidence_sha256": "0" * 64}])
        self.assertEqual(self.row(result)["status"], "untested")

    def test_copy_result_is_partial_for_live_orca_tool(self):
        result = self.matrix([{**self.receipt, "scope": "project_copy", "support_status": "native"}])
        self.assertEqual(self.row(result)["status"], "partial")
        self.assertEqual(result["aggregate"]["orcamcp"]["full_verified"], 0)
        self.assertEqual(result["aggregate"]["orcamcp"]["partial_verified"], 1)

    def test_additional_capabilities_have_separate_denominator(self):
        receipt = {**self.receipt, "tool": "discover_slicers", "scope": "host_inventory"}
        result = self.matrix([receipt], additional_tools=["discover_slicers", "compare_profiles"])
        self.assertEqual(len(result["rows"]), 119)
        self.assertEqual(result["aggregate"]["orcamcp"]["denominator"], 117)
        self.assertEqual(result["aggregate"]["additional"]["denominator"], 2)
        self.assertEqual(result["aggregate"]["additional"]["full_verified"], 1)

    def test_printer_effects_remain_authorization_exclusions(self):
        receipt = {**self.receipt, "tool": "send_to_printer"}
        row = self.row(self.matrix([receipt]), "send_to_printer")
        self.assertEqual(row["status"], "unsupported")
        self.assertEqual(row["reason"], "authorization_required")
        self.assertEqual(row["target_capability"], "not_assessed")
        self.assertFalse(row["operation_verified"])

    def test_full_evidence_not_upgraded_or_erased_by_later_copy(self):
        result = self.matrix([self.receipt, {**self.receipt, "scope": "project_copy"}])
        self.assertEqual(self.row(result)["status"], "adapter")

    def test_all_tools_cross_all_installations(self):
        self.installations.append({"slicer_id": "second-original", "version": "2.1"})
        result = self.matrix([self.receipt])
        self.assertEqual(len(result["rows"]), 234)
        self.assertEqual(result["coverage_by_installation"][1]["orcamcp"]["full_verified"], 0)

    def test_unknown_version_keeps_all_rows_without_claiming_support(self):
        self.installations[0]["version"] = None
        result = self.matrix([{**self.receipt, "version": "unknown"}])
        self.assertEqual(len(result["rows"]), 117)
        self.assertEqual(self.row(result)["version"], "unknown")
        self.assertEqual(self.row(result)["status"], "untested")

    def test_retained_native_failure_is_visible_without_positive_coverage(self):
        matrix = self.matrix([self.failed_native(tool="load_model", verified=False)])
        row = self.row(matrix, "load_model")
        self.assertEqual(row["status"], "untested")
        self.assertEqual(row["verification_state"], "executed_failed")
        self.assertFalse(row["operation_verified"])
        self.assertFalse(row["mixed_outcomes"])
        self.assertEqual(row["attempted_results"][0]["exit_code"], 3221225477)
        self.assertEqual(row["attempted_results"][0]["execution_status"], "failed")
        self.assertIn("Native project export", row["attempted_results"][0]["error"])
        self.assertIn("Synthetic native failure fixture", row["limitations"])
        self.assertEqual(len(row["evidence"]), 1)
        self.assertEqual(matrix["rejected_receipts"], [])
        self.assertEqual(matrix["aggregate"]["orcamcp"]["executed_verified_including_partial"], 0)

    def test_same_tool_success_and_timeout_retain_proof_but_downgrade_full_support(self):
        success = {**self.receipt, "tool": "project_export_settings", "support_status": "native", "scope": "project_file"}
        failure = self.failed_native(tool="project_export_settings", scope="project_file")
        failure["result"] = {"status": "failed", "error": "Native settings export failed", "limitations": ["60-second timeout"],
                             "execution": {"argv": ["fixture-original.exe", "--export-settings", "settings.json"],
                                           "status": "timed_out", "exit_code": None, "timeout_seconds": 60}}
        alias = {**success, "tool": "get_config_values"}
        matrix = self.matrix([success, failure, alias], additional_tools=["project_export_settings"])
        row = self.row(matrix, "project_export_settings")
        self.assertEqual(row["status"], "partial")
        self.assertTrue(row["operation_verified"])
        self.assertTrue(row["mixed_outcomes"])
        self.assertEqual(row["verification_state"], "verified_with_failures")
        self.assertEqual(len(row["evidence"]), 2)
        self.assertEqual(row["attempted_results"][0]["timeout_seconds"], 60)
        self.assertEqual(row["attempted_results"][0]["execution_status"], "timed_out")
        self.assertIn("60-second timeout", row["limitations"])
        self.assertEqual(matrix["aggregate"]["additional"]["full_verified"], 0)
        self.assertEqual(matrix["aggregate"]["additional"]["partial_verified"], 1)
        other = self.row(matrix, "get_config_values")
        self.assertTrue(other["operation_verified"])
        self.assertFalse(other["mixed_outcomes"])
        self.assertEqual(other["attempted_results"], [])

    def test_failure_before_success_is_also_mixed_without_erasing_success(self):
        row = self.row(self.matrix([self.failed_native(), self.receipt]))
        self.assertEqual(row["status"], "partial")
        self.assertTrue(row["operation_verified"])
        self.assertTrue(row["mixed_outcomes"])
        self.assertEqual(len(row["evidence"]), 2)

    def test_static_help_and_bad_hash_never_become_execution_attempts(self):
        native_help = self.failed_native()
        native_help["result"]["execution"]["argv"] = ["fixture-original.exe", "--help"]
        cases = [self.failed_native(scope="source_only"), self.failed_native(scope="cli_help"),
                 self.failed_native(method="cli_help"), self.failed_native(evidence_sha256="0" * 64), native_help]
        for receipt in cases:
            with self.subTest(receipt=receipt):
                matrix = self.matrix([receipt])
                row = self.row(matrix)
                self.assertEqual(row["status"], "untested")
                self.assertEqual(row["verification_state"], "not_executed")
                self.assertEqual(row["attempted_results"], [])
                self.assertEqual(row["evidence"], [])
                self.assertEqual(len(matrix["rejected_receipts"]), 1)

    def test_plan_and_missing_process_evidence_do_not_count_as_attempts(self):
        plan = self.failed_native()
        plan["result"]["plan_only"] = True
        for receipt in (plan, {**self.receipt, "success": False}):
            with self.subTest(receipt=receipt):
                row = self.row(self.matrix([receipt]))
                self.assertEqual(row["verification_state"], "not_executed")
                self.assertEqual(row["attempted_results"], [])

    def test_attempt_diagnostics_survive_csv_export(self):
        matrix = self.matrix([self.failed_native()])
        MATRIX.write_matrix(matrix, self.root / "matrix.json", self.root / "matrix.csv")
        with (self.root / "matrix.csv").open(encoding="utf-8", newline="") as stream:
            row = next(row for row in csv.DictReader(stream) if row["tool"] == "move_object")
        self.assertEqual(row["verification_state"], "executed_failed")
        self.assertEqual(json.loads(row["attempted_results"])[0]["exit_code"], 3221225477)

    def test_failed_reopen_takes_precedence_over_successful_export(self):
        for owner_path in (("readback",), ("native_copy", "readback")):
            receipt = self.failed_native()
            failed = {**receipt["result"]["execution"], "argv": ["fixture-original.exe", "--export-3mf", "reopened.3mf"],
                      "stderr_tail": "fixture reopen access violation"}
            receipt["result"]["execution"] = {"status": "completed", "exit_code": 0,
                                               "argv": ["fixture-original.exe", "--export-3mf", "exported.3mf"]}
            receipt["result"]["error"] = "Native reopen failed"
            owner = receipt["result"]
            for key in owner_path:
                owner = owner.setdefault(key, {})
            owner.update(status="failed", execution=failed)
            with self.subTest(owner_path=owner_path):
                row = self.row(self.matrix([receipt]))
                attempt = row["attempted_results"][0]
                self.assertEqual(attempt["phase_path"], "result." + ".".join(owner_path) + ".execution")
                self.assertEqual(attempt["execution_status"], "failed")
                self.assertEqual(attempt["exit_code"], 3221225477)
                self.assertEqual(attempt["execution"], failed)
                self.assertEqual(receipt["result"]["execution"]["exit_code"], 0)

    def test_native_inspection_failures_are_not_lost_in_nested_results(self):
        for phase in ("mesh", "paint"):
            receipt = self.failed_native(tool="project_inspect_native", method="stock_orca_native_json_inspection")
            execution = receipt["result"].pop("execution")
            execution["argv"] = ["fixture-original.exe", "--inspect-" + phase, "fixture.3mf"]
            receipt["result"][phase] = {"status": "failed", "execution": execution}
            with self.subTest(phase=phase):
                row = self.row(self.matrix([receipt], additional_tools=["project_inspect_native"]), "project_inspect_native")
                self.assertEqual(row["verification_state"], "executed_failed")
                self.assertEqual(row["attempted_results"][0]["phase_path"], "result." + phase + ".execution")
                self.assertFalse(row["operation_verified"])

    def test_final_settings_readback_timeout_is_the_reported_failure_phase(self):
        receipt = self.failed_native(tool="project_configure_copy", method="native_settings_project_copy")
        completed = {"status": "completed", "exit_code": 0, "argv": ["fixture-original.exe", "--export-3mf", "configured.3mf"]}
        timeout = {"status": "timed_out", "exit_code": None, "timeout_seconds": 60,
                   "argv": ["fixture-original.exe", "--export-settings", "after.json"],
                   "stderr_path": "retained-final-readback.stderr.txt"}
        receipt["result"].update(execution=completed, settings_before={"status": "verified", "execution": completed},
                                  native_copy={"status": "verified", "execution": completed},
                                  settings_after={"status": "failed", "execution": timeout})
        row = self.row(self.matrix([receipt], additional_tools=["project_configure_copy"]), "project_configure_copy")
        attempt = row["attempted_results"][0]
        self.assertEqual(attempt["phase_path"], "result.settings_after.execution")
        self.assertEqual(attempt["execution_status"], "timed_out")
        self.assertEqual(attempt["timeout_seconds"], 60)
        self.assertEqual(attempt["execution"], timeout)

    def test_arbitrary_logs_and_nested_source_or_plan_are_not_native_phases(self):
        for wrapper in ("logs", "source", "plan"):
            receipt = self.failed_native()
            execution = receipt["result"].pop("execution")
            if wrapper == "logs":
                receipt["result"]["logs"] = {"execution": execution}
            else:
                receipt["result"]["mesh"] = {"execution": execution,
                    **({"scope": "source_only"} if wrapper == "source" else {"plan_only": True})}
            with self.subTest(wrapper=wrapper):
                selected, error = MATRIX.negative_execution_attempt(receipt)
                self.assertIsNone(selected)
                self.assertTrue(error)
                row = self.row(self.matrix([receipt]))
                self.assertEqual(row["verification_state"], "not_executed")
                self.assertEqual(row["attempted_results"], [])


if __name__ == "__main__":
    unittest.main()
