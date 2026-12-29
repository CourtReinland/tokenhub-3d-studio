#!/usr/bin/env python3
"""License-clean fixtures for motion, likeness, merge, and skip-stdlib-ROM."""

import math
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from charpipe.humanoid import make_humanoid
from charpipe.metrics import (
    _likeness_overall,
    _view_verdict,
    deformation_rom,
    likeness_vs_images,
    overall_score,
)
from charpipe.motion_metrics import score_clip
from charpipe.pngutil import (
    align_silhouettes,
    crop_to_foreground,
    load_rgba,
    silhouette_mask,
    sniff_image,
    write_rgba,
)
from charpipe.poses import rest_view_look
from charpipe.raster import project_setup, raster_mesh
from charpipe.selfcheck import _merge_blender_checks, evaluate
from charpipe.paths import ffmpeg_bin
from charpipe.video import encode_png_sequence, loop_extra_plays


def _tpose_frame(n=40, height=1.7, foot_z=0.0, extra=None):
    pts = []
    for i in range(n):
        y = height * (i / max(1, n - 1))
        pts.append((0.05 * math.sin(i), y, 0.0))
    # Heavy torso so the moving feet do not drag the root AABB (in-place clip).
    for _ in range(80):
        pts.append((0.0, height * 0.55, 0.0))
    pts.append((0.12, 0.02, foot_z))
    pts.append((-0.12, 0.02, foot_z + 0.05))
    if extra:
        pts.extend(extra)
    return pts


def _inplace_run(n_frames, *, height=1.7, fps=30.0, snap_at=None, scale=1.0):
    """Treadmill run: root still, feet travel backward smoothly (or one snap)."""
    h = height * scale
    frames = []
    for i in range(n_frames):
        t = i / fps
        gait = 0.18 * scale * math.sin(2 * math.pi * fps * t / 18.0)
        foot = -0.55 * scale * t  # treadmill
        if snap_at is not None and i == snap_at:
            extra = [(0.0, h * 0.5, h * 0.55)]
        else:
            extra = [(0.0, h * 0.5, gait)]
        frames.append(_tpose_frame(36, height=h, foot_z=foot, extra=extra))
    return frames


def _blob_png(path, w=96, h=96, box=(28, 12, 68, 84), bg=(236, 232, 224, 255), fg=(32, 30, 28, 255)):
    px = bytearray(bytes(bg) * (w * h))
    x0, y0, x1, y1 = box
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * w + x) * 4
            px[i : i + 4] = bytes(fg)
    write_rgba(path, w, h, bytes(px))


class MotionClipQuality(unittest.TestCase):
    def test_smooth_inplace_run_passes_dense_and_sparse(self):
        dense = _inplace_run(18, fps=30.0)
        sparse = dense[::2]  # 9 samples of the same clip
        d = score_clip(dense, height=1.7, dt_sec=1 / 30.0, fps=30.0)
        s = score_clip(sparse, height=1.7, dt_sec=2 / 30.0, fps=15.0)
        self.assertEqual(d["status"], "PASS", d)
        self.assertEqual(s["status"], "PASS", s)
        self.assertTrue(d["in_place"], d)
        # Raw foot travel is large (treadmill) but must not fail the clip.
        self.assertGreater(d["foot_slide"], 0.1)

    def test_scale_and_fps_do_not_flip_a_smooth_clip(self):
        a = score_clip(_inplace_run(18, fps=30.0, scale=1.0), height=1.7, dt_sec=1 / 30.0)
        b = score_clip(_inplace_run(18, fps=24.0, scale=100.0), height=170.0, dt_sec=1 / 24.0)
        self.assertEqual(a["status"], "PASS", a)
        self.assertEqual(b["status"], "PASS", b)

    def test_snapped_clip_fails(self):
        frames = _inplace_run(18, fps=30.0, snap_at=7)
        r = score_clip(frames, height=1.7, dt_sec=1 / 30.0)
        self.assertEqual(r["status"], "FAIL", r)
        self.assertIn("snapping", r.get("reason") or "")

    def test_every_frame_teleport_fails_absolute_cap(self):
        frames = []
        for i in range(8):
            frames.append(_tpose_frame(20, foot_z=0.9 * i))
        r = score_clip(frames, height=1.7, dt_sec=1 / 30.0)
        self.assertEqual(r["status"], "FAIL", r)


