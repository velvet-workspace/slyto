"""Focused archive and saved-copy contracts; mocked native calls are not native proof."""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_scoped_configure as m
from universal_slicer.service import Service
from universal_slicer import native_paint as paint

class ScopedContracts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.3mf"
        self.destination = self.root / "out.3mf"
        self.exe = self.root / "test.exe"
        self.exe.write_bytes(b"test only")
        self.target = {"id": "test", "family": "orca", "path": str(self.exe)}
        model = '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" unit="millimeter"><resources><object id="2" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="10"/><vertex x="0" y="0" z="10"/></vertices><triangles><triangle v1="0" v2="1" v3="2" paint_color="4"/><triangle v1="0" v2="1" v3="3"/><triangle v1="0" v2="2" v3="3"/><triangle v1="1" v2="2" v3="3"/></triangles></mesh></object></resources><build><item objectid="2"/></build></model>'
        config = '<config><object id="2"><metadata key="name" value="fixture"/><metadata key="extruder" value="1"/><metadata key="wall_loops" value="3"/><metadata face_count="4"/><part id="2" subtype="normal_part"><metadata key="extruder" value="1"/><metadata face_count="4"/></part></object><plate><metadata key="plater_id" value="1"/><model_instance><metadata key="object_id" value="2"/><metadata key="instance_id" value="0"/></model_instance></plate></config>'
        with zipfile.ZipFile(self.source, "w") as z:
            z.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
            z.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" Target="/3D/3dmodel.model"/></Relationships>')
            z.writestr("3D/3dmodel.model", model)
            z.writestr(m.MODEL_SETTINGS, config)
            z.writestr(m.PROJECT_SETTINGS, json.dumps({"filament_colour":["#112233","#445566"],"filament_type":["PLA","PETG"],"filament_settings_id":["A","B"],"flush_volumes_matrix":["0","1","1","0"]}))
    def fake_native(self, target, source, output, operations, workspace, **kwargs):
        output.write_bytes(source.read_bytes())
        return {"status":"verified","artifact":{"path":str(output),"sha256":m.native._sha256(output)}}
    def edit(self, edits):
        with patch.object(m.native,"run_native",side_effect=self.fake_native):
            return m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,edits)
    def test_read_materials_and_raw_paint_count(self):
        result=m.inspect_materials(self.source)
        self.assertEqual(result["slots"][1]["colour"],"#445566")
        self.assertEqual(result["objects"][0]["parts"][0]["part_id"],"2")
        self.assertEqual(result["paint_resources"][0]["paint_attribute_faces"],{"paint_color":1})
        self.assertEqual(result["flush_matrix_entries"],4)
    def test_saved_material_vectors_keep_cardinality_and_absence(self):
        values=m._saved_material_values({"filament_map":[1], "nozzle_diameter":[None, "0.4"],
                                        "filament_flow_ratio":None})
        self.assertEqual(values["filament_map"]["stored_length"],1)
        self.assertEqual(values["filament_map"]["value"],[1])
        self.assertEqual(values["filament_map"]["provenance"],m.PROJECT_SETTINGS)
        self.assertEqual(values["nozzle_diameter"]["value"],[None,"0.4"])
        self.assertTrue(values["filament_flow_ratio"]["present"])
        self.assertFalse(values["filament_map_2"]["present"])
        self.assertEqual(values["filament_map_2"]["provenance"],"absent")
        self.assertTrue(all(v["effective_value_status"]=="not_resolved" for v in values.values()))
        result=m.inspect_materials(self.source)
        self.assertEqual(result["saved_material_values"]["filament_colour"]["stored_length"],2)
        self.assertIsNone(result["saved_filament_sequence"])

    def test_saved_variant_readback_opt_in(self):
        from universal_slicer.saved_variants import inspect_saved_variants
        settings = {"filament_extruder_variant": ["a", "b", "c", "a", "b", "c"],
                    "filament_self_index": ["1", "1", "1", "2", "2", "2"],
                    "printer_extruder_variant": ["a", "b", "a", "b"],
                    "filament_flow_ratio": ["0.98", None], "nozzle_diameter": [0.4, 0.4],
                    "machine_max_acceleration_x": [1]*8}
        result = inspect_saved_variants(settings)
        self.assertEqual(len(result["settings"]), 132)
        self.assertEqual(result["archive_version_match"], "not_established")
        row = result["settings"]["filament_flow_ratio"]
        self.assertEqual(row["value"], ["0.98", None])
        self.assertEqual(row["stored_length"], 2)
        self.assertEqual(row["reference_axis_length_candidate"], 6)
        self.assertFalse(row["stored_length_matches_reference_candidate"])
        self.assertTrue(result["settings"]["machine_max_acceleration_x"]["stored_length_matches_reference_candidate"])
        self.assertFalse(result["settings"]["outer_wall_speed"]["present"])
        self.assertIsNone(result["settings"]["outer_wall_speed"]["reference_axis_length_candidate"])
        self.assertEqual(row["effective_value_status"], "not_resolved")
        h = m.native._sha256(self.source)
        self.assertNotIn("saved_variant_settings", m.inspect_materials(self.source))
        self.assertEqual(len(m.inspect_materials(self.source, True)["saved_variant_settings"]["settings"]), 132)
        self.assertEqual(m.native._sha256(self.source), h)

    def test_bambu_exact_version_single_volume_assignment_preflight(self):
        self.target.update(name="Bambu Studio",version="02.09.02.65")
        h=m.native._sha256(self.source)
        with patch.object(m.native,"run_native") as run:
            r=m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,
                [{"object_id":"2","parts":[{"part_id":"2","filament_id":2}]}])
            run.assert_not_called()
        self.assertEqual(r["status"],"failed")
        self.assertIn("object-level filament_id",r["error"])
        self.assertFalse(self.destination.exists())
        self.assertEqual(m.native._sha256(self.source),h)
        r=self.edit([{"object_id":"2","filament_id":2}])
        self.assertEqual(r["status"],"verified",r.get("error"))

    def test_scoped_override_and_assignments(self):
        h=m.native._sha256(self.source)
        result=self.edit([{"object_id":"2","changes":{"wall_loops":5},"filament_id":2,"parts":[{"part_id":"2","filament_id":2}],"height_ranges":[{"min_z":0,"max_z":4,"settings":{"layer_height":0.16}}]}])
        self.assertEqual(result["status"],"verified",result.get("error"))
        self.assertEqual(m.native._sha256(self.source),h)
        self.assertTrue(result["preserved_plate_layout"])
        after=m.inspect_materials(self.destination)
        self.assertEqual(after["objects"][0]["extruder"],"2")
        self.assertEqual(after["objects"][0]["parts"][0]["extruder"],"2")
        self.assertEqual(after["paint_resources"][0]["paint_attribute_faces"],{"paint_color":1})
        self.assertEqual(result["project_metadata_diff"]["status"],"preserved")
    def test_volume_overrides_and_clear_are_part_local(self):
        r=self.edit([{"object_id":"2","parts":[{"part_id":"2",
            "changes":{"perimeters":5,"sparse_infill_density":27},"clear_settings":["top_shell_layers"]}]}])
        self.assertEqual(r["status"],"verified",r.get("error"))
        with zipfile.ZipFile(self.destination) as z:
            node=ET.fromstring(z.read(m.MODEL_SETTINGS)).find("object")
            self.assertEqual(m._metadata(node)["wall_loops"],"3")
            self.assertEqual(m._metadata(node.find("part"))["wall_loops"],"5")
            self.assertEqual(m._metadata(node.find("part"))["sparse_infill_density"],"27%")
            self.assertNotIn("top_shell_layers",m._metadata(node.find("part")))

    def test_volume_rejects_invalid_scope_aliases_and_empty_edit(self):
        for part in ({"part_id":"2"},{"part_id":"2","changes":{}},
                     {"part_id":"2","changes":{"enable_support":True}},
                     {"part_id":"2","changes":{"wall_loops":5},"clear_settings":["perimeters"]},
                     {"part_id":"2","clear_settings":["wall_loops","perimeters"]},
                     {"part_id":"2","clear_settings":[]},{"part_id":[],"changes":{"wall_loops":5}}):
            with self.subTest(part=part), patch.object(m.native,"run_native") as run:
                r=m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,
                    [{"object_id":"2","parts":[part]}])
                self.assertEqual(r["status"],"failed")
                self.assertFalse(self.destination.exists())
                run.assert_not_called()

    def test_volume_rejects_modifier_without_native_execution(self):
        with zipfile.ZipFile(self.source) as archive:
            members=[(info,archive.read(info)) for info in archive.infolist()]
        with zipfile.ZipFile(self.source,"w") as archive:
            for info,data in members:
                if info.filename==m.MODEL_SETTINGS:
                    data=data.replace(b'subtype="normal_part"',b'subtype="modifier_part"')
                archive.writestr(info,data)
        with patch.object(m.native,"run_native") as run:
            r=m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,
                [{"object_id":"2","parts":[{"part_id":"2","changes":{"wall_loops":5}}]}])
            run.assert_not_called()
        self.assertEqual(r["status"],"failed")
        self.assertIn("modifier reopen preservation",r["error"])
        self.assertFalse(self.destination.exists())

    def _modifier_fixture(self):
        self.target.update(name="Bambu Studio", version="02.09.02.65")
        self._rewrite_fixture(self.source, lambda data: data.replace(
            b'subtype="normal_part"', b'subtype="modifier_part"').replace(
            b'<metadata face_count="4"/></part>',
            b'<metadata key="matrix" value="1 0 0 2 0 1 0 3 0 0 1 0 0 0 0 1"/><metadata face_count="4"/></part>'))

    def _rewrite_fixture(self, path, change, *, member=m.MODEL_SETTINGS):
        with zipfile.ZipFile(path) as z:
            members = [(info, z.read(info)) for info in z.infolist()]
        with zipfile.ZipFile(path, "w") as z:
            for info, data in members:
                z.writestr(info, change(data) if info.filename == member else data)

    def _native_unchanged_matrix(self, target, source, output, operations, workspace, **kwargs):
        result = self.fake_native(target, source, output, operations, workspace, **kwargs)
        result["readback"] = {"artifact": {"path": str(output)}}
        return result

    def test_modifier_rejects_unexplained_common_matrix_drift(self):
        self._modifier_fixture()
        with patch.object(m.native, "run_native", side_effect=self._native_normalizes_matrix):
            r = m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,
                [{"object_id":"2","parts":[{"part_id":"2","changes":{"wall_loops":5}}]}])
        self.assertEqual(r["status"],"failed")
        self.assertIn("Unrelated native normalization: matrix",r["error"])
        self.assertFalse(self.destination.exists())

    def test_recorded_native_matrix_exports(self):
        # Matrix/component excerpts from actual synthetic fixture native exports
        # (source, first control and second reopen), not mocked native output.
        capture = json.loads((Path(__file__).parent / "fixtures/modifier_native_matrix_capture.json").read_text(encoding="utf8"))
        for target, row in capture.items():
            for key, val in row["source"]["matrices"].items():
                delta = list(map(float, row["source"]["components"][key].split()))[9:]
                for stage, passes in (("control",1),("reopened",2)):
                    actual = row[stage]["matrices"][key]
                    with self.subTest(target=target,key=key,stage=stage):
                        self.assertEqual(row[stage]["components"],row["source"]["components"])
                        self.assertTrue(val == actual or m._known_matrix_normalization(val,actual,delta,passes))

    def test_modifier_component_key_join_and_two_reopens(self):
        self._modifier_fixture()
        # Existing tetra mesh becomes child resource id=1; direct parent id=2
        # and saved part id=1 correspond exactly to actual native XML layout.
        self._rewrite_fixture(self.source, lambda data: data.replace(
            b'<object id="2" type="model">',b'<object id="1" type="model">').replace(
            b'</resources>',b'<object id="2" type="model"><components><component objectid="1" transform="1 0 0 0 1 0 0 0 1 2 3 0"/></components></object></resources>'),
            member="3D/3dmodel.model")
        self._rewrite_fixture(self.source, lambda data: data.replace(b'<part id="2"',b'<part id="1"'))
        expected = "1 0 0 2 0 1 0 3 0 0 1 0 0 0 0 1"
        def normalized(target, source, output, operations, workspace, **kwargs):
            result = self.fake_native(target,source,output,operations,workspace,**kwargs)
            reopened = output.with_name(output.stem+"-reopened.3mf")
            reopened.write_bytes(output.read_bytes())
            for path, factor in ((output,2),(reopened,3)):
                matrix = f"1 0 0 {2*factor} 0 1 0 {3*factor} 0 0 1 0 0 0 0 1"
                self._rewrite_fixture(path,lambda data:data.replace(expected.encode(),matrix.encode()))
            result["readback"] = {"artifact":{"path":str(reopened)}}
            return result
        edits = [{"object_id":"2","parts":[{"part_id":"1","changes":{"wall_loops":5}}]}]
        with patch.object(m.native,"run_native",side_effect=normalized):
            r=m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,edits)
            self.assertEqual(r["status"],"verified",r.get("error"))
            self.assertEqual(r["delivery_checks_scope"],"source_and_staged_archive_identity_not_native_export")
            self.assertEqual(m._component_translations(self.source),{("2","1"):[2.,3.,0.]})
            # Misaligned metadata part ID must not authorize a matrix waiver.
            self._rewrite_fixture(self.source,lambda data:data.replace(b'<part id="1"',b'<part id="9"'))
            edits[0]["parts"][0]["part_id"]="9"
            other=self.root/"reject.3mf"
            r=m.configure_scoped_project_copy(self.target,self.source,other,self.root,edits)
            self.assertEqual(r["status"],"failed")
            self.assertIn("Unrelated native normalization: matrix",r["error"])
            self.assertFalse(other.exists())

    def test_modifier_translation_rule(self):
        a = "1 0 0 42 0 1 0 56 0 0 1 5 0 0 0 1"
        b = "1 0 0 84 0 1 0 112 0 0 1 10 0 0 0 1"
        c = "1 0 0 126 0 1 0 168 0 0 1 15 0 0 0 1"
        self.assertTrue(m._known_matrix_normalization(a,b,[42,56,5],1))
        self.assertTrue(m._known_matrix_normalization(a,c,[42,56,5],2))
        self.assertFalse(m._known_matrix_normalization(a,c,[42,56,5],1))
        self.assertFalse(m._known_matrix_normalization(a,b.replace("84","85"),[42,56,5],1))
        self.assertFalse(m._known_matrix_normalization(a,b.replace("1 0 0 84","2 0 0 84"),[42,56,5],1))

    def _native_normalizes_matrix(self, target, source, output, operations, workspace, **kwargs):
        result = self.fake_native(target, source, output, operations, workspace, **kwargs)
        self._rewrite_fixture(output, lambda data: data.replace(
            b'1 0 0 2 0 1 0 3 0 0 1 0 0 0 0 1',
            b'1 0 0 4 0 1 0 6 0 0 1 0 0 0 0 1'))
        result["readback"] = {"artifact": {"path": str(output)}}
        return result

    def test_modifier_set_clear_preserves_source_archive(self):
        self._modifier_fixture()
        # Even a harmless XML reserialization of unrelated layer data is forbidden.
        with zipfile.ZipFile(self.source, "a") as z:
            z.writestr(m.LAYER_RANGES, b'<objects>  </objects>\n')
        original_hash = m.native._sha256(self.source)
        edits = [{"object_id":"2","parts":[{"part_id":"2","changes":{"wall_loops":5}}]}]
        with patch.object(m.native, "run_native", side_effect=self._native_unchanged_matrix):
            result = m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,edits)
            self.assertEqual(result["status"],"verified",result.get("error"))
            self.assertTrue(result["modifier_native_control_verified"])
            self.assertEqual(result["artifact"]["sha256"], m.native._sha256(self.destination))
            clear = self.root / "clear.3mf"
            result = m.configure_scoped_project_copy(self.target,self.destination,clear,self.root,
                [{"object_id":"2","parts":[{"part_id":"2","clear_settings":["wall_loops"]}]}])
            self.assertEqual(result["status"],"verified",result.get("error"))
        with zipfile.ZipFile(self.destination) as z:
            self.assertIn(b'1 0 0 2 0 1 0 3 0 0 1 0 0 0 0 1', z.read(m.MODEL_SETTINGS))
        with zipfile.ZipFile(self.source) as a, zipfile.ZipFile(clear) as b:
            for name in a.namelist():
                if name != m.MODEL_SETTINGS:
                    self.assertEqual(a.read(name), b.read(name))
        self.assertEqual(original_hash, m.native._sha256(self.source))

    def test_modifier_rejects_native_requested_value_or_geometry_drift(self):
        self._modifier_fixture()
        edits = [{"object_id":"2","parts":[{"part_id":"2","changes":{"wall_loops":5}}]}]
        for member, before, after in (
            (m.MODEL_SETTINGS, b'key="wall_loops" value="5"', b'key="wall_loops" value="9"'),
            (m.MODEL_SETTINGS, b'key="extruder" value="1"', b'key="extruder" value="2"'),
            (m.MODEL_SETTINGS, b'1 0 0 2 0 1 0 3 0 0 1 0 0 0 0 1', b'1 0 0 8 0 1 0 6 0 0 1 0 0 0 0 1'),
            ("3D/3dmodel.model", b'x="10"', b'x="11"'),
        ):
            with self.subTest(member=member, before=before):
                def bad(target, source, output, operations, workspace, **kwargs):
                    result = self._native_unchanged_matrix(target,source,output,operations,workspace,**kwargs)
                    if output.name == "native-edited.3mf":
                        self._rewrite_fixture(output,lambda data: data.replace(before,after),member=member)
                    return result
                with patch.object(m.native,"run_native",side_effect=bad):
                    result = m.configure_scoped_project_copy(self.target,self.source,self.destination,self.root,edits)
                self.assertEqual(result["status"],"failed")
                self.assertFalse(self.destination.exists())

    def test_volume_schema_matches_only_registered_volume_keys(self):
        from universal_slicer.service import SCOPED_PART_EDIT, VOLUME_CHANGES, CHANGE_PROPERTIES
        self.assertEqual(set(VOLUME_CHANGES["properties"]),{
            k for k,v in CHANGE_PROPERTIES.items() if "volume" in v["x-native-scopes"]})
        self.assertEqual(SCOPED_PART_EDIT["required"],["part_id"])
        self.assertEqual(SCOPED_PART_EDIT["minProperties"],2)

    def test_clear_override(self):
        r=self.edit([{"object_id":"2","clear_settings":["wall_loops"],"height_ranges":[]}])
        self.assertEqual(r["status"],"verified",r.get("error"))
        with zipfile.ZipFile(self.destination) as z:
            root=ET.fromstring(z.read(m.MODEL_SETTINGS))
            self.assertNotIn("wall_loops",m._metadata(root.find("object")))
    def test_nonexistent_slot_fails(self):
        r=self.edit([{"object_id":"2","filament_id":3}])
        self.assertEqual(r["status"],"failed")
        self.assertFalse(self.destination.exists())
    def test_overlapping_ranges_fail(self):
        r=self.edit([{"object_id":"2","height_ranges":[{"min_z":0,"max_z":5,"settings":{"layer_height":.2}},{"min_z":4,"max_z":6,"settings":{"layer_height":.16}}]}])
        self.assertEqual(r["status"],"failed")
        self.assertFalse(self.destination.exists())
    def test_unknown_part_fails(self):
        r=self.edit([{"object_id":"2","parts":[{"part_id":"99","filament_id":2}]}])
        self.assertEqual(r["status"],"failed")
    def test_official_catalog_source_only_and_filter(self):
        service=Service(str(self.root),None,[])
        summary=service.call("tool_registry",{})["official_orca_source_review"]
        self.assertEqual(summary["summary"]["count"],227)
        self.assertNotIn("commands",summary)
        full=service.call("tool_registry",{"include_official_commands":True})["official_orca_source_review"]
        self.assertEqual(len({row["name"] for row in full["commands"]}),227)
        self.assertTrue(all(row["status"]=="source_review_only_not_native_verified" for row in full["commands"]))
        group=summary["groups"][0]
        filtered=service.call("tool_registry",{"official_group":group})["official_orca_source_review"]
        self.assertTrue(filtered["commands"])
        self.assertTrue(all(row["group"]==group for row in filtered["commands"]))

    def test_flush_layout_does_not_assume_physical_nozzle_mapping(self):
        slots=[{},{}]
        layout=m._flush_layout({"flush_volumes_matrix":["0","10","20","0","0","30","40","0"],
                                "nozzle_diameter":["0.4","0.4","0.4","0.4"]},slots)
        self.assertEqual(layout["status"],"ok")
        self.assertEqual(layout["blocks"][1]["rows_mm3"],[[0,30],[40,0]])
        self.assertEqual(m._flush_layout({"flush_volumes_matrix":[0,1,2]},slots)["status"],"invalid")
        self.assertEqual(m._flush_layout({"flush_volumes_matrix":[0,1,float("nan"),0]},slots)["status"],"invalid")

    def test_flush_layout_rejects_ambiguous_slot_partition(self):
        values = [0 if i % 5 == 0 else 280 for i in range(16)]
        layout = m._flush_layout({"flush_volumes_matrix": values,
                                  "nozzle_diameter": ["0.4", "0.4"]}, [{}])
        self.assertEqual(layout["status"], "ambiguous")
        self.assertEqual(layout["blocks"], [])
        self.assertEqual(layout["candidate_block_count"], 16)
        self.assertEqual(len(layout["nonzero_diagonal_blocks"]), 12)
        self.assertEqual(m._flush_layout({"flush_volumes_matrix": [0]}, [{}])["status"], "ok")

    def test_ambiguous_flush_address_refused_before_native(self):
        with zipfile.ZipFile(self.source) as archive:
            members = [(info, archive.read(info)) for info in archive.infolist()]
        with zipfile.ZipFile(self.source, "w") as archive:
            for info, data in members:
                if info.filename == m.PROJECT_SETTINGS:
                    settings = json.loads(data)
                    settings["flush_volumes_matrix"] = [0, 5, 6, 7]
                    data = json.dumps(settings).encode()
                archive.writestr(info, data)
        h = m.native._sha256(self.source)
        observed = m.inspect_materials(self.source)
        self.assertEqual(observed["flushing"]["status"], "ambiguous")
        self.assertEqual(observed["saved_material_values"]["flush_volumes_matrix"]["value"], [0, 5, 6, 7])
        with patch.object(m.native, "run_native") as run:
            r = m.configure_filament_project_copy(self.target, self.source, self.destination, self.root,
                flush_edits=[{"matrix_index": 1, "from_slot": 1, "to_slot": 2, "volume_mm3": 9}])
            run.assert_not_called()
        self.assertEqual(r["status"], "failed")
        self.assertFalse(self.destination.exists())
        self.assertEqual(m.native._sha256(self.source), h)

    def test_native_palette_and_flush_saved_copy(self):
        before=m.native._sha256(self.source)
        with patch.object(m.native,"run_native",side_effect=self.fake_native):
            result=m.configure_filament_project_copy(self.target,self.source,self.destination,self.root,
                [{"filament_id":1,"colour":"#aabbcc"}],
                [{"matrix_index":1,"from_slot":1,"to_slot":2,"volume_mm3":25.5}])
        self.assertEqual(result["status"],"verified",result.get("error"))
        self.assertEqual(result["verified_fields"]["filament_colour"],["#AABBCC","#445566"])
        self.assertEqual(result["verified_fields"]["flush_volumes_matrix"],["0","25.5","1","0"])
        self.assertEqual(m.native._sha256(self.source),before)
        self.assertTrue(result["preserved_raw_paint_counts"])
        self.assertEqual(result["unexpected_material_changes"],[])

    def test_invalid_flush_block_and_diagonal_are_refused(self):
        with patch.object(m.native,"run_native") as run:
            for item in ({"matrix_index":2,"from_slot":1,"to_slot":2,"volume_mm3":5},
                         {"matrix_index":1,"from_slot":1,"to_slot":1,"volume_mm3":5}):
                r=m.configure_filament_project_copy(self.target,self.source,self.destination,self.root,flush_edits=[item])
                self.assertEqual(r["status"],"failed")
                self.assertFalse(self.destination.exists())
            run.assert_not_called()

    def test_whole_facet_wire_format_and_split_decoder(self):
        for state in range(33):
            self.assertEqual(paint.decode_leaf_states(paint.encode_whole_state(state)),{state:1})
        self.assertEqual(paint.decode_leaf_states("841"),{1:1,2:1})
        self.assertEqual(paint.decode_leaf_states("88443"),{1:2,2:2})
        for malformed in ("C","1","44","FC","F","ZZ"):
            with self.assertRaises(ValueError):
                paint.decode_leaf_states(malformed)

    def test_subfacet_remap_preserves_split_headers_and_order(self):
        self.assertEqual(paint.remap_leaf_states("841", {"1": 2, "2": 1}), "481")
        self.assertEqual(paint.remap_leaf_states("88443", {"1": 0}), "88003")
        self.assertEqual(paint.remap_leaf_states("841", {"1": 18}), "80FC1")
        self.assertEqual(paint.decode_leaf_states("80FC1"), {2: 1, 18: 1})
        self.assertEqual(paint.remap_leaf_states("4", {"1": 0}), "")
        self.assertEqual(paint.remap_leaf_states("", {"0": 1}), "4")
        for value in ("C", "1", "44", "ZZ"):
            with self.assertRaises(ValueError):
                paint.remap_leaf_states(value, {"1": 2})
        for mapping in ({}, {"1": True}, {"3": 1}, {"1": 3}, {"01": 1}):
            with self.assertRaises(ValueError):
                paint.remap_leaf_states("841", mapping, 2)

    def test_saved_paint_remap_uses_existing_copy_verifier(self):
        before = paint.inspect_paint(self.source)
        fields = {k:before["resources"][0][k] for k in ("model_part","mesh_object_id","mesh_sha256")}
        with patch.object(paint.native,"run_native",side_effect=self.fake_native):
            result = paint.paint_project_copy(self.target,self.source,self.destination,self.root,
                before["source_sha256"],[dict(fields,channel="color",face_indices=[0],remap_states={"1":2})])
        self.assertEqual(result["status"],"verified",result.get("error"))
        self.assertEqual(result["method"],"native_subfacet_state_remap_copy")
        self.assertTrue(result["source_unchanged"])
        after=paint.inspect_paint(self.destination,fields["model_part"],fields["mesh_object_id"],0,4)
        self.assertEqual(after["faces"][0]["paint"],{"paint_color":"8"})

    def test_nested_remap_preserves_nonselected_leaves(self):
        # Stream root split=1, child split=1, two leaves, final root leaf.
        self.assertEqual(paint.decode_leaf_states("48411"), {1: 2, 2: 1})
        self.assertEqual(paint.remap_leaf_states("48411", {"2": 0}), "40411")
        self.assertEqual(paint.decode_leaf_states("40411"), {0: 1, 1: 2})

    def test_saved_paint_copy_keeps_other_channels_and_geometry(self):
        before=paint.inspect_paint(self.source)
        resource=before["resources"][0]
        fields={k:resource[k] for k in ("model_part","mesh_object_id","mesh_sha256")}
        edits=[dict(fields,channel="color",face_indices=[1],state=2),
               dict(fields,channel="support",face_indices=[0,2],state=1),
               dict(fields,channel="seam",face_indices=[3],state=2)]
        with patch.object(paint.native,"run_native",side_effect=self.fake_native):
            result=paint.paint_project_copy(self.target,self.source,self.destination,self.root,before["source_sha256"],edits)
        self.assertEqual(result["status"],"verified",result.get("error"))
        self.assertEqual(result["edited_face_channel_count"],4)
        after=paint.inspect_paint(self.destination,fields["model_part"],fields["mesh_object_id"],0,4)
        self.assertEqual(after["resources"][0]["mesh_sha256"],resource["mesh_sha256"])
        self.assertEqual(after["faces"][0]["paint"],{"paint_color":"4","paint_supports":"4"})
        self.assertEqual(after["faces"][1]["paint"],{"paint_color":"8"})
        self.assertEqual(after["faces"][3]["paint"],{"paint_seam":"8"})
        self.assertTrue(result["source_unchanged"])
        self.assertTrue(result["preserved_other_paint"])

    def test_paint_rejects_stale_hash_invalid_indices_or_slot(self):
        before=paint.inspect_paint(self.source)
        fields={k:before["resources"][0][k] for k in ("model_part","mesh_object_id","mesh_sha256")}
        with patch.object(paint.native,"run_native") as run:
            with self.assertRaises(m.native.NativeCliError):
                paint.paint_project_copy(self.target,self.source,self.destination,self.root,"wrong",[])
            for edit in (dict(fields,channel="color",face_indices=[0],state=3),
                         dict(fields,channel="support",face_indices=[0,0],state=1),
                         dict(fields,channel="seam",face_indices=[99],state=1),
                         dict(fields,channel="color",face_indices=[0],state=1,mesh_sha256="wrong")):
                r=paint.paint_project_copy(self.target,self.source,self.destination,self.root,before["source_sha256"],[edit])
                self.assertEqual(r["status"],"failed")
            run.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_paint_patch_keeps_required_namespace_and_other_annotations(self):
        raw=('<model xmlns="'+paint.NS+'" xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p"><resources><object id="2"><mesh><triangles><triangle v1="0" v2="1" v3="2" paint_color="4" paint_seam="8"/></triangles></mesh></object></resources></model>').encode()
        after=paint._patch_member(raw,{"2":{(0,"paint_color"):"",(0,"paint_supports"):"4"}})
        self.assertIn(b'xmlns:p=',after)
        self.assertIn(b'requiredextensions="p"',after)
        self.assertNotIn(b'paint_color=',after)
        self.assertIn(b'paint_seam="8"',after)
        self.assertIn(b'paint_supports="4"',after)

    def test_callable_schemas(self):
        s=Service(str(self.root),None,[])
        names={t["name"]:t for t in s.tools()}
        self.assertTrue(names["project_materials_inspect"]["annotations"]["readOnlyHint"])
        obj=names["project_scoped_configure_copy"]["inputSchema"]["properties"]["objects"]["items"]["properties"]
        self.assertIn("filament_id",obj)
        self.assertIn("parts",obj)

if __name__ == "__main__":
    unittest.main()
