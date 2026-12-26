from universal_slicer import facade as module
import unittest
import jsonschema

PRINT_STATUS_ROW = {
    "group": "print",
    "operation": "status",
    "description": "Report actual printer-dispatch availability. No physical dispatch backend is verified in this release.",
    "inputSchema": {"type": "object", "additionalProperties": False},
}

PROJECT_LIST_ROW = {"group": "read", "operation": "project_list", "description": "List projects."}


class FakeService:
    """Service holding exactly one read operation; dispatch is never requested in these tests."""

    def tools(self):
        return [{
            "name": "project_list",
            "description": "List projects.",
            "inputSchema": {"type": "object", "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]


class CatalogPrintStatusTest(unittest.TestCase):
    def setUp(self):
        self.facade = module.Facade(FakeService())

    def test_operation_status_with_group_print_returns_one_print_row(self):
        result = self.facade.catalog({"operation": "status", "group": "print"})
        self.assertEqual(result["operations"], [PRINT_STATUS_ROW])
        self.assertEqual(result["meta_operations"], ["catalog", "coverage", "status"])

    def test_operation_status_alone_returns_one_print_row(self):
        result = self.facade.catalog({"operation": "status"})
        self.assertEqual(result["operations"], [PRINT_STATUS_ROW])

    def test_group_print_returns_status_row_only(self):
        result = self.facade.catalog({"group": "print"})
        self.assertEqual(result["operations"], [PRINT_STATUS_ROW])

    def test_status_row_schema_forbids_extra_properties(self):
        schema = PRINT_STATUS_ROW["inputSchema"]
        jsonschema.validate({}, schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({"unexpected": 1}, schema)

    def test_status_is_not_listed_outside_print_group(self):
        with self.assertRaises(ValueError):
            self.facade.catalog({"operation": "status", "group": "read"})
        with self.assertRaises(ValueError):
            self.facade.catalog({"operation": "status", "group": "write"})

    def test_unfiltered_catalog_keeps_rows_and_adds_only_meta_name(self):
        result = self.facade.catalog({})
        self.assertEqual(result["operations"], [{"group": "read", "operation": "project_list", "description": "List projects."}])
        self.assertEqual(result["meta_operations"], ["catalog", "coverage", "status"])

    def test_operation_count_and_flags_are_unchanged(self):
        result = self.facade.catalog({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["operation_count"], 1)
        self.assertEqual(result["public_tools"], ["read", "write", "slice", "print"])
        self.assertIs(result["physical_print_available"], False)

    def test_unknown_operation_still_raises(self):
        with self.assertRaises(ValueError):
            self.facade.catalog({"operation": "missing"})


if __name__ == "__main__":
    unittest.main()
