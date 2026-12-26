from universal_slicer import facade as module
import unittest
import jsonschema

CATALOG_SCHEMA = {
    "type": "object",
    "properties": {
        "group": {"enum": ["read", "write", "slice", "print"]},
        "operation": {"type": "string"},
        "include_schema": {"type": "boolean"},
    },
    "additionalProperties": False,
}


class FakeService:
    """One read operation; catalog must never reach the service."""

    def tools(self):
        return [{
            "name": "list_projects",
            "description": "List projects.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def call(self, operation, args):
        raise AssertionError("catalog must not reach the service")


class CatalogOperationTests(unittest.TestCase):
    def setUp(self):
        self.facade = module.Facade(FakeService())

    def test_catalog_operation_returns_exactly_one_catalog_row(self):
        result = self.facade.catalog({"group": "read", "operation": "catalog"})
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("error", result)
        self.assertEqual(result["operation_count"], 1)
        self.assertEqual(len(result["operations"]), 1)
        row = result["operations"][0]
        self.assertEqual(row["group"], "read")
        self.assertEqual(row["operation"], "catalog")
        self.assertIn("description", row)
        self.assertEqual(row["inputSchema"], CATALOG_SCHEMA)
        self.assertNotIn("outputSchema", row)

    def test_catalog_operation_without_group_defaults_to_read(self):
        result = self.facade.catalog({"operation": "catalog"})
        self.assertEqual(len(result["operations"]), 1)
        row = result["operations"][0]
        self.assertEqual(row["group"], "read")
        self.assertEqual(row["operation"], "catalog")
        self.assertEqual(row["inputSchema"], CATALOG_SCHEMA)

    def test_catalog_row_schema_is_not_shared_between_calls(self):
        first = self.facade.catalog({"group": "read", "operation": "catalog"})
        first["operations"][0]["inputSchema"]["properties"].clear()
        second = self.facade.catalog({"group": "read", "operation": "catalog"})
        self.assertEqual(second["operations"][0]["inputSchema"], CATALOG_SCHEMA)

    def test_catalog_operation_forbids_extra_properties(self):
        with self.assertRaises(jsonschema.ValidationError):
            self.facade.catalog({"group": "read", "operation": "catalog", "unexpected": True})

    def test_catalog_operation_outside_read_stays_unknown(self):
        with self.assertRaisesRegex(ValueError, "Unknown operation in catalog"):
            self.facade.catalog({"group": "write", "operation": "catalog"})

    def test_other_operation_row_is_unchanged(self):
        result = self.facade.catalog({"group": "read", "operation": "list_projects"})
        self.assertEqual(result["operation_count"], 1)
        self.assertEqual(len(result["operations"]), 1)
        row = result["operations"][0]
        self.assertEqual(row["group"], "read")
        self.assertEqual(row["operation"], "list_projects")
        self.assertEqual(row["description"], "List projects.")

    def test_full_catalog_has_no_catalog_row(self):
        result = self.facade.catalog({})
        names = [row["operation"] for row in result["operations"]]
        self.assertEqual(names, ["list_projects"])
        self.assertEqual(result["meta_operations"], ["catalog", "coverage", "status"])
