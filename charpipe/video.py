"""ffmpeg turntable / ROM motion video from software-raster frames."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from .paths import ffmpeg_bin
from .raster import raster_mesh, save_rgba


def encode_png_sequence(frames_dir, out_mp4, fps=12) -> dict:
    ff = ffmpeg_bin()
    if not ff:
        return {"status": "not_run", "reason": "ffmpeg not found (install Homebrew ffmpeg on macOS)."}
    pattern = os.path.join(str(frames_dir), "frame_%04d.png")
    cmd = [
        ff, "-y", "-framerate", str(fps), "-i", pattern,
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
        str(out_mp4),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return {"status": "not_run", "reason": f"ffmpeg failed: {(r.stderr or r.stdout)[-400:]}"}
    return {"status": "PASS", "path": str(out_mp4), "fps": fps}


def encode_frame_dirs(tt_dir, mot_dir, out_dir, *, fps=8, fps_turntable=None, fps_motion=None) -> dict:
    """Encode already-rendered PNG sequences (Blender Workbench frames).

    Motion uses the clip's scene fps (real speed). Turntable stays a short orbit.
    """
    os.makedirs(out_dir, exist_ok=True)
    tt_fps = fps_turntable if fps_turntable is not None else max(6, fps)
    mot_fps = fps_motion if fps_motion is not None else fps
    tt = {"status": "not_run", "reason": "no turntable frames"}
    mot = {"status": "not_run", "reason": "no motion frames"}
    if tt_dir and os.path.isdir(tt_dir) and any(n.endswith(".png") for n in os.listdir(tt_dir)):
        tt = encode_png_sequence(tt_dir, os.path.join(out_dir, "turntable.mp4"), fps=tt_fps)
    if mot_dir and os.path.isdir(mot_dir) and any(n.endswith(".png") for n in os.listdir(mot_dir)):
        mot = encode_png_sequence(mot_dir, os.path.join(out_dir, "motion.mp4"), fps=mot_fps)
    combined = {"status": "not_run", "reason": "need both clips"}
    ff = ffmpeg_bin()
    if tt.get("path") and mot.get("path") and ff:
        out = os.path.join(out_dir, "turntable_motion.mp4")
        r = subprocess.run(
            [ff, "-y", "-i", tt["path"], "-i", mot["path"],
             "-filter_complex",
             "[0:v]scale=512:512:force_original_aspect_ratio=decrease,"
             "pad=512:512:(ow-iw)/2:(oh-ih)/2[a];"
             "[1:v]scale=512:512:force_original_aspect_ratio=decrease,"
             "pad=512:512:(ow-iw)/2:(oh-ih)/2[b];"
             "[a][b]hstack=inputs=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", out],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            combined = {"status": "PASS", "path": out}
        else:
            combined = {"status": "not_run", "reason": (r.stderr or "")[-300:]}
    return {"turntable": tt, "motion": mot, "combined": combined}


def turntable_and_motion(mesh, posed_sequence, out_dir, *, size=256, fps=10) -> dict:
    """posed_sequence: list of positions (rest orbit + ROM). Writes turntable.mp4 and motion.mp4 if possible."""
    os.makedirs(out_dir, exist_ok=True)
    views = ("front", "three_quarter", "left", "back", "right")
    tt_dir = os.path.join(out_dir, "turntable_frames")
    os.makedirs(tt_dir, exist_ok=True)
    rest = posed_sequence[0] if posed_sequence else mesh.positions
    for i, view in enumerate(views):
        rast = raster_mesh(rest, mesh.indices, view=view, size=size)
        save_rgba(os.path.join(tt_dir, f"frame_{i:04d}.png"), rast["rgba"], size)
    # ping-pong for a short loop
    n = len(views)
    for j, view in enumerate(reversed(views[1:-1])):
        rast = raster_mesh(rest, mesh.indices, view=view, size=size)
        save_rgba(os.path.join(tt_dir, f"frame_{n + j:04d}.png"), rast["rgba"], size)

    mot_dir = os.path.join(out_dir, "motion_frames")
    os.makedirs(mot_dir, exist_ok=True)
    for i, pos in enumerate(posed_sequence or [rest]):
        rast = raster_mesh(pos, mesh.indices, view="front", size=size)
        save_rgba(os.path.join(mot_dir, f"frame_{i:04d}.png"), rast["rgba"], size)

    tt = encode_png_sequence(tt_dir, os.path.join(out_dir, "turntable.mp4"), fps=max(6, fps))
    mot = encode_png_sequence(mot_dir, os.path.join(out_dir, "motion.mp4"), fps=fps)
    combined = {"status": "not_run", "reason": "need both clips"}
    ff = ffmpeg_bin()
    if tt.get("path") and mot.get("path") and ff:
        out = os.path.join(out_dir, "turntable_motion.mp4")
        r = subprocess.run(
            [ff, "-y", "-i", tt["path"], "-i", mot["path"],
             "-filter_complex",
             "[0:v]scale=512:512:force_original_aspect_ratio=decrease,"
             "pad=512:512:(ow-iw)/2:(oh-ih)/2[a];"
             "[1:v]scale=512:512:force_original_aspect_ratio=decrease,"
             "pad=512:512:(ow-iw)/2:(oh-ih)/2[b];"
             "[a][b]hstack=inputs=2",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", out],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            combined = {"status": "PASS", "path": out}
        else:
            combined = {"status": "not_run", "reason": (r.stderr or "")[-300:]}
    return {"turntable": tt, "motion": mot, "combined": combined}
