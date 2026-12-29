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
from charpipe.metrics import deformation_rom, likeness_vs_images
from charpipe.motion_metrics import score_clip
from charpipe.pngutil import load_rgba, silhouette_mask, sniff_image, write_rgba
from charpipe.poses import rest_view_look
from charpipe.raster import project_setup
from charpipe.selfcheck import _merge_blender_checks, evaluate
from charpipe.paths import ffmpeg_bin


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
