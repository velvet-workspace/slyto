import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from universal_slicer.service import Service
from universal_slicer.facade import Facade
from universal_slicer.coverage import setting_evidence, runtime_setting_keys, component_rows, scoped_components

class CoverageTests(unittest.TestCase):
    def test_receipt_roots_and_relocated_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/"old"
            original = old/"nested"/"mcp-receipts"/"one.json"
            original.parent.mkdir(parents=True)
            index = old/"mcp-receipts"
            index.mkdir()
            row = {"schema":"velvetos.universal_slicer.receipt.v1","receipt_id":"one",
                   "evidence_path":str(original)}
            original.write_text(json.dumps(row))
            (index/"one.json").write_text(json.dumps(row))
            service=Service(root/"new",evidence_roots=[old])
            self.assertEqual(len(service.receipts),1)
            self.assertEqual(service.receipt_issues["invalid"],0)
            original.write_text("{}")
            service.refresh_receipts()
            self.assertEqual(len(service.receipts),0)
            self.assertEqual(service.receipt_issues["invalid"],1)

    def test_setting_proof_not_inferred_from_schema(self):
        rows=[{"tool":"profile_process_inspect","result":{"effective_values":{"a":1}}},
              {"tool":"project_configure_copy","result":{"requested_changes":{"b":2,"c":3},
                  "applied_settings":{"b":2},"requested_effects_verified":True}},
              {"tool":"project_configure_copy","result":{"requested_changes":{"c":3}}}]
        with patch("universal_slicer.coverage.assess",side_effect=[
                ({"operation_verified":True},None),({"operation_verified":True},None),
                ({"execution_attempted":True},None)]):
            self.assertEqual(setting_evidence(rows,{"a","b","c","d"},Path(".")),
                             ({"a"},{"b"},{"c"}))

    def test_coverage_discoverable_in_catalog(self):
        with tempfile.TemporaryDirectory() as tmp:
            facade=Facade(Service(tmp))
            result=facade.call("read",{"operation":"catalog","arguments":{"operation":"coverage"}})
            self.assertEqual(result["operations"][0]["operation"],"coverage")
            self.assertEqual(len(facade.tools()),4)

    def test_native_export_hash_controls_recovered_key_evidence(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"native.json"
            path.write_text('{"a":1}')
            row={"tool":"project_export_settings","result":{"status":"verified","input_unchanged":True,
                 "artifact":{"path":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}}}
            with patch("universal_slicer.coverage.assess",return_value=({"operation_verified":True},None)), \
                 patch("universal_slicer.coverage._safe_serialized_value",return_value=True):
                self.assertEqual(setting_evidence([row],{"a"},Path(tmp),{"a":[]})[0],{"a"})
                path.write_text('{"a":2}')
                self.assertEqual(setting_evidence([row],{"a"},Path(tmp),{"a":[]})[0],set())

    def test_runtime_keys_require_proof_and_exclude_sensitive_names(self):
        rows=[{"tool":"profile_process_inspect","result":{"effective_values":{"a":1,"api_key":"secret","bad key":1}}},
              {"tool":"profile_process_configure_copy","result":{"requested_changes":{"b":2,"c":3},
               "applied_settings":{"b":2},"requested_effects_verified":True}},
              {"tool":"profile_process_inspect","result":{"effective_values":{"d":1}}},
              {"tool":"get_config_values","result":{"values":{"source_only":1}}}]
        with patch("universal_slicer.coverage.assess",side_effect=[
                ({"operation_verified":True},None),({"operation_verified":True},None),
                ({"execution_attempted":True},None)]):
            self.assertEqual(runtime_setting_keys(rows,Path(".")),{"a","b"})

    def test_catalog_does_not_erase_runtime_proof_or_count_source_only(self):
        from universal_slicer.coverage import catalog_setting_evidence
        rows = [
            {"tool": "profile_process_inspect", "result": {"effective_values": {"declared": 1, "runtime_read": 2, "api_key": "secret"}}},
            {"tool": "profile_process_configure_copy", "result": {"requested_changes": {"runtime_write": 3}, "applied_settings": {"runtime_write": 3}, "requested_effects_verified": True}},
        ]
        with patch("universal_slicer.coverage.assess", return_value=({"operation_verified": True}, None)):
            source, runtime, read, write, failed = catalog_setting_evidence(
                rows, Path("."), {"declared": [{"type": "coInt"}], "source_only": [{"type": "coInt"}]})
            self.assertEqual(source, {"declared", "source_only"})
            self.assertEqual(runtime, {"declared", "runtime_read", "runtime_write"})
            self.assertEqual(read, {"declared", "runtime_read"})
            self.assertEqual(write, {"runtime_write"})
            self.assertEqual(failed, set())
            components = component_rows(read, write, [])
            self.assertEqual({c["key"] for c in components}, {"setting:declared", "setting:runtime_read", "setting:runtime_write"})
            self.assertNotIn("api_key", runtime)

    def test_catalog_preserves_failed_source_and_runtime_attempts(self):
        from universal_slicer.coverage import catalog_setting_evidence
        rows = [
            {"tool": "profile_process_inspect", "result": {"effective_values": {"runtime_read": 2}}},
            {"tool": "profile_process_configure_copy", "result": {"requested_changes": {"runtime_read": 3, "runtime_failed_only": 4, "declared": 5, "api_key": "x"}}},
        ]
        def proof(row, *args, **kwargs):
            return ({"operation_verified": True}, None) if row is rows[0] else ({"execution_attempted": True}, None)
        with patch("universal_slicer.coverage.assess", side_effect=proof):
            source, runtime, read, write, failed = catalog_setting_evidence(
                rows, Path("."), {"declared": [{"type": "coInt"}]})
            self.assertEqual(source, {"declared"})
            self.assertEqual(runtime, {"runtime_read"})
            self.assertEqual(read, {"runtime_read"})
            self.assertEqual(write, set())
            self.assertEqual(failed, {"runtime_read", "runtime_failed_only", "declared"})
            self.assertEqual({c["key"] for c in component_rows(read, write, [])}, {"setting:runtime_read"})

    def test_settings_page_separates_failed_only_attempts(self):
        from types import SimpleNamespace
        from universal_slicer.coverage import coverage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = root/"source-settings-catalog.json"
            catalog.write_text(json.dumps({"targets":{"fixture":{"name":"Fixture","version":"1.0","settings":{"declared":[],"source_only":[]},"excluded_key_count":0}}}))
            (root/"official-orca-command-map.json").write_text('{"commands":[]}')
            service = SimpleNamespace(workspace=root, evidence_roots=[], receipts=[], inventory={"installations":[{"id":"fixture","name":"Fixture","version":"1.0"}]}, refresh_receipts=lambda:None, catalog=lambda _:{"tools":[],"additional_capabilities":[]})
            proof = ({"declared","source_only"},{"runtime_read"},{"runtime_read"},set(),{"runtime_read","runtime_failed_only","declared"})
            with patch("universal_slicer.coverage.CATALOG_PATH",catalog), patch("universal_slicer.coverage.catalog_setting_evidence",return_value=proof):
                result=coverage(service,{},{"view":"settings","slicer_id":"fixture"})
            self.assertEqual(result["target"]["settings"]["runtime_only_verified"],1)
            self.assertEqual(result["target"]["settings"]["write_failed"],3)
            self.assertEqual(result["target"]["settings"]["write_unresolved"],3)
            self.assertEqual(result["target"]["settings"]["write_mixed"],0)
            mixed = (*proof[:3], {"runtime_read"}, proof[-1])
            with patch("universal_slicer.coverage.CATALOG_PATH",catalog), patch("universal_slicer.coverage.catalog_setting_evidence",return_value=mixed):
                updated=coverage(service,{},{"view":"settings","slicer_id":"fixture"})
            self.assertEqual(updated["target"]["settings"]["write_failed"],3)
            self.assertEqual(updated["target"]["settings"]["write_unresolved"],2)
            self.assertEqual(updated["target"]["settings"]["write_mixed"],1)
            self.assertEqual(next(x["write"] for x in updated["rows"] if x["key"]=="runtime_read"),"partial")
            self.assertEqual(result["target"]["components"],{"exposed":1,"read_verified":1,"control_verified":0})
            rows={row["key"]:row for row in result["rows"]}
            self.assertEqual(set(rows),{"declared","source_only","runtime_read"})
            self.assertEqual(rows["declared"]["write"],"failed")
            self.assertEqual(rows["runtime_read"]["mapping"],"runtime")
            self.assertEqual(result["failed_only"]["rows"],[{"key":"runtime_failed_only","mapping":"attempted","read":"unverified","write":"failed"}])

    def test_three_component_metrics_deduplicate_aliases_and_keys(self):
        rows=component_rows({"a","b"},{"b"},[
            {"name":"project_export_stl","status":"verified"},
            {"name":"export_stl","status":"partial"},
            {"name":"rotate_object","status":"failed"},
            {"name":"tool_registry","status":"verified"}],{"c"})
        self.assertEqual(len(rows),4)
        self.assertEqual(sum(x["read_verified"] for x in rows),2)
        self.assertEqual(sum(x["control_verified"] for x in rows),2)
        self.assertEqual(len({x["key"] for x in rows}),len(rows))

    def test_scoped_component_identity_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            import hashlib
            p=Path(tmp)/"p.3mf";p.write_bytes(b"fixture")
            row={"tool":"project_scoped_configure_copy","result":{"artifact":{"path":str(p),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()},
                 "requested_effects_verified":True,"source_unchanged":True,"native_reopen_verified":True,
                 "preserved_unmodified_height_ranges":True,"requested_objects":[{"changes":{"wall_loops":3,"api_key":"x"},"parts":[{"changes":{"wall_loops":2}}],"height_ranges":[{"settings":{"layer_height":0.2}}]}]}}
            with patch("universal_slicer.coverage.assess",return_value=({"operation_verified":True},None)):
                found=scoped_components([row,row],Path(tmp))
                self.assertEqual({x["key"] for x in found},{"setting:object.saved/wall_loops","setting:part.saved/wall_loops","setting:height_range.saved/layer_height"})
                self.assertTrue(all(x["control_verified"] and not x["read_verified"] for x in found))
                self.assertEqual(len(component_rows(set(),set(),[],scoped=found)),3)
                p.write_bytes(b"changed")
                self.assertEqual(scoped_components([row],Path(tmp)),[])

    def test_overlap_is_not_additive_and_scoped_alias_merges(self):
        rows=component_rows({"a"},{"a"},[],{"b"},[{"key":"setting:a","kind":"scoped_setting","read_verified":True,"control_verified":True}]*3)
        self.assertEqual(len(rows),2)
        self.assertEqual(sum(r["read_verified"] for r in rows),1)
        self.assertEqual(sum(r["control_verified"] for r in rows),1)
        self.assertEqual(len({r["key"] for r in rows}),2)

    def test_experimental_component_dedup_and_scope(self):
        from universal_slicer.coverage import experimental_component_inventory
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);q=root/"alpha-fixture";q.mkdir()
            state={"tool":"read","args":{"action":"app_state"},"result":{"status":"ok","native":{"ready":True,"version":"test"}}}
            get={"tool":"read","args":{"action":"settings_list","category":"process"},"result":{"status":"ok","native":{"items":[{"key":"wall_loops","value":"4"}]}}}
            write={"tool":"write","args":{"action":"settings_set","values":{"wall_loops":4}},"result":{"status":"verified","native":{"readback":{"items":[{"key":"wall_loops","value":"4"}]}}}}
            (q/"receipts.jsonl").write_text("\n".join(json.dumps(x) for x in [state,get,get,write]),encoding="utf-8")
            rows=experimental_component_inventory([root,root])["test"]
            self.assertEqual(len(rows),1)
            self.assertTrue(rows[0]["read_verified"] and rows[0]["control_verified"])
