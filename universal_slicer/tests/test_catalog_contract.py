"""Freeze the approved settings contract while deriving shared bounds from source facts."""
import hashlib
import json
import unittest
from unittest.mock import patch

from universal_slicer import native_configure as settings, source_settings as catalog


class CatalogContract(unittest.TestCase):
    def test_preserve_alpha60_contract(self):
        self.assertEqual(len(settings._SETTINGS), 176)
        payload = json.dumps([settings._SETTINGS, settings.CHANGE_PROPERTIES], sort_keys=True)
        self.assertEqual(hashlib.sha256(payload.encode()).hexdigest(),
                         "1ee224e99a7007b26642ceb542ceb41f676e8afa5f78befb5e3af0980c3fac86")

    def test_manual_override_and_shared_limit(self):
        self.assertEqual(catalog.shared_bound("line_width", "minimum"), 0)
        self.assertEqual(settings.CHANGE_PROPERTIES["line_width"]["maximum"], 10)

    def test_no_implicit_writes_or_uncertain_limits(self):
        first = {"only_in_source": [{"minimum": 0}]}
        self.assertNotIn("only_in_source", settings.CHANGE_PROPERTIES)
        for rows in ([], [{"minimum": 1}], [{"minimum": False}], [{}, {}], [{}]):
            with self.subTest(rows=rows), patch.object(catalog, "_shared_settings",
                    return_value=(first, {"only_in_source": rows})):
                with self.assertRaises(ValueError):
                    catalog.shared_bound("only_in_source", "minimum")
