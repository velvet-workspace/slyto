"""Source-only catalog contracts; never equate lexical metadata with native access."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import source_settings as catalog


class SourceSettingsTests(unittest.TestCase):
    def test_literal_metadata_and_provenance(self):
        text = r'''
// add("commented", coFloat)
const char* sample = "add(\"not_real\", coFloat)";
const char* raw = R"foo(add("raw_string", coBool))foo";
def = this->add("layer_height", coFloat);
def->sidetext = L("mm");
def->min = 0;
def->max = 2.0;
def->set_default_value(new ConfigOptionFloat(0.2));
def->tooltip = L("text; // not a comment");
def = this->add("seam_position", coEnum);
def->enum_values.push_back("back");
def->enum_values.push_back("rear");
def = this->add("conflict", coFloat);
def->min = 0;
def->min = 1;
def = this->add("secret_token", coString);
def->set_default_value(new ConfigOptionString("do not emit this"));
def = this->add("gcode_resolution", coFloat);
def->set_default_value(new ConfigOptionFloat(0.1));
def = this->add("query-printer-models", coBool);
def = this->add("conditional", coInt);
if (some_condition) { def->min = 5; }
def = this->add("next", coInt);
def->min = 2;
'''
        result = catalog.extract(text)
        rows = result["settings"]
        self.assertEqual(result["registered_key_count"], 8)
        self.assertEqual(result["excluded_key_count"], 1)
        self.assertEqual(rows["layer_height"][0]["literal_default"], 0.2)
        self.assertEqual(rows["layer_height"][0]["unit"], "mm")
        self.assertEqual(rows["layer_height"][0]["minimum"], 0)
        self.assertEqual(rows["layer_height"][0]["maximum"], 2)
        self.assertEqual(rows["seam_position"][0]["literal_enum_values"], ["back", "rear"])
        self.assertEqual(rows["conflict"][0]["ambiguous_fields"], ["minimum"])
        self.assertNotIn("minimum", rows["conflict"][0])
        self.assertNotIn("minimum", rows["conditional"][0])
        self.assertEqual(rows["next"][0]["minimum"], 2)
        self.assertEqual(rows["query-printer-models"][0]["registration_kind"], "hyphenated_cli_candidate")
        self.assertIn("gcode_resolution", rows)
        self.assertNotIn("do not emit this", json.dumps(result))
        self.assertNotIn("secret_token", rows)

    def test_enum_emplace_back_is_literal_and_mixed_append_is_conservative(self):
        text = '''
def = this->add("mixed", coEnum);
def->enum_values.push_back("none");
def->enum_values.emplace_back("partiallybridge");
def = this->add("dynamic", coEnum);
def->enum_values.emplace_back("first");
def->enum_values.emplace_back(dynamic_key);
def = this->add("duplicate", coEnum);
def->enum_values.emplace_back("first");
def->enum_values.push_back("first");
'''
        rows = catalog.extract(text)["settings"]
        self.assertEqual(rows["mixed"][0]["literal_enum_values"], ["none", "partiallybridge"])
        self.assertNotIn("literal_enum_values", rows["dynamic"][0])
        self.assertNotIn("literal_enum_values", rows["duplicate"][0])
        self.assertTrue(catalog._safe_serialized_value("partiallybridge", rows["mixed"]))
        self.assertFalse(catalog._safe_serialized_value("unlisted", rows["mixed"]))
        data = json.loads(catalog.CATALOG_PATH.read_text(encoding="utf8"))
        for slug in ("orca254", "bambu", "snapmaker243"):
            values = data["targets"][slug]["settings"]["counterbore_hole_bridging"][0]
            self.assertEqual(values["literal_enum_values"], ["none", "partiallybridge", "sacrificiallayer"])

    def test_enum_reassignment_does_not_clear_ambiguity(self):
        rows = catalog.extract('''
def = this->add("reassigned", coEnum);
def->enum_values.emplace_back("first");
def->enum_values = {"new"};
def = this->add("dynamic_then_assign", coEnum);
def->enum_values.emplace_back(dynamic_key);
def->enum_values = {"new"};
def = this->add("initial_then_append", coEnum);
def->enum_values = {"first"};
def->enum_values.emplace_back("second");
''')["settings"]
        for key in ("reassigned", "dynamic_then_assign"):
            self.assertNotIn("literal_enum_values", rows[key][0])
        self.assertEqual(rows["initial_then_append"][0]["literal_enum_values"], ["first", "second"])

    def test_literal_vector_defaults_are_exact_and_conservative(self):
        cases = [
            ("coFloats", "Floats{0.4, 0.6, 1e-2,}", [0.4, 0.6, 0.01]),
            ("coInts", "Ints{35, -1, 0}", [35, -1, 0]),
            ("coBools", "Bools{true, false, 1, 0}", [True, False, True, False]),
            ("coPercents", "Percents{95, 101.5}", [95, 101.5]),
            ("coFloats", "FloatsNullable{0}", None),
            ("coFloats", "Floats(3, 0.4)", None),
            ("coFloats", "Floats{DEFAULT_SPEED}", None),
            ("coFloats", "Floats{010}", None),
            ("coInts", "Ints{1.5}", None),
            ("coInts", "Ints{2147483648}", None),
            ("coInts", "Ints{1,,2}", None),
            ("coInts", "Ints{}", None),
            ("coBools", "Bools{2}", None),
            ("coFloats", "Ints{1}", None),
            ("coStrings", 'Strings{"arbitrary"}', None),
        ]
        for kind, expr, expected in cases:
            with self.subTest(kind=kind, expr=expr):
                source = ('def = this->add("example", ' + kind + ');\n'
                          'def->set_default_value(new ConfigOption' + expr + ');')
                row = catalog.extract(source)["settings"]["example"][0]
                self.assertEqual(row.get("literal_default"), expected)
                if expected is None:
                    self.assertNotIn("literal_default", row)
        conflict = catalog.extract(
            'def = this->add("v", coInts);\n'
            'def->set_default_value(new ConfigOptionInts{1});\n'
            'def->set_default_value(new ConfigOptionInts{2});'
        )["settings"]["v"][0]
        self.assertNotIn("literal_default", conflict)
        self.assertIn("literal_default", conflict["ambiguous_fields"])

    def test_unknown_contiguous_default_invalidates_literal_in_either_order(self):
        for kind, literal, unknown in [
            ("coFloats", "Floats{0.4}", "Floats{DEFAULT_SPEED}"),
            ("coInts", "Ints{3}", "Ints(3, 1)"),
            ("coBools", "Bools{true}", "Bools{enabled}"),
            ("coFloat", "Float(0.2)", "Float(DEFAULT_HEIGHT)"),
        ]:
            for expressions in ((literal, unknown), (unknown, literal),
                                (literal, unknown, literal)):
                with self.subTest(kind=kind, expressions=expressions):
                    source = 'def = this->add("v", ' + kind + ');\n' + "\n".join(
                        "def->set_default_value(new ConfigOption" + expr + ");"
                        for expr in expressions)
                    row = catalog.extract(source)["settings"]["v"][0]
                    self.assertNotIn("literal_default", row)
                    self.assertIn("literal_default", row["ambiguous_fields"])

    def test_absolute_or_percent_defaults_are_discriminated(self):
        cases = [
            ("coFloatOrPercent", "FloatOrPercent(50, true)", {"value": 50, "percent": True}),
            ("coFloatOrPercent", "FloatOrPercent{50, false}", {"value": 50, "percent": False}),
            ("coFloatOrPercent", "FloatOrPercent{0, 0}", {"value": 0, "percent": False}),
            ("coFloatsOrPercents", "FloatsOrPercents{FloatOrPercent(2.5, false), FloatOrPercent{80, true},}",
             [{"value": 2.5, "percent": False}, {"value": 80, "percent": True}]),
            ("coFloatOrPercent", "FloatOrPercent(010, false)", None),
            ("coFloatOrPercent", "FloatOrPercent(10, enabled)", None),
            ("coFloatOrPercent", "FloatOrPercent(10, 2)", None),
            ("coFloatsOrPercents", "FloatsOrPercentsNullable{FloatOrPercent(10, true)}", None),
            ("coFloatsOrPercents", "FloatsOrPercents{FloatOrPercent(10, true), factory()}", None),
            ("coFloatsOrPercents", "FloatsOrPercents{FloatOrPercent(10, true),,}", None),
            ("coFloatsOrPercents", "FloatsOrPercents{}", None),
            ("coFloat", "FloatOrPercent(50, true)", None),
        ]
        for kind, expr, expected in cases:
            with self.subTest(kind=kind, expr=expr):
                source = f'def = this->add("compound", {kind});\ndef->set_default_value(new ConfigOption{expr});'
                row = catalog.extract(source)["settings"]["compound"][0]
                self.assertEqual(row.get("literal_default"), expected)
        for second in ("FloatOrPercent(50, false)", "FloatOrPercent(UNKNOWN, true)"):
            row = catalog.extract(
                'def = this->add("compound", coFloatOrPercent);\n'
                'def->set_default_value(new ConfigOptionFloatOrPercent(50, true));\n'
                f'def->set_default_value(new ConfigOption{second});'
            )["settings"]["compound"][0]
            self.assertNotIn("literal_default", row)
            self.assertIn("literal_default", row["ambiguous_fields"])

    def test_literal_coordinate_defaults(self):
        cases = [
            ("coPoint", "Point(Vec2d(-1.25, 2e2))", [-1.25, 200]),
            ("coPoint3", "Point3(Vec3d(0, 1, 2))", [0, 1, 2]),
            ("coPoints", "Points{Vec2d(0,0), Vec2d(50, -2.5),}", [[0, 0], [50, -2.5]]),
            ("coPoint", "Point(Vec2d(9007199254740994, 0))", [9007199254740994, 0]),
            ("coPoint", "Point(Vec2d(9007199254740993, 0))", None),
            ("coPoint", "Point(Vec2d(-9007199254740993, 0))", None),
            ("coPoint", "Point(Vec2d(9223372036854775808, 0))", None),
            ("coPoint", "Point(Vec2d(1e-400, 0))", None),
            ("coPoint", "Point(Vec2d(-1e-400, 0))", None),
            ("coPoint", "Point(Vec2d(0e-400, 0))", [0, 0]),
            ("coPoint", "Point(Vec2d(5e-324, 0))", [5e-324, 0]),
            ("coPoint3", "Point3(Vec3d(0, 1, 1e-400))", None),
            ("coPoints", "Points{Vec2d(0,0), Vec2d(9007199254740993,0)}", None),
            ("coPoint", "Point(Vec2d(010, 0))", None),
            ("coPoint", "Point(Vec2d(0, 1, 2))", None),
            ("coPoint", "Point(Vec2d(0, DEFAULT_Y))", None),
            ("coPoint", "Point()", None),
            ("coPoints", "Points{}", None),
            ("coPoints", "Points{Vec2d(0,0),,}", None),
            ("coPoints", "Points{Vec2d(0,0), factory()}", None),
            ("coPoints", "Points{Vec2d(0,0) Vec2d(1,1)}", None),
            ("coPoints", "Points{Vec2d(0,0), Vec2d(1e999,1)}", None),
            ("coPoint", "Point3(Vec3d(0,1,2))", None),
            ("coPointsGroups", "PointsGroups{}", None),
        ]
        for kind, expr, expected in cases:
            with self.subTest(kind=kind, expr=expr):
                source = f'def = this->add("p", {kind});\ndef->set_default_value(new ConfigOption{expr});'
                row = catalog.extract(source)["settings"]["p"][0]
                self.assertEqual(row.get("literal_default"), expected)
        row = catalog.extract(
            'def = this->add("p", coPoint);\n'
            'def->set_default_value(new ConfigOptionPoint(Vec2d(1,2)));\n'
            'def->set_default_value(new ConfigOptionPoint(factory()));'
        )["settings"]["p"][0]
        self.assertNotIn("literal_default", row)
        self.assertIn("literal_default", row["ambiguous_fields"])

    def test_native_coordinate_serialization(self):
        for kind, value in [
            ("coPoint", "-1.25,2e2"), ("coPoint3", "1,2,3"),
            ("coPoints", ["0x0", "50x-2.5"]), ("coPoints", []),
            ("coPointsGroups", ["0x0,50x0,50x50", "1x2"]), ("coPointsGroups", []),
        ]:
            with self.subTest(kind=kind, value=value):
                self.assertTrue(catalog._safe_serialized_value(value, [{"type": kind}]))
        for kind, value in [
            ("coPoint", "1,2,3"), ("coPoint", "1,NaN"),
            ("coPoint", "1,2\n"), ("coPoint", [1, 2]),
            ("coPoint3", "1,2"), ("coPoint3", "1,2,1e999"),
            ("coPoints", "0x0"), ("coPoints", ["0x0", "script"]),
            ("coPoints", ["0x0"] * 129), ("coPoints", ["0x0,1x1"]),
            ("coPointsGroups", ["0x0,"]), ("coPointsGroups", [""]),
            ("coPointsGroups", ["0x0,1x1"] * 129),
            ("coPointsGroups", [",".join(["0x0"] * 513)]),
            ("coPointsGroups", [["0x0"]]), ("coStrings", ["0x0"]),
        ]:
            with self.subTest(kind=kind, value=str(value)[:100]):
                self.assertFalse(catalog._safe_serialized_value(value, [{"type": kind}]))
        self.assertFalse(catalog._safe_serialized_value("1,2", [{"type":"coPoint"}, {"type":"coString"}]))

    def test_native_compound_vector_serialization(self):
        declarations = [{"type": "coFloatsOrPercents"}]
        self.assertTrue(catalog._safe_serialized_value(["0.4", "75%", "-2.5"], declarations))
        for value in ("75%", ["75%", "script"], ["NaN%"], [True], ["1%%"], ["1"] * 129):
            with self.subTest(value=value):
                self.assertFalse(catalog._safe_serialized_value(value, declarations))
        self.assertFalse(catalog._safe_serialized_value(["75%"], [{"type": "coFloatsOrPercents"}, {"type": "coFloats"}]))

    def test_exact_release_catalog_and_pagination(self):
        data = json.loads(catalog.CATALOG_PATH.read_text())
        expected = {'bambu': 765, 'orca': 966, 'prusa': 566, 'qidi': 708, 'snapmaker': 770, 'orca254': 967, 'orca255': 967, 'prusa298': 566, 'snapmaker243': 770, 'elegoo1535': 832}
        self.assertEqual({k: v["registered_key_count"] for k,v in data["targets"].items()}, expected)
        self.assertEqual(sum(expected.values()), 7877)
        for slug, target in data["targets"].items():
            self.assertEqual(len(target["settings"]) + target["excluded_key_count"], expected[slug])
            self.assertTrue(target["git_blob"].startswith(catalog.SOURCES[slug][-1]))
            self.assertEqual(len(target["sha256"]), 64)
            identity = {"id": slug, "name": target["name"], "version": target["version"], "family": "orca" if not slug.startswith("prusa") else "prusa"}
            first = catalog.query_settings(identity, {"limit": 7})
            second = catalog.query_settings(identity, {"offset": first["next_offset"], "limit": 7})
            self.assertEqual(first["status"], "ok")
            self.assertEqual(len(first["settings"]), 7)
            self.assertEqual(first["next_offset"], 7)
            self.assertFalse(set(r["key"] for r in first["settings"]) & set(r["key"] for r in second["settings"]))
            self.assertFalse(first["native_write_verified"])
            self.assertFalse(first["native_read_verified"])
            self.assertFalse(first["effective_values_available"])
            focused = catalog.query_settings(identity, {"keys": ["layer_height", "seam_position", "not_registered"]})
            self.assertEqual(focused["missing_keys"], ["not_registered"])
            self.assertEqual(focused["matched"], 2)
            self.assertEqual(focused["settings"][0]["key"], "layer_height")
            self.assertEqual(focused["settings"][0]["declarations"][0]["type"], "coFloat")
            self.assertEqual(focused["settings"][0]["declarations"][0]["unit"], "mm")
            self.assertTrue(focused["settings"][1]["declarations"][0]["literal_enum_values"])
            self.assertEqual(catalog.query_settings({**identity, "version": "other"}, {})["status"], "unsupported")

    def test_query_validation_and_existing_adapter_separation(self):
        t = {"id": "test", "name": "OrcaSlicer", "version": "2.5.2", "family": "orca"}
        for request in ({"limit":0}, {"limit":101}, {"offset":-1}, {"offset": True}, {"keys":[]}, {"keys":["layer_height","layer_height"]},
                        {"query":"height","keys":["layer_height"]}, {"unknown":1}):
            with self.assertRaises(ValueError):
                catalog.query_settings(t, request)
        scoped = catalog.query_settings(t, {"keys":["layer_height"]},
                                       change_properties={"layer_height": {"x-native-scopes":["process","object"]}})
        self.assertEqual(scoped["settings"][0]["existing_process_adapter_scopes"], ["process","object"])
        self.assertFalse(scoped["native_write_verified"])

    def test_native_join_only_exposes_typed_exported_values(self):
        target = {"id":"test","name":"Bambu Studio","version":"02.09.02.65","family":"orca"}
        page = catalog.query_settings(target, {"keys":["layer_height","wall_loops","seam_position",
            "enable_support","filament_colour","nozzle_diameter","password","not_registered"]})
        values = {"layer_height":"0.2", "wall_loops":"3", "seam_position":"not-a-native-enum",
                  "enable_support":"1", "filament_colour":["#FFFFFF"], "password":"sensitive"}
        result = catalog.join_native_settings(page, values)
        by_key = {r["key"]: r for r in result["settings"]}
        self.assertEqual(by_key["layer_height"]["native_serialized_value"], "0.2")
        self.assertEqual(by_key["wall_loops"]["native_serialized_value"], "3")
        self.assertEqual(by_key["enable_support"]["native_serialized_value"], "1")
        self.assertEqual(by_key["seam_position"]["native_readback"], "value_not_returned")
        self.assertEqual(by_key["nozzle_diameter"]["native_readback"], "not_exported")
        self.assertNotIn("sensitive", json.dumps(result))
        self.assertFalse(result["native_write_verified"])
        self.assertFalse(result["effective_values_available"])
        self.assertEqual(result["inline_value_count"], 3)
        self.assertEqual(catalog.join_native_settings({"status":"unsupported"}, values), {"status":"unsupported"})

    def test_native_join_rejects_untrusted_serialization(self):
        for value, kind in [("NaN","coFloat"), ("command","coString"), ("1.5","coInt"),
                            (True,"coInt"), (["1","secret"],"coFloats"), (["1"]*129,"coFloats")]:
            self.assertFalse(catalog._safe_serialized_value(value,[{"type":kind}]))
        self.assertTrue(catalog._safe_serialized_value(["0.4","0.6"],[{"type":"coFloats"}]))
        self.assertTrue(catalog._safe_serialized_value("50%",[{"type":"coPercent"}]))

    def test_service_existing_tool_contract(self):
        from universal_slicer import service
        with tempfile.TemporaryDirectory() as folder:
            svc = service.Service(folder)
            svc.inventory = {"installations": [{"id":"exact","name":"Bambu Studio","version":"02.09.02.65","family":"orca"}]}
            result = svc.call("slicer_capabilities", {"slicer_id":"exact","settings_catalog":{"keys":["layer_height"]}})
            self.assertEqual(result["settings"][0]["declarations"][0]["literal_default"], 0.2)
            self.assertEqual(result["target"]["version"], "02.09.02.65")
            self.assertFalse(result["native_write_verified"])
            with self.assertRaises(ValueError):
                svc.call("slicer_capabilities", {"slicer_id":"exact","settings_catalog":{},"detail":"summary"})
            advertised = next(t for t in svc.tools() if t["name"] == "slicer_capabilities")
            self.assertIn("settings_catalog", advertised["inputSchema"]["properties"])
