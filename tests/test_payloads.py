#!/usr/bin/env python3
"""Payload builder matches TokenHub international docs. No network."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.payloads import (
    PayloadError,
    build_generate_payload,
    build_postprocess_payload,
    clamp_face_count,
    hosting_requirement,
    tripo_face_limit,
)


class ExpressTests(unittest.TestCase):
    def test_express_omits_unsupported_fields(self):
        p = build_generate_payload({
            "model": "hy-3d-express",
            "generate_type": "Normal",
            "face_count": 80000,
            "enable_pbr": True,
            "views": {"front": {"image_base64": "abc"}},
        })
        self.assertEqual(p["model"], "hy-3d-express")
        self.assertNotIn("generate_type", p)
        self.assertNotIn("face_count", p)
        self.assertNotIn("multi_view_images", p)
        self.assertEqual(p["image_base64"], "abc")
        self.assertTrue(p.get("enable_pbr"))

    def test_express_geometry_is_enable_geometry(self):
        p = build_generate_payload({
            "model": "hy-3d-express",
            "generate_type": "Geometry",
            "views": {"front": {"url": "https://example.com/a.png"}},
        })
        self.assertTrue(p.get("enable_geometry"))
        self.assertNotIn("generate_type", p)

    def test_express_rejects_multiview(self):
        with self.assertRaises(PayloadError):
            build_generate_payload({
                "model": "hy-3d-express",
                "views": {"front": {"url": "https://e/a.png"}, "back": {"url": "https://e/b.png"}},
            })


class FaceCountTests(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(clamp_face_count("hy-3d-3.6", 500), 1000)
        self.assertEqual(clamp_face_count("hy-3d-3.1", 1000), 3000)
        self.assertEqual(clamp_face_count("hy-3d-3.1", 2_000_000), 1_500_000)
        self.assertEqual(clamp_face_count("hy-3d-3.6", 2_000_000), 2_000_000)

    def test_tripo_quad_31_is_150k_not_25k(self):
        self.assertEqual(tripo_face_limit("tripo-3d-3.1", 100_000, quad=True), 100_000)
        self.assertEqual(tripo_face_limit("tripo-3d-3.1", 200_000, quad=True), 150_000)
        self.assertEqual(tripo_face_limit("tripo-3d-p2", 40000, quad=True), 25000)

    def test_smart_low_poly_limits(self):
        self.assertEqual(tripo_face_limit("tripo-3d-3.1", 50000, smart_low_poly=True), 20000)
        self.assertEqual(tripo_face_limit("tripo-3d-3.1", 50000, quad=True, smart_low_poly=True), 10000)


class TripoInputTests(unittest.TestCase):
    def test_multiview_is_array_of_one_object(self):
        p = build_generate_payload({
            "model": "tripo-3d-3.1",
            "views": {
                "front": {"url": "https://e/f.png"},
                "back": {"url": "https://e/b.png"},
            },
            "tripo_face_limit": 80000,
        })
        self.assertIsInstance(p["inputs"], list)
        self.assertEqual(p["inputs"][0]["front"], "https://e/f.png")
        self.assertEqual(p["inputs"][0]["back"], "https://e/b.png")
        self.assertNotIn("export_orientation", p)
        self.assertEqual(p["face_limit"], 80000)

    def test_official_field_names_on_generate(self):
        p = build_generate_payload({
            "model": "tripo-3d-3.1",
            "views": {
                "front": {"url": "https://e/f.png"},
                "back": {"url": "https://e/b.png"},
                "left": {"url": "https://e/l.png"},
            },
            "texture": True,
            "pbr": True,
            "texture_quality": "standard",
            "face_limit": 80000,
        })
        self.assertEqual(p["face_limit"], 80000)
        self.assertTrue(p["texture"])
        self.assertTrue(p["pbr"])
        self.assertEqual(p["texture_quality"], "standard")
        self.assertEqual(p["inputs"][0]["left"], "https://e/l.png")

    def test_no_export_orientation_by_default(self):
        p = build_generate_payload({
            "model": "tripo-3d-3.1",
            "views": {"front": {"url": "https://e/f.png"}},
            "export_orientation": "+y",
        })
        self.assertNotIn("export_orientation", p)


class PostprocessTests(unittest.TestCase):
    def test_animation_requires_task_id(self):
        p = build_postprocess_payload("animate", {"input": "abc123", "animation": "preset:walk"})
        self.assertEqual(p["input"], "abc123")
        with self.assertRaises(PayloadError):
            build_postprocess_payload("animate", {"input": "https://e/model.glb"})

    def test_rig_check_glb_only(self):
        with self.assertRaises(PayloadError):
            build_postprocess_payload("rig_check", {"input": "https://e/model.fbx"})
        p = build_postprocess_payload("rig_check", {"input": "https://e/model.glb"})
        self.assertEqual(p["model"], "tripo-3d-rigging-check")

    def test_retopo_v3_bakes_and_smart_uv(self):
        p = build_postprocess_payload("retopo", {
            "model": "tripo-3d-retopology",
            "input": "https://e/model.glb",
            "model_version": "v3.0",
            "smart_uv": True,
        })
        self.assertTrue(p["bake"])
        self.assertTrue(p["smart_uv"])
        self.assertEqual(p["model_version"], "v3.0")
        self.assertNotIn("quad", p)

    def test_hosting_animation_vs_retopo(self):
        a = hosting_requirement("animate", has_task_id=True, has_result_url=False)
        self.assertFalse(a["required"])
        r = hosting_requirement("retopo", has_task_id=True, has_result_url=False)
        self.assertTrue(r["required"])
        r2 = hosting_requirement("retopo", has_task_id=True, has_result_url=True)
        self.assertFalse(r2["required"])


if __name__ == "__main__":
    unittest.main()
