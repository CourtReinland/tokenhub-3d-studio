#!/usr/bin/env python3
"""Preview timing and locked-camera helpers (no Blender)."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.preview import (
    PREVIEW_STUDIO_INTENSITY,
    PREVIEW_STUDIO_WORLD_SPACE,
    PREVIEW_TURNTABLE_FPS,
    PREVIEW_TURNTABLE_N,
    camera_plan,
    is_cyclic_clip,
    metric_sample_frames,
    preview_times,
    projected_span,
    split_frame,
    turntable_angles,
)


def _box(cx, cy, cz, s=1.0):
    h = s * 0.5
    return [
        (cx - h, cy - h, cz - h),
        (cx + h, cy - h, cz - h),
        (cx - h, cy + h, cz - h),
        (cx + h, cy + h, cz - h),
        (cx - h, cy - h, cz + h),
        (cx + h, cy - h, cz + h),
        (cx - h, cy + h, cz + h),
        (cx + h, cy + h, cz + h),
    ]


class MetricSamplingUnchanged(unittest.TestCase):
    def test_short_clip_is_every_integer_frame(self):
        frames, step = metric_sample_frames(0, 17, max_renders=36)
        self.assertEqual(step, 1)
        self.assertEqual(frames, list(range(0, 18)))
        self.assertEqual(len(frames), 18)

    def test_43_frame_clip_strides_and_keeps_last(self):
        frames, step = metric_sample_frames(1, 43, max_renders=36)
        self.assertEqual(step, 2)
        self.assertEqual(frames[0], 1)
        self.assertEqual(frames[-1], 43)
        self.assertLessEqual(len(frames), 37)
        self.assertGreaterEqual(len(frames), 22)


class CyclicPreviewTimes(unittest.TestCase):
    def test_drops_duplicate_last_pose(self):
        first = _box(0, 0, 0)
        last = _box(0, 0, 0)
        self.assertTrue(is_cyclic_clip(first, last, 2.0))
        plan = preview_times(1, 43, 60.0, first_pts=first, last_pts=last, height=2.0)
        self.assertTrue(plan["cyclic"])
        self.assertTrue(plan["exclusive_end"])
        self.assertEqual(plan["times"][0], 1.0)
        self.assertLess(plan["times"][-1], 43.0)
        self.assertGreaterEqual(plan["times"][-1], 42.0)
        self.assertNotIn(43.0, plan["times"])
        self.assertEqual(plan["n"], 42)
        self.assertAlmostEqual(plan["fps"], 60.0, places=5)
        self.assertAlmostEqual(plan["duration_sec"], 42.0 / 60.0, places=5)

    def test_even_spacing_no_hitch(self):
        plan = preview_times(1, 43, 60.0, cyclic=True)
        dts = [plan["times"][i + 1] - plan["times"][i] for i in range(plan["n"] - 1)]
        self.assertTrue(dts)
        self.assertLess(max(dts) - min(dts), 1e-9)
        # Loop seam: last sample is one step before the first of the next play.
        step = dts[0]
        self.assertAlmostEqual(plan["times"][-1] + step, 43.0, places=9)

    def test_non_cyclic_keeps_last_pose(self):
        first = _box(0, 0, 0)
        last = _box(0, 0, 1.0)
        self.assertFalse(is_cyclic_clip(first, last, 2.0))
        plan = preview_times(1, 43, 60.0, first_pts=first, last_pts=last, height=2.0)
        self.assertFalse(plan["cyclic"])
        self.assertEqual(plan["times"][0], 1.0)
        self.assertEqual(plan["times"][-1], 43.0)


class SubframePreviewTimes(unittest.TestCase):
    def test_24fps_scene_upsamples_toward_60(self):
        # 18 inclusive frames 0–17, cyclic: cycle is 17/24 s.
        plan = preview_times(0, 17, 24.0, cyclic=True, target_fps=60.0)
        duration = 17.0 / 24.0
        self.assertAlmostEqual(plan["duration_sec"], duration, places=6)
        self.assertGreaterEqual(plan["n"], 40)
        self.assertLessEqual(plan["n"], 45)
        self.assertGreaterEqual(plan["fps"], 55.0)
        self.assertLessEqual(plan["fps"], 65.0)
        # Fractional times (subframe) — not only the 18 integers.
        frac = [t for t in plan["times"] if abs(t - round(t)) > 1e-6]
        self.assertGreater(len(frac), 10)
        self.assertLess(plan["times"][-1], 17.0)

    def test_split_frame_matches_blender(self):
        whole, sub = split_frame(12.0)
        self.assertEqual(whole, 12)
        self.assertEqual(sub, 0.0)
        whole, sub = split_frame(12.25)
        self.assertEqual(whole, 12)
        self.assertAlmostEqual(sub, 0.25)

    def test_long_clip_caps_frame_count(self):
        plan = preview_times(1, 1 + 12 * 60, 60.0, cyclic=False, max_frames=180)
        self.assertEqual(plan["n"], 180)
        self.assertLessEqual(plan["n"], 180)


class LockedCamera(unittest.TestCase):
    def test_union_scale_is_stable_when_bounds_jitter(self):
        look = (0.0, -1.0, 0.0)
        up = (0.0, 0.0, 1.0)
        frames = [
            _box(0.0, 0.0, 0.35, s=2.70),
            _box(0.0, 0.0, 0.36, s=2.73),
            _box(0.02, 0.0, 0.35, s=2.71),
        ]
        per_frame = []
        for fr in frames:
            c, _ = __import__("charpipe.preview", fromlist=["aabb_center_extent"]).aabb_center_extent(fr)
            per_frame.append(projected_span(fr, look, up, c))
        self.assertGreater(max(per_frame) - min(per_frame), 1e-4)
        plan = camera_plan(frames, look, up, in_place=True, pad=1.0)
        self.assertFalse(plan["follow"])
        for fr in frames:
            span = projected_span(fr, look, up, plan["center"])
            self.assertLessEqual(span, plan["ortho_scale"] + 1e-9)

    def test_traveling_follows_with_fixed_scale(self):
        look = (0.0, -1.0, 0.0)
        up = (0.0, 0.0, 1.0)
        frames = [_box(float(i), 0.0, 0.0, s=1.0) for i in range(5)]
        plan = camera_plan(frames, look, up, in_place=False, pad=1.0)
        self.assertTrue(plan["follow"])
        self.assertIsNone(plan["center"])
        self.assertAlmostEqual(plan["ortho_scale"], 1.0, places=5)


class PreviewLightingAndTurntable(unittest.TestCase):
    def test_studio_light_is_camera_space_and_bright(self):
        self.assertFalse(PREVIEW_STUDIO_WORLD_SPACE)
        self.assertGreaterEqual(PREVIEW_STUDIO_INTENSITY, 1.8)
        with open(os.path.join(ROOT, "charpipe", "blender", "analyze.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("PREVIEW_STUDIO_WORLD_SPACE", src)
        self.assertIn("use_world_space_lighting = bool(PREVIEW_STUDIO_WORLD_SPACE)", src)
        # Default shading must not force world-locked studio light.
        self.assertNotIn("use_world_space_lighting = True", src)

    def test_turntable_has_even_steps_and_enough_frames(self):
        self.assertGreaterEqual(PREVIEW_TURNTABLE_N, 24)
        self.assertGreaterEqual(PREVIEW_TURNTABLE_FPS, 24.0)
        angs = turntable_angles()
        self.assertEqual(len(angs), PREVIEW_TURNTABLE_N)
        self.assertEqual(angs[0], 0.0)
        self.assertLess(angs[-1], 360.0)
        dts = [angs[i + 1] - angs[i] for i in range(len(angs) - 1)]
        self.assertLess(max(dts) - min(dts), 1e-9)
        self.assertAlmostEqual(dts[0] + angs[-1], 360.0, places=6)


if __name__ == "__main__":
    unittest.main()