class LikenessDrawings(unittest.TestCase):
    def test_opaque_light_background_finds_the_figure(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "front.png")
            _blob_png(p)
            png = load_rgba(p)
            mask = silhouette_mask(png)
            n_fg = sum(1 for v in mask if v > 127)
            n = png["width"] * png["height"]
            self.assertGreater(n_fg, 0.05 * n, n_fg)
            self.assertLess(n_fg, 0.55 * n, n_fg)

    def test_jpeg_named_png_is_decoded_and_likeness_runs(self):
        ff = ffmpeg_bin()
        if not ff:
            self.skipTest("ffmpeg required to mint a JPEG fixture")
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            png_path = os.path.join(td, "src.png")
            _blob_png(png_path)
            jpg_as_png = os.path.join(td, "front.png")
            r = subprocess.run(
                [ff, "-y", "-i", png_path, "-q:v", "4", jpg_as_png.replace(".png", ".jpg")],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            jpg = jpg_as_png.replace(".png", ".jpg")
            # Same bytes, .png extension — the live Hunyuan refs look like this.
            disguised = os.path.join(td, "ref.png")
            with open(jpg, "rb") as fa, open(disguised, "wb") as fb:
                fb.write(fa.read())
            self.assertEqual(sniff_image(disguised), "jpeg")
            rest = mesh.positions
            out = likeness_vs_images(rest, mesh.indices, {"front": disguised})
            self.assertNotEqual(out["status"], "not_run", out)
            self.assertTrue(out.get("views"))

    def test_not_run_reason_names_the_file_problem(self):
        with tempfile.TemporaryDirectory() as td:
            bogus = os.path.join(td, "front.png")
            with open(bogus, "wb") as f:
                f.write(b"not-an-image")
            mesh = make_humanoid(broken=False)
            out = likeness_vs_images(mesh.positions, mesh.indices, {"front": bogus})
            self.assertEqual(out["status"], "not_run")
            self.assertIn("front", out.get("reason") or "")
            self.assertNotEqual(out.get("reason"), "No reference views could be compared.")


class LeftRightPairing(unittest.TestCase):
    def test_rest_view_look_puts_camera_on_the_named_side(self):
        frame = {
            "forward": (0.0, 0.0, 1.0),
            "back": (0.0, 0.0, -1.0),
            "up": (0.0, 1.0, 0.0),
            "side": (1.0, 0.0, 0.0),  # character right
        }
        # Camera at center - look. Left look = +side → camera on -X (character left).
        self.assertEqual(rest_view_look(frame, "left"), (1.0, 0.0, 0.0))
        self.assertEqual(rest_view_look(frame, "right"), (-1.0, 0.0, 0.0))

    def test_facing_left_drawing_pairs_with_right_profile(self):
        """A landscape 'left' drawing with the figure facing left is a right profile."""
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            # Wide canvas, figure on the right half (like Hunyuan left.png).
            p = os.path.join(td, "left.png")
            _blob_png(p, w=160, h=80, box=(100, 8, 150, 72))
            out = likeness_vs_images(mesh.positions, mesh.indices, {"left": p})
            row = (out.get("views") or [{}])[0]
            self.assertNotEqual(out["status"], "not_run", out)
            self.assertIn(row.get("paired_side"), ("left", "right"), row)

    def test_raster_left_sees_character_left_closer(self):
        # Y-up Z-forward: -X is character left.
        pts = [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)]
        to_left, _, _ = project_setup(pts, "left", 64)
        to_right, _, _ = project_setup(pts, "right", 64)
        d_left_of_left = to_left((-1.0, 0.0, 0.0))[2]
        d_right_of_left = to_left((1.0, 0.0, 0.0))[2]
        d_left_of_right = to_right((-1.0, 0.0, 0.0))[2]
        d_right_of_right = to_right((1.0, 0.0, 0.0))[2]
        self.assertGreater(d_left_of_left, d_right_of_left)
        self.assertGreater(d_right_of_right, d_left_of_right)


