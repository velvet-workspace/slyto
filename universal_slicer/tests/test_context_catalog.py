"""Context-size regressions; no native slicer or printer operations."""
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import service as module


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


class CatalogContextTests(unittest.TestCase):
    def test_discovery_views_preserve_identity_warnings_and_full_manifest_access(self):
        manifests = [{"path": f"/installed/vendor-{i}.json", "vendor": f"V{i % 4}",
                      "catalog_version": "1", "counts": {"machines": i}} for i in range(200)]
        row = {"id": "exact-a", "name": "A", "version": "1.2.3", "path": "/installed/A",
               "installation_root": "/installed", "profile_manifests": manifests,
               "execution_verified": False}
        other = {"id": "exact-b", "name": "B", "profile_manifests": []}
        inventory = {"installations": [row, other], "warnings": ["warning"],
                     "rejected_profile_manifests": [{"reason": "invalid"}],
                     "discovery_is_execution_proof": False}
        with tempfile.TemporaryDirectory() as folder:
            service = module.Service(folder)
            service.inventory = inventory
            with patch.object(service, "discover", return_value=inventory):
                full = service.call("slicers_discover", {})
                self.assertEqual(full, service.call("slicers_discover", {"detail": "full"}))
                compact = service.call("slicers_discover", {"detail": "summary"})
                self.assertEqual(compact["installation_count"], 2)
                self.assertEqual(compact["warnings"], inventory["warnings"])
                self.assertEqual(compact["rejected_profile_manifests"], inventory["rejected_profile_manifests"])
                self.assertEqual(compact["discovery_is_execution_proof"], False)
                self.assertEqual(compact["installations"][0]["profile_manifest_count"], 200)
                self.assertEqual(compact["installations"][0]["profile_manifest_vendors"], ["V0", "V1", "V2", "V3"])
                for key in row.keys() - {"profile_manifests"}:
                    self.assertEqual(compact["installations"][0][key], row[key])
                self.assertLess(size(compact), size(full) * 0.2)
                focused = service.call("slicers_discover", {"detail": "full", "slicer_id": "exact-a"})
                self.assertEqual(focused["installations"], [row])
                with self.assertRaises(ValueError):
                    service.call("slicers_discover", {"slicer_id": "unknown"})
                selected = service.call("slicer_select", {"slicer_id": "exact-a", "detail": "summary"})
                self.assertEqual(service.selected, "exact-a")
                self.assertEqual(selected["selected"], compact["installations"][0])
                self.assertEqual(service.target()["profile_manifests"], manifests)
                self.assertEqual(service.call("slicer_select", {"slicer_id": "exact-a"})["selected"], row)
                self.assertEqual(inventory["installations"][0]["profile_manifests"], manifests)

    def test_catalog_views(self):
        with tempfile.TemporaryDirectory() as folder:
            service = module.Service(folder)
            full = service.call("slicer_capabilities", {})
            self.assertEqual(full, service.call("slicer_capabilities", {"detail": "full"}))
            summary = service.call("slicer_capabilities", {"detail": "summary"})
            for full_key, group_key in (("tools", "upstream_groups"),
                                        ("additional_capabilities", "additional_groups")):
                rows = {row["name"]: row for row in full[full_key]}
                self.assertEqual(set(rows), {name for group in summary[group_key] for name in group["names"]})
                for group in summary[group_key]:
                    for name in group["names"]:
                        row = rows[name]
                        for key in row.keys() - {"name", "evidence", "failed_attempts", "inputSchema", "outputSchema"}:
                            self.assertEqual(row[key], group[key])
                        self.assertEqual(len(row.get("evidence", [])), group["evidence_count"])
                        if "failed_attempts" in row:
                            self.assertEqual(len(row["failed_attempts"]), group["failed_attempt_count"])
            self.assertLess(size(summary), size(full) * 0.30)
            selected = [full["tools"][0]["name"], full["additional_capabilities"][0]["name"]]
            focused = service.call("slicer_capabilities", {"tool_names": selected})
            self.assertEqual(focused["tools"], full["tools"][:1])
            self.assertEqual(focused["additional_capabilities"], full["additional_capabilities"][:1])
            self.assertEqual(focused["upstream_count"], full["upstream_count"])
            self.assertEqual(focused["selection"]["matched"], 2)
            with self.assertRaises(ValueError):
                service.call("slicer_capabilities", {"tool_names": ["not-a-real-capability"]})
            with self.assertRaises(ValueError):
                service.call("slicer_capabilities", {"detail": "summary", "include_schemas": True})
            schema_rows = service.call("slicer_capabilities", {"tool_names": selected, "include_schemas": True})
            self.assertTrue(all("inputSchema" in row for row in schema_rows["tools"] + schema_rows["additional_capabilities"]))
            registry = service.call("tool_registry", {})
            compact_registry = service.call("tool_registry", {"detail": "summary"})
            self.assertEqual(registry["official_orca_source_review"], compact_registry["official_orca_source_review"])
            self.assertNotIn("external_reference_crosswalk", compact_registry)
            self.assertIn("external reference crosswalk", compact_registry["omitted_details"])

    def test_failed_attempts_are_visible_and_retrievable(self):
        row = {"name": "fixture", "status": "partial", "callable": True, "mixed_outcomes": True,
               "verification_state": "verified_with_failures", "limitations": ["native failure"],
               "evidence": ["successful-receipt"], "failed_attempts": [{"error": "example failure"}]}
        full = {"status": "ok", "tools": [row], "additional_capabilities": [], "additional_tools": []}
        summary = module._catalog_view(full, "summary")
        group = summary["upstream_groups"][0]
        self.assertTrue(group["mixed_outcomes"])
        self.assertEqual(group["verification_state"], "verified_with_failures")
        self.assertEqual(group["limitations"], row["limitations"])
        self.assertEqual(group["evidence_count"], 1)
        self.assertEqual(group["failed_attempt_count"], 1)
        self.assertEqual(module._catalog_view(full, "full", ["fixture"])["tools"], [row])


if __name__ == "__main__":
    unittest.main()
