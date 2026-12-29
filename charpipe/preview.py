"""Human-facing motion/turntable preview: timing and a locked camera (stdlib).

Scoring still samples integer scene frames (see ``metric_sample_frames``).
This module only plans the preview clip: fps, subframe times, cyclic drop-last,
and a camera that does not refit every frame.
"""
from __future__ import annotations

import math

from .math3d import vec_cross, vec_dot, vec_len, vec_norm, vec_scale, vec_sub


PREVIEW_TARGET_FPS = 60.0
PREVIEW_MIN_FPS = 30.0
PREVIEW_HEIGHT = 640
PREVIEW_MAX_FRAMES = 180  # 3 s at 60 fps; long clips stay bounded
PREVIEW_PAD = 1.18
CYCLIC_REL_EPS = 1e-4
# Linear world color. Standard view transform encodes ~sRGB 172,173,176.
PREVIEW_BG = (0.407, 0.411, 0.419)
# Camera-space Workbench studio: same key/fill from every angle (not world-locked).
PREVIEW_STUDIO_WORLD_SPACE = False
PREVIEW_STUDIO_INTENSITY = 2.0
PREVIEW_STUDIO_EXPOSURE = 0.25
PREVIEW_STUDIO_ROTATE_Z = 0.0
PREVIEW_TURNTABLE_N = 36
PREVIEW_TURNTABLE_FPS = 30.0
METRIC_MAX_RENDERS = 36


def turntable_angles(n=PREVIEW_TURNTABLE_N):
    """Even yaw steps covering 360° without duplicating 0 at the end."""
    n = max(8, int(n))
    step = 360.0 / n
    return [i * step for i in range(n)]