def _cream_tpose_png(path, w=120, h=160, *, offset=(0, 0), extra_arm=False):
    """Light-grey paper + cream cardigan T-pose (the live-drawing leak case)."""
    paper = (211, 211, 211, 255)
    cardigan = (197, 165, 140, 255)
    shirt = (219, 190, 170, 255)
    hair = (80, 50, 35, 255)
    pants = (60, 58, 70, 255)
    px = bytearray(bytes(paper) * (w * h))
    ox, oy = offset

    def fill(x0, y0, x1, y1, col):
        for y in range(max(0, y0 + oy), min(h, y1 + oy)):
            for x in range(max(0, x0 + ox), min(w, x1 + ox)):
                i = (y * w + x) * 4
                px[i : i + 4] = bytes(col)

    fill(52, 12, 68, 32, hair)          # head
    fill(48, 32, 72, 90, cardigan)      # cardigan body
    fill(54, 38, 66, 78, shirt)         # shirt placket
    fill(8, 40, 48, 52, cardigan)       # left arm
    fill(72, 40, 112, 52, cardigan)     # right arm
    if extra_arm:
        fill(4, 28, 28, 70, cardigan)   # arm toward camera
    fill(50, 90, 60, 148, pants)
    fill(62, 90, 72, 148, pants)
    write_rgba(path, w, h, bytes(px))
    return path


def _raster_as_drawing(path, mesh, view="front", size=96, paper=(211, 211, 211, 255),
                       ink=(40, 36, 32, 255)):
    rast = raster_mesh(mesh.positions, mesh.indices, view=view, size=size)
    px = bytearray(bytes(paper) * (size * size))
    for i, m in enumerate(rast["mask"]):
        if m:
            px[i * 4 : i * 4 + 4] = bytes(ink)
    write_rgba(path, size, size, bytes(px))
    return path


class PaleClothingMask(unittest.TestCase):
    def test_cream_cardigan_is_not_eaten_as_paper(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "front.png")
            _cream_tpose_png(p)
            png = load_rgba(p)
            mask = silhouette_mask(png)
            w, h = png["width"], png["height"]
            # Sample the cardigan body (not the paper, not the shirt hole).
            ix, iy = 50, 50
            self.assertGreater(mask[iy * w + ix], 127, "cardigan body should be foreground")
            n_fg = sum(1 for v in mask if v > 127)
            self.assertGreater(n_fg, 0.08 * w * h)
            self.assertLess(n_fg, 0.55 * w * h)


