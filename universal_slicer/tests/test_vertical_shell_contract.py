"""Exact-target vertical shell setting contract; native persistence is tested separately."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_configure as module


class VerticalShellContract(unittest.TestCase):
    def test_exact_source_values_and_target_rejection(self):
        key = "ensure_vertical_shell_thickness"
        catalog = json.loads((Path(module.__file__).parent / "upstream/source-settings-catalog.json").read_text(encoding="utf-8"))["targets"]
        schema = module.CHANGE_PROPERTIES[key]
        all_values = set(schema["enum"])
        for name, version, source in (
            ("OrcaSlicer", "2.5.2", "orca"),
            ("Snapmaker Orca", "2.4.2", "snapmaker"),
            ("Bambu Studio", "02.09.02.65", "bambu"),
        ):
            target = {"name": name, "version": version}
            exact = catalog[source]["settings"][key]
            self.assertEqual(len(exact), 1)
            self.assertEqual(exact[0]["type"], "coEnum")
            valid = set(exact[0]["literal_enum_values"])
            self.assertTrue(valid <= all_values)
            metadata = [r for r in schema["x-native-targets"] if r["name"] == name and r["version"] == version]
            self.assertEqual(len(metadata), 1)
            self.assertEqual(set(metadata[0]["enum"]), valid)
            for value in valid:
                self.assertEqual(module.normalize_changes({key:value}, target=target)[key]["native_json_value"], value)
            for value in all_values - valid:
                with self.assertRaises(module.native.NativeCliError):
                    module.normalize_changes({key:value}, target=target)
        self.assertEqual(schema["x-native-scopes"], ["process"])
        for target in (None, {"name":"OrcaSlicer","version":"2.5.1"}, {"name":"QIDI Studio","version":"02.07.02.73"}):
            with self.assertRaises(module.native.NativeCliError):
                module.normalize_changes({key:"ensure_all"}, target=target)
        for scope in ("object","layer","volume"):
            with self.assertRaises(module.native.NativeCliError):
                module.normalize_changes({key:"ensure_all"}, scope=scope, target={"name":"OrcaSlicer","version":"2.5.2"})
        with self.assertRaises(module.native.NativeCliError):
            module.normalize_changes({key:"ensure_all"}, mode="prusa")
