import unittest
from universal_slicer.coverage import partition_installations

class CurrentStableTests(unittest.TestCase):
    def test_numeric_versions_and_exact_legacy(self):
        rows=[{"id":"old","name":"OrcaSlicer","version":"2.4.2"},
              {"id":"new","name":"OrcaSlicer","version":"2.5.4","version_source":"windows_uninstall_registry"},
              {"id":"portable","name":"OrcaSlicer","version":"2.5.4"},
              {"id":"qold","name":"QIDI Studio","version":"02.07.01.57"},
              {"id":"qnew","name":"QIDI Studio","version":"02.07.02.73"},
              {"id":"unknown","name":"Other","version":None},
              {"id":"orca-unknown","name":"OrcaSlicer","version":"unknown"}]
        active,legacy=partition_installations(rows)
        self.assertEqual({x["id"] for x in active},{"new","qnew","unknown"})
        self.assertEqual({x["id"] for x in legacy},{"old","portable","qold","orca-unknown"})

    def test_new_prusa_runtime_proof(self):
        from pathlib import Path
        from unittest.mock import patch
        from universal_slicer.coverage import runtime_setting_keys
        receipts=[{"tool":"prusa_profile_configure_copy","result":{"effective_values":{"layer_height":"0.24"},"requested_changes":{"layer_height":0.24},"applied_settings":{"layer_height":"0.24"},"requested_effects_verified":True}}]
        with patch("universal_slicer.coverage.assess",return_value=({"operation_verified":True},None)):
            self.assertEqual(runtime_setting_keys(receipts,Path(".")),{"layer_height"})