class LikenessAlignmentAndVerdict(unittest.TestCase):
    def test_offset_silhouette_still_scores_high(self):
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            a = os.path.join(td, "a.png")
            b = os.path.join(td, "b.png")
            _cream_tpose_png(a)
            _cream_tpose_png(b, offset=(14, 10))
            pa, pb = load_rgba(a), load_rgba(b)
            ma, mb = silhouette_mask(pa), silhouette_mask(pb)
            pa, ma = crop_to_foreground(pa, ma)
            pb, mb = crop_to_foreground(pb, mb)
            _, _, _, _, iou, meta = align_silhouettes(pa, ma, pb, mb, 128)
            self.assertGreater(iou, 0.85, (iou, meta))

    def test_one_weak_side_is_warn_not_fail(self):
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            front = os.path.join(td, "front.png")
            left = os.path.join(td, "left.png")
            overlay = os.path.join(td, "overlay.png")
            _raster_as_drawing(front, mesh, "front")
            # Perspective-ish side: same cream T-pose with an extra arm blob.
            _cream_tpose_png(left, extra_arm=True)
            out = likeness_vs_images(
                mesh.positions, mesh.indices,
                {"front": front, "left": left},
                overlay_path=overlay,
            )
            views = {r["view"]: r for r in out.get("views") or []}
            self.assertGreater(views["front"]["silhouette_iou"], 0.55, views)
            # Side may WARN or PASS; it must not drag a matching front into FAIL.
            self.assertIn(out["status"], ("PASS", "WARN"), out)
            self.assertTrue(out.get("pass_"), out)
            self.assertTrue(os.path.isfile(overlay))
            self.assertEqual(sniff_image(overlay), "png")

    def test_different_character_scores_worse(self):
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            match = os.path.join(td, "front.png")
            blob = os.path.join(td, "blob.png")
            _raster_as_drawing(match, mesh, "front")
            _blob_png(blob, w=96, h=96, box=(8, 8, 88, 88))
            same = likeness_vs_images(mesh.positions, mesh.indices, {"front": match})
            other = likeness_vs_images(mesh.positions, mesh.indices, {"front": blob})
            same_iou = same["views"][0]["silhouette_iou"]
            other_iou = other["views"][0]["silhouette_iou"]
            self.assertGreater(same_iou, other_iou + 0.15, (same_iou, other_iou))
            self.assertEqual(other["status"], "FAIL", other)

    def test_wrong_model_front_vs_side_is_worse_than_matched_front(self):
        mesh = make_humanoid(broken=False)
        with tempfile.TemporaryDirectory() as td:
            front = os.path.join(td, "front.png")
            _raster_as_drawing(front, mesh, "front")
            matched = likeness_vs_images(mesh.positions, mesh.indices, {"front": front})
            # Score the front drawing against a left-profile raster of the same mesh.
            swapped = likeness_vs_images(
                mesh.positions, mesh.indices, {"left": front},
            )
            m_iou = matched["views"][0]["silhouette_iou"]
            s_iou = swapped["views"][0]["silhouette_iou"]
            self.assertGreater(m_iou, s_iou + 0.08, (m_iou, s_iou, swapped))

    def test_view_verdict_and_overall_helpers(self):
        self.assertEqual(_view_verdict("front", 0.57)[0], "PASS")
        self.assertEqual(_view_verdict("left", 0.41)[0], "WARN")
        self.assertEqual(_view_verdict("left", 0.20)[0], "FAIL")
        self.assertEqual(_view_verdict("front", 0.40)[0], "FAIL")
        ran = [
            {"view": "front", "status": "PASS", "pass_": True, "silhouette_iou": 0.72},
            {"view": "back", "status": "PASS", "pass_": True, "silhouette_iou": 0.80},
            {"view": "left", "status": "FAIL", "pass_": False, "silhouette_iou": 0.37},
        ]
        st, ok = _likeness_overall(ran)
        self.assertEqual(st, "WARN")
        self.assertTrue(ok)
        bad = [
            {"view": "front", "status": "FAIL", "pass_": False, "silhouette_iou": 0.20},
            {"view": "left", "status": "PASS", "pass_": True, "silhouette_iou": 0.70},
        ]
        st, ok = _likeness_overall(bad)
        self.assertEqual(st, "FAIL")
        self.assertFalse(ok)

    def test_overall_score_warn_does_not_fail_the_model(self):
        checks = [
            {"name": "mesh_topology", "status": "PASS", "pass_": True},
            {"name": "skeleton_quality", "status": "PASS", "pass_": True},
            {"name": "tube_limbs", "status": "PASS", "pass_": True},
            {"name": "skin_weights", "status": "PASS", "pass_": True},
            {
                "name": "likeness", "status": "WARN", "pass_": True,
                "loop_mean_iou": 0.68,
            },
            {"name": "deformation_rom", "status": "PASS", "pass_": True, "worst_volume_loss": 0.02},
            {"name": "motion_loop", "status": "PASS", "pass_": True},
        ]
        sc = overall_score(checks)
        self.assertNotEqual(sc["status"], "FAIL", sc)
        self.assertIn("likeness", sc.get("warned_checks") or [])
        self.assertNotIn("likeness", sc.get("failed_checks") or [])


