import json, pathlib, sys, unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from universal_slicer import native_configure as m
class ProcessBatchContracts(unittest.TestCase):
    def test_new_source_types_and_registered_scopes(self):
        expected={'alternate_extra_wall':'coBool','only_one_wall_first_layer':'coBool','bridge_angle':'coFloat','infill_direction':'coFloat','top_surface_density':'coPercent','bottom_surface_density':'coPercent','support_interface_spacing':'coFloat','support_base_pattern_spacing':'coFloat','support_angle':'coFloat','minimum_sparse_infill_area':'coFloat','elefant_foot_compensation':'coFloat','support_speed':'coFloats','support_interface_speed':'coFloats'}
        catalog=json.loads((pathlib.Path(m.__file__).parent/'upstream/source-settings-catalog.json').read_text())['targets']
        for key,kind in expected.items():
            for target in ('bambu','orca','snapmaker'):
                with self.subTest(key=key,target=target):
                    self.assertEqual({d['type'] for d in catalog[target]['settings'][key]}, {kind})
            region = {'alternate_extra_wall','bridge_angle','infill_direction','top_surface_density','bottom_surface_density','minimum_sparse_infill_area'}
            object_only = {'support_interface_spacing', 'support_base_pattern_spacing', 'support_angle'}
            value = True if kind == 'coBool' else 20 if key == 'bottom_surface_density' else 1
            self.assertEqual(m.CHANGE_PROPERTIES[key]['x-native-scopes'],['process','object','layer'] if key in region else ['process','object'] if key in object_only else ['process'])
            for scope in ('object','layer','volume'):
                if (key in region and scope != 'volume') or (key in object_only and scope == 'object'):
                    self.assertIn(key,m.normalize_changes({key:value},scope=scope))
                else:
                    with self.assertRaises(ValueError): m.normalize_changes({key:value},scope=scope)
            with self.assertRaises(Exception): m.normalize_changes({key:1},mode='prusa')
    def test_native_formats_and_vector_cardinality(self):
        for key,value,expected in [('alternate_extra_wall',True,'1'),('bridge_angle',37,'37'),('top_surface_density',92,'92%'),('support_interface_spacing',0.42,'0.42'),('support_speed',95,['95','95','95','95']),('support_interface_speed',[71,72,73,74],['71','72','73','74'])]:
            with self.subTest(key=key):
                spec=m.normalize_changes({key:value})[key]
                native=m.native_setting_value(spec,['150']*4 if isinstance(expected,list) else None)
                self.assertEqual(native,expected)
                self.assertTrue(m.setting_matches(native,spec))
    def test_reject_out_of_source_bounds_and_wrong_types(self):
        for key,value in [('alternate_extra_wall',2),('bridge_angle',181),('infill_direction',-1),('top_surface_density',101),('bottom_surface_density',9),('support_angle',360),('support_speed',0),('support_interface_speed',[70,False]),('minimum_sparse_infill_area',-1),('elefant_foot_compensation',float('nan'))]:
            with self.subTest(key=key):
                with self.assertRaises(Exception): m.normalize_changes({key:value})
