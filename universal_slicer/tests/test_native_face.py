"""Face readback contracts. Synthetic measurements are not native proof."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from universal_slicer import native_face as module


def state(side=False, cube=False):
    half = [10, 10, 10] if cube else [10, 15, 5]
    dimensions = [2*x for x in half]
    rotation = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]] if side else [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    offset = [0, 0, half[0] if side else half[2]]
    world_size = [dimensions[2], dimensions[1], dimensions[0]] if side else dimensions
    world = {"min": [-world_size[0]/2, -world_size[1]/2, 0],
             "max": [world_size[0]/2, world_size[1]/2, world_size[2]], "size": world_size}
    planes = []
    for axis in range(3):
        for sign in (-1, 1):
            normal = [0, 0, 0]
            normal[axis] = sign
            center = [v * h for v, h in zip(normal, half)]
            area = dimensions[(axis+1)%3] * dimensions[(axis+2)%3]
            planes.append({"normal": normal, "center": center, "area_mm2": area})
    obj = {"triangle_count": 12, "instance_count": 1, "planes": planes, "plane_count": 6,
           "bbox_world": world, "bbox_object": {"min": [-x for x in half], "max": half, "size": dimensions},
           "instance_offset": offset}
    geometry = {"status": "PASS", "object_count": 1, "instance_count": 1,
                "dimensions_mm": world_size, "bbox_mm": {"min": world["min"], "max": world["max"]},
                "objects": [{"build_transform": {"linear_3x3": rotation, "translation_mm": offset}}]}
    return {"objects": [obj]}, geometry


class NativeFaceContracts(unittest.TestCase):
    def test_side_face_requires_downward_normal_and_bed_contact(self):
        before, geometry = state()
        candidates = module.select_candidates(before, geometry, "normal", [1, 0, 0])
        after, actual = state(True)
        check = module.verify_placement(before, candidates, after, actual)
        self.assertEqual(check["status"], "passed")
        self.assertEqual(check["matched_faces"][0]["normal_world"], [0, 0, -1])
        self.assertEqual(actual["dimensions_mm"], [10, 30, 20])

    def test_same_bounds_cube_does_not_hide_ignored_orientation(self):
        before, geometry = state(cube=True)
        candidates = module.select_candidates(before, geometry, "normal", [1, 0, 0])
        ignored = module.verify_placement(before, candidates, before, geometry)
        self.assertEqual(ignored["status"], "failed")
        self.assertFalse(ignored["checks"]["requested_face_down_on_bed"])
        after, rotated = state(True, cube=True)
        self.assertEqual(geometry["dimensions_mm"], rotated["dimensions_mm"])
        self.assertEqual(module.verify_placement(before, candidates, after, rotated)["status"], "passed")

    def test_largest_prefers_already_downward_equal_face(self):
        data, geometry = state()
        candidates = module.select_candidates(data, geometry, "largest")
        self.assertEqual([p["normal"] for p in candidates], [[0, 0, -1]])
        self.assertEqual(module.verify_placement(data, candidates, data, geometry)["status"], "passed")
        side_data, side_geo = state(True)
        candidates = module.select_candidates(side_data, side_geo, "largest")
        self.assertEqual({tuple(p["normal"]) for p in candidates}, {(0, 0, -1), (0, 0, 1)})
        self.assertEqual(module.verify_placement(side_data, candidates, data, geometry)["status"], "passed")

    def test_point_requires_observed_native_center_without_polygon_reimplementation(self):
        data, geometry = state()
        self.assertEqual(module.select_candidates(data, geometry, "point", [10, 0, 0])[0]["normal"], [1, 0, 0])
        with self.assertRaisesRegex(ValueError, "reported face center"):
            module.select_candidates(data, geometry, "point", [10, 100, 100])
        data["objects"][0]["plane_count"] = 200
        with self.assertRaisesRegex(ValueError, "truncated"):
            module.select_candidates(data, geometry, "largest")

    def test_sinking_face_or_changed_mesh_cannot_pass(self):
        before, geometry = state()
        candidates = module.select_candidates(before, geometry, "normal", [1, 0, 0])
        after, actual = state(True)
        for mutation in ("bed", "triangles", "center"):
            data, geo = copy.deepcopy(after), copy.deepcopy(actual)
            if mutation == "bed": geo["bbox_mm"]["min"][2] = -1
            elif mutation == "triangles": data["objects"][0]["triangle_count"] = 24
            else: geo["objects"][0]["build_transform"]["translation_mm"][2] = 11
            with self.subTest(mutation=mutation):
                self.assertEqual(module.verify_placement(before, candidates, data, geo)["status"], "failed")

    def test_normal_uses_inverse_transpose_and_refuses_singular_transform(self):
        value = module._world_normal([[2, 0, 0], [0, 1, 0], [0, 0, .5]], [1, 0, 1])
        self.assertAlmostEqual(value[2] / value[0], 4)
        with self.assertRaisesRegex(ValueError, "singular"):
            module._world_normal([[0, 0, 0], [0, 1, 0], [0, 0, 1]], [1, 0, 0])

    def test_wrong_release_and_invalid_selector_never_start_native(self):
        with patch.object(module.native, "_execute") as run:
            for target, mode, vector in [({"name": "Bambu Studio", "version": "02.09.02.62"}, "largest", None),
                                         ({"name": "OrcaSlicer", "version": "2.5.2"}, "normal", [0, 0, 0]),
                                         ({"name": "OrcaSlicer", "version": "2.5.2"}, "largest", [1, 0, 0])]:
                with self.assertRaises(ValueError):
                    module.place_on_face_copy(target, "source.3mf", "out.3mf", ".", mode=mode, vector=vector)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
