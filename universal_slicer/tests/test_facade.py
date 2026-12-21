import tempfile
import unittest
from unittest.mock import Mock
from universal_slicer.facade import Facade
from universal_slicer.service import Service

class FacadeTests(unittest.TestCase):
    def test_four_tools_cover_every_operation(self):
        with tempfile.TemporaryDirectory() as root:
            service=Service(root)
            f=Facade(service)
            names={t["name"] for t in service.tools()}
            self.assertEqual({t["name"] for t in f.tools()},{"read","write","slice","print"})
            actual=[n for group in f.operations.values() for n in group]
            self.assertEqual(set(actual),names)
            self.assertEqual(len(actual),len(names))
            self.assertEqual(f.call("read",{"operation":"catalog"})["operation_count"],len(names))
            self.assertIn("inputSchema",f.call("read",{"operation":"catalog","arguments":{"operation":"project_configure_copy"}})["operations"][0])
            self.assertFalse(f.call("print",{"operation":"status"})["available"])
    def test_wrong_group_and_bad_schema_rejected_before_dispatch(self):
        service=Mock()
        service.tools.return_value=[{"name":"change","description":"edit","annotations":{"readOnlyHint":False},"inputSchema":{"type":"object","properties":{"x":{"type":"integer"}},"required":["x"],"additionalProperties":False}}]
        f=Facade(service)
        with self.assertRaises(ValueError):f.call("read",{"operation":"change","arguments":{"x":1}})
        with self.assertRaises(Exception):f.call("write",{"operation":"change","arguments":{"x":"wrong"}})
        service.call.assert_not_called()
        f.call("write",{"operation":"change","arguments":{"x":1}})
        service.call.assert_called_once_with("change",{"x":1})
