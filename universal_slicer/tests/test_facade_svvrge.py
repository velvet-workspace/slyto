from universal_slicer import facade as module
from types import SimpleNamespace
import unittest

FACADE = module.Facade
CATALOG = module.Facade.catalog

READ_TOOL = {"name":"project_info","description":"Read project metadata.","annotations":{"readOnlyHint":True},"inputSchema":{"type":"object","properties":{},"additionalProperties":False}}

def fake_tools():
    return [READ_TOOL]

def fake_call(operation, arguments):
    return {"status":"ok","operation":operation,"arguments":arguments}

FAKE_SERVICE = SimpleNamespace(tools=fake_tools, call=fake_call)

def pairs(result):
    return [(row["group"], row["operation"]) for row in result["operations"]]

class FacadeCatalogTests(unittest.TestCase):
    def test_unfiltered_catalog_lists_read_catalog_coverage_and_print_status(self):
        facade = FACADE(FAKE_SERVICE)
        result = CATALOG(facade, {})
        assert sorted(pairs(result)) == [("print","status"),("read","catalog"),("read","coverage"),("read","project_info")]
        assert result["operation_count"] == 1
        assert result["meta_operations"] == ["catalog","coverage","status"]
        assert result["status"] == "ok"
        rows = {row["operation"]: row for row in result["operations"]}
        assert rows["catalog"]["inputSchema"] == module.CATALOG_SCHEMA
        assert isinstance(rows["coverage"]["inputSchema"], dict)
        assert rows["status"]["inputSchema"] == {"type":"object","additionalProperties":False}
        assert rows["project_info"]["group"] == "read"

    def test_filtered_catalog_rows_unchanged(self):
        facade = FACADE(FAKE_SERVICE)
        by_group = CATALOG(facade, {"group":"read"})
        assert pairs(by_group) == [("read","project_info")]
        assert by_group["operation_count"] == 1
        assert pairs(CATALOG(facade, {"group":"print"})) == [("print","status")]
        assert pairs(CATALOG(facade, {"operation":"catalog"})) == [("read","catalog")]
        assert pairs(CATALOG(facade, {"operation":"status"})) == [("print","status")]
        by_operation = CATALOG(facade, {"operation":"project_info"})
        assert pairs(by_operation) == [("read","project_info")]
        assert "inputSchema" in by_operation["operations"][0]

    def test_unknown_catalog_operation_still_rejected(self):
        facade = FACADE(FAKE_SERVICE)
        raised = False
        try:
            CATALOG(facade, {"operation":"missing"})
        except ValueError:
            raised = True
        assert raised