def mean_vertex_dist(a, b) -> float:
    n = min(len(a or ()), len(b or ()))
    if n <= 0:
        return 0.0
    step = max(1, n // 900)
    acc = 0.0
    count = 0
    for i in range(0, n, step):
        acc += vec_len(vec_sub(a[i], b[i]))
        count += 1
    return acc / max(count, 1)


def is_cyclic_clip(first_pts, last_pts, height, *, rel_eps=CYCLIC_REL_EPS) -> bool:
    if not first_pts or not last_pts or len(first_pts) != len(last_pts):
        return False
    h = max(float(height or 0.0), 1e-6)
    return mean_vertex_dist(first_pts, last_pts) <= rel_eps * h


def metric_sample_frames(frame_start, frame_end, max_renders=METRIC_MAX_RENDERS):
    """Integer scene frames used for motion *scoring*. Do not use for preview.

    Every frame when the inclusive span is short; stride long clips and always
    include the last frame. Preview timing is ``preview_times``, not this.
    """
    fs, fe = int(frame_start), int(frame_end)
    if fe < fs:
        fs, fe = fe, fs
    n_span = max(0, fe - fs) + 1
    max_renders = max(1, int(max_renders))
    if n_span <= max_renders:
        return list(range(fs, fe + 1)), 1
    frame_step = max(1, math.ceil(n_span / max_renders))
    sample = list(range(fs, fe + 1, frame_step))
    if sample[-1] != fe:
        sample.append(fe)
    return sample, frame_step


def split_frame(t):
    """Blender ``frame_set(whole, subframe=sub)`` pair for a possibly fractional time."""
    t = float(t)
    whole = int(math.floor(t + 1e-12))
    sub = t - whole
    if sub < 0.0:
        sub = 0.0
    if sub >= 1.0 - 1e-12:
        whole += 1
        sub = 0.0
    return whole, sub


def preview_times(
    frame_start,
    frame_end,
    scene_fps,
    *,
    first_pts=None,
    last_pts=None,
    height=1.0,
    target_fps=PREVIEW_TARGET_FPS,
    max_frames=PREVIEW_MAX_FRAMES,
    cyclic=None,
):
    """Evenly spaced scene-frame times for a real-speed preview.

    Inclusive action range is ``[frame_start, frame_end]`` at ``scene_fps``.
    Cyclic clips (first pose matches last) sample ``[start, end)`` so a loop
    does not duplicate the pose. If scene fps is below ``target_fps``, times
    are fractional (Blender subframe sampling). Long clips cap at
    ``max_frames`` and drop toward 30 fps before thinning the whole span.
    """
    fs = float(frame_start)
    fe = float(frame_end)
    if fe < fs:
        fs, fe = fe, fs
    scene_fps = max(float(scene_fps or 0.0), 1e-6)
    target_fps = max(float(target_fps or PREVIEW_TARGET_FPS), 1.0)
    max_frames = max(4, int(max_frames))
    span = max(0.0, fe - fs)
    duration = span / scene_fps
    if cyclic is None:
        cyclic = is_cyclic_clip(first_pts, last_pts, height)
    cyclic = bool(cyclic)
    if duration <= 1e-8:
        return {
            "times": [fs],
            "fps": target_fps,
            "n": 1,
            "cyclic": cyclic,
            "duration_sec": 0.0,
            "exclusive_end": cyclic,
            "scene_fps": scene_fps,
        }
    n = int(round(duration * target_fps))
    if n > max_frames:
        n = int(round(duration * PREVIEW_MIN_FPS))
    if n > max_frames:
        n = max_frames
    n = max(4, n)
    if cyclic:
        # [fs, fe): last unique pose sits just before the matching first.
        times = [fs + (i * span) / n for i in range(n)]
    elif n == 1:
        times = [fs]
    else:
        times = [fs + (i * span) / (n - 1) for i in range(n)]
    encode_fps = n / duration
    return {
        "times": times,
        "fps": float(encode_fps),
        "n": n,
        "cyclic": cyclic,
        "duration_sec": duration,
        "exclusive_end": cyclic,
        "scene_fps": scene_fps,
    }


def centroid(pts):
    n = max(len(pts or ()), 1)
    return (
        sum(p[0] for p in pts) / n,
        sum(p[1] for p in pts) / n,
        sum(p[2] for p in pts) / n,
    )


def aabb_center_extent(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    zs = [p[2] for p in pts]
    mn = (min(xs), min(ys), min(zs))
    mx = (max(xs), max(ys), max(zs))
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
    extent = max(mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2], 0.05)
    return center, extent


def projected_span(pts, look, up, center):
    look = vec_norm(look)
    upv = vec_norm(up)
    right = vec_cross(look, upv)
    if vec_len(right) < 1e-8:
        right = (1.0, 0.0, 0.0)
    right = vec_norm(right)
    true_up = vec_norm(vec_cross(right, look))
    us, vs = [], []
    c = center
    for p in pts:
        r = vec_sub(p, c)
        us.append(vec_dot(r, right))
        vs.append(vec_dot(r, true_up))
    return max(max(us) - min(us), max(vs) - min(vs), 0.05)


def camera_plan(frames, look, up, *, in_place=True, pad=PREVIEW_PAD):
    """Locked ortho camera for a clip.

    In-place: freeze center + ortho_scale on the union of all frames (no
    per-frame refit). Traveling: follow each frame's centroid with a fixed
    ortho_scale equal to the max per-frame projected span.
    """
    if not frames:
        raise ValueError("camera_plan needs at least one frame")
    pad = float(pad)
    if in_place:
        all_pts = [p for fr in frames for p in fr]
        center, _ = aabb_center_extent(all_pts)
        scale = projected_span(all_pts, look, up, center) * pad
        return {
            "follow": False,
            "center": center,
            "ortho_scale": scale,
        }
    scales = []
    for fr in frames:
        c = centroid(fr)
        scales.append(projected_span(fr, look, up, c))
    return {
        "follow": True,
        "center": None,
        "ortho_scale": max(scales) * pad,
    }


def follow_center(pts):
    """Grounded follow target: AABB center (stable vs a few swinging verts)."""
    center, _ = aabb_center_extent(pts)
    return center
