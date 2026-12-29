"""ffmpeg turntable / ROM motion video from software-raster frames."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from .paths import ffmpeg_bin
from .preview import PREVIEW_HEIGHT
from .raster import raster_mesh, save_rgba


def _count_seq_frames(frames_dir) -> int:
    try:
        names = os.listdir(str(frames_dir))
    except OSError:
        return 0
    return sum(1 for n in names if n.startswith("frame_") and n.endswith(".png"))


def loop_extra_plays(n_frames, fps, *, target=3.5, lo=3.0, hi=4.2) -> int:
    """How many extra full plays so duration lands near 3–4 s at real fps."""
    duration = n_frames / max(1e-6, float(fps))
    if duration <= 0 or duration >= lo:
        return 0
    extra = max(0, int(round(target / duration)) - 1)
    def dur(e):
        return (e + 1) * duration
    while dur(extra) < lo:
        extra += 1
    while extra > 0 and dur(extra) > hi:
        extra -= 1
    return extra


def encode_png_sequence(frames_dir, out_mp4, fps=12, *, loop_seconds=None) -> dict:
    ff = ffmpeg_bin()
    if not ff:
        return {"status": "not_run", "reason": "ffmpeg not found (install Homebrew ffmpeg on macOS)."}
    pattern = os.path.join(str(frames_dir), "frame_%04d.png")
    n = _count_seq_frames(frames_dir)
    extra = 0
    if loop_seconds and n >= 2:
        extra = loop_extra_plays(n, fps, target=float(loop_seconds))
    vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    if extra:
        vf = f"loop=loop={extra}:size={n}:start=0," + vf
    cmd = [
        ff, "-y", "-framerate", str(fps), "-i", pattern,
        "-vf", vf,
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
        str(out_mp4),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return {"status": "not_run", "reason": f"ffmpeg failed: {(r.stderr or r.stdout)[-400:]}"}
    plays = extra + 1
    duration = (n * plays) / max(1e-6, float(fps))
    return {
        "status": "PASS",
        "path": str(out_mp4),
        "fps": fps,
        "n_frames": n,
        "loop_plays": plays,
        "duration_sec": round(duration, 3),
    }


def _hstack_clips(ff, tt, mot, out) -> dict:
    """Side-by-side turntable | motion. Loop the short orbit a finite times to match motion.

    Never use stream_loop -1: ffmpeg then ignores -shortest and encodes forever.
    """
    mot_dur = float(mot.get("duration_sec") or 0)
    tt_dur = float(tt.get("duration_sec") or 0)
    extra_tt = 0
    if mot_dur > 0 and tt_dur > 0 and tt_dur < mot_dur - 0.05:
        extra_tt = max(0, int((mot_dur + 0.05) / tt_dur) - 1)
    cmd = [ff, "-y"]
    if extra_tt:
        cmd += ["-stream_loop", str(extra_tt)]
    cmd += [
        "-i", tt["path"], "-i", mot["path"],
        "-filter_complex",
        f"[0:v]scale={PREVIEW_HEIGHT}:{PREVIEW_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={PREVIEW_HEIGHT}:{PREVIEW_HEIGHT}:(ow-iw)/2:(oh-ih)/2[a];"
        f"[1:v]scale={PREVIEW_HEIGHT}:{PREVIEW_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={PREVIEW_HEIGHT}:{PREVIEW_HEIGHT}:(ow-iw)/2:(oh-ih)/2[b];"
        "[a][b]hstack=inputs=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20",
        "-shortest",
    ]
    mot_fps = mot.get("fps")
    if mot_fps:
        cmd += ["-r", str(mot_fps)]
    if mot_dur > 0:
        cmd += ["-t", f"{mot_dur:.3f}"]
    cmd.append(out)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        return {"status": "PASS", "path": out, "duration_sec": mot_dur or None}
    return {"status": "not_run", "reason": (r.stderr or "")[-300:]}


def encode_frame_dirs(tt_dir, mot_dir, out_dir, *, fps=8, fps_turntable=None, fps_motion=None,
                      motion_loop_seconds=3.5) -> dict:
    """Encode already-rendered PNG sequences (Blender Workbench frames).

    Motion uses the clip's scene fps (real speed) and is looped to ~3–4 s
    without re-rendering. Turntable stays a short orbit (looped in the
    combined clip so both sides last as long as motion).
    """
    os.makedirs(out_dir, exist_ok=True)
    tt_fps = fps_turntable if fps_turntable is not None else max(6, fps)
    mot_fps = fps_motion if fps_motion is not None else fps
    tt = {"status": "not_run", "reason": "no turntable frames"}
    mot = {"status": "not_run", "reason": "no motion frames"}
    if tt_dir and os.path.isdir(tt_dir) and any(n.endswith(".png") for n in os.listdir(tt_dir)):
        tt = encode_png_sequence(tt_dir, os.path.join(out_dir, "turntable.mp4"), fps=tt_fps)
    if mot_dir and os.path.isdir(mot_dir) and any(n.endswith(".png") for n in os.listdir(mot_dir)):
        mot = encode_png_sequence(
            mot_dir, os.path.join(out_dir, "motion.mp4"), fps=mot_fps,
            loop_seconds=motion_loop_seconds,
        )
    combined = {"status": "not_run", "reason": "need both clips"}
    ff = ffmpeg_bin()
    if tt.get("path") and mot.get("path") and ff:
        combined = _hstack_clips(ff, tt, mot, os.path.join(out_dir, "turntable_motion.mp4"))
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
    mot = encode_png_sequence(
        mot_dir, os.path.join(out_dir, "motion.mp4"), fps=fps, loop_seconds=3.5,
    )
    combined = {"status": "not_run", "reason": "need both clips"}
    ff = ffmpeg_bin()
    if tt.get("path") and mot.get("path") and ff:
        combined = _hstack_clips(ff, tt, mot, os.path.join(out_dir, "turntable_motion.mp4"))
    return {"turntable": tt, "motion": mot, "combined": combined}
