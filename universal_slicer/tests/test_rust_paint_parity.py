"""Parity and timing for the selected Rust paint batch core."""
import os
import random
from collections import Counter
from universal_slicer.native_paint import decode_leaf_states, encode_whole_state, _summary
from universal_slicer.rust_paint import summarize_if_enabled
import unittest
from unittest.mock import patch


def reference(values):
    counts = Counter()
    invalid = 0
    for value in values:
        try:
            counts.update(decode_leaf_states(value))
        except ValueError:
            invalid += 1
    return dict(counts), invalid


def corpus():
    r = random.Random(84)
    def tree(depth):
        if depth == 0 or r.random() < .45:
            return encode_whole_state(r.randrange(33)) or "0"
        split = r.randrange(1, 4)
        header = format(split + 4*r.randrange(3 if split != 3 else 4), "X")
        return "".join(tree(depth-1) for _ in range(split+1)) + header
    return [tree(5) for _ in range(4000)] + [
        None, "", "0", "D", "1", "C", "FC", "FFC", "8402", "00", "bad", "A\0B", "é",
        *[encode_whole_state(i) for i in range(33)],
        *["".join(r.choices("0123456789ABCDEF", k=r.randrange(1,24))) for _ in range(3000)],
    ]


@unittest.skipUnless(os.getenv("VF_SLICER_RUST_PAINT_LIB"), "explicit native candidate not selected")
class RustParity(unittest.TestCase):
    def test_rust_batch_parity(self):
        values = corpus()
        self.assertEqual(summarize_if_enabled(values), reference(values))
        self.assertEqual(summarize_if_enabled([]), ({}, 0))
        for value in values[:100]+values[-50:]:
            self.assertEqual(summarize_if_enabled([value]), reference([value]))

    def test_existing_summary_path(self):
        mesh = {"paints": {i: {"paint_color": v} for i,v in enumerate(corpus()) if v is not None},
                "vertices": [], "triangles": [], "mesh_sha256": "fixture", "unit": "millimeter"}
        actual = _summary(("3D/3dmodel.model","1"),mesh)
        with patch.dict(os.environ, {"VF_SLICER_RUST_PAINT_LIB": ""}):
            self.assertEqual(_summary(("3D/3dmodel.model","1"),mesh), actual)


    def test_remap_batch_parity(self):
        from universal_slicer.native_paint import (
            remap_leaf_states, remap_leaf_states_batch,
        )
        from universal_slicer.rust_paint import remap_if_enabled
        values = []
        for value in corpus():
            try:
                decode_leaf_states(value)
            except ValueError:
                continue
            values.append(value)
        for mapping, limit in (
            ({"0": 32, "1": 2, "2": 1, "32": 0}, 32),
            ({str(i): (i + 1) % 33 for i in range(33)}, 32),
            ({"0": 1, "1": 0, "2": 2}, 2),
        ):
            expected = [remap_leaf_states(v, mapping, limit) for v in values]
            actual = remap_if_enabled(values, mapping)
            self.assertIsNotNone(actual, "candidate must export remap ABI")
            self.assertEqual(actual, expected)
            self.assertEqual(remap_leaf_states_batch(values, mapping, limit), expected)
        self.assertEqual(remap_if_enabled([], {"1": 2}), [])
        for value in ("C", "1", "44", "ZZ", "A\0B", 123, "?"):
            with self.assertRaises(ValueError):
                remap_leaf_states_batch(["841", value], {"1": 2})
        for mapping in ({}, {"1": True}, {"3": 1}, {"1": 3}, {"01": 1}):
            with self.assertRaises(ValueError):
                remap_leaf_states_batch(["841"], mapping, 2)


class RemapCompatibility(unittest.TestCase):
    def test_reference_and_older_library(self):
        from universal_slicer.native_paint import remap_leaf_states_batch
        values = ["841", "", None, "4", "48411"]
        expected = ["481", "", "", "8", "84811"]
        with patch.dict(os.environ, {"VF_SLICER_RUST_PAINT_LIB": ""}):
            self.assertEqual(remap_leaf_states_batch(values, {"1": 2, "2": 1}), expected)
        with patch("universal_slicer.rust_paint._selected_library",
                   return_value=(object(), None)):
            self.assertEqual(remap_leaf_states_batch(values, {"1": 2, "2": 1}), expected)