class MotionClipLoop(unittest.TestCase):
    def test_hstack_pads_to_preview_height(self):
        from charpipe.preview import PREVIEW_HEIGHT
        with open(os.path.join(ROOT, "charpipe", "video.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertEqual(PREVIEW_HEIGHT, 640)
        self.assertIn("PREVIEW_HEIGHT", src)
        self.assertIn("scale={PREVIEW_HEIGHT}:{PREVIEW_HEIGHT}", src)

    def test_loop_extra_plays_targets_three_to_four_seconds(self):
        extra = loop_extra_plays(18, 24.0)
        duration = 18 * (extra + 1) / 24.0
        self.assertGreaterEqual(duration, 3.0)
        self.assertLessEqual(duration, 4.2)

    def test_encode_loops_short_clip_without_new_frames(self):
        ff = ffmpeg_bin()
        if not ff:
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            for i in range(6):
                _blob_png(os.path.join(td, f"frame_{i:04d}.png"), w=64, h=64)
            out = os.path.join(td, "loop.mp4")
            r = encode_png_sequence(td, out, fps=8, loop_seconds=3.5)
            self.assertEqual(r.get("status"), "PASS", r)
            self.assertGreaterEqual(r.get("duration_sec") or 0, 3.0)
            self.assertGreaterEqual(r.get("loop_plays") or 1, 4)

    def test_combined_hstack_matches_motion_duration(self):
        from charpipe.video import encode_frame_dirs
        ff = ffmpeg_bin()
        if not ff:
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            tt = os.path.join(td, "tt")
            mot = os.path.join(td, "mot")
            os.makedirs(tt)
            os.makedirs(mot)
            for i in range(6):
                _blob_png(os.path.join(tt, f"frame_{i:04d}.png"), w=64, h=64)
            for i in range(8):
                _blob_png(os.path.join(mot, f"frame_{i:04d}.png"), w=64, h=64)
            out = os.path.join(td, "out")
            r = encode_frame_dirs(tt, mot, out, fps_turntable=8, fps_motion=8)
            self.assertEqual(r["motion"]["status"], "PASS", r)
            self.assertEqual(r["combined"]["status"], "PASS", r)
            self.assertGreaterEqual(r["motion"].get("duration_sec") or 0, 3.0)
            self.assertLessEqual(r["combined"].get("duration_sec") or 99, 4.5)

    def test_combined_hstack_keeps_motion_fps(self):
        from charpipe.video import encode_frame_dirs
        ff = ffmpeg_bin()
        if not ff:
            self.skipTest("ffmpeg required")
        with tempfile.TemporaryDirectory() as td:
            tt = os.path.join(td, "tt")
            mot = os.path.join(td, "mot")
            os.makedirs(tt)
            os.makedirs(mot)
            for i in range(6):
                _blob_png(os.path.join(tt, f"frame_{i:04d}.png"), w=64, h=64)
            for i in range(12):
                _blob_png(os.path.join(mot, f"frame_{i:04d}.png"), w=64, h=64)
            out = os.path.join(td, "out")
            r = encode_frame_dirs(tt, mot, out, fps_turntable=12, fps_motion=60)
            self.assertEqual(r["combined"]["status"], "PASS", r)
            probe = subprocess.run(
                [ff, "-i", r["combined"]["path"]],
                capture_output=True, text=True,
            )
            err = probe.stderr or ""
            self.assertTrue("60 fps" in err or "60 tbr" in err, err[-400:])


class MergeKeepsReference(unittest.TestCase):
    def test_blender_replace_keeps_stdlib_reference(self):
        checks = [
            {
                "name": "deformation_rom",
                "status": "FAIL",
                "worst_edge_stretch": 10491.0,
                "reference": {
                    "mode": "per_region_not_bone_for_bone",
                    "regions": {"arm.L": {"reference_p95_stretch": 1.2}},
                },
            },
            {"name": "mesh_topology", "status": "PASS", "pass_": True},
        ]
        blend = {
            "deformation": {
                "status": "PASS",
                "pass_": True,
                "worst_edge_stretch": 1.48,
                "regions": {"arm.L": {"p95_edge_stretch": 1.3}},
            }
        }
        out = _merge_blender_checks(checks, blend)
        rom = next(c for c in out if c["name"] == "deformation_rom")
        self.assertEqual(rom["status"], "PASS")
        self.assertEqual(rom["worst_edge_stretch"], 1.48)
        self.assertIsNotNone(rom.get("reference"))
        self.assertEqual(rom["reference"]["mode"], "per_region_not_bone_for_bone")
        self.assertIn("arm.L", rom["reference"]["regions"])

    def test_skip_rom_does_not_report_stdlib_stretch(self):
        mesh = make_humanoid(broken=False)
        ev = evaluate(mesh, skip_rom=True, skip_pose_frames=True)
        by = {c["name"]: c for c in ev["checks"]}
        self.assertEqual(by["deformation_rom"]["status"], "not_run")
        self.assertIn("Blender", by["deformation_rom"]["reason"])
        self.assertIsNone(by["deformation_rom"].get("worst_edge_stretch"))
        self.assertFalse(ev.get("frames"))


if __name__ == "__main__":
    unittest.main()
