"""Clip quality that does not depend on sample count, fps, or model scale.

Used by Blender analyze (live) and unit tests (synthetic clips). No Blender import.
"""

from __future__ import annotations

import math


def _vlen(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _median(vals):
    if not vals:
        return 0.0
    s = sorted(vals)
    n = len(s)
    if n % 2:
        return float(s[n // 2])
    return 0.5 * (s[n // 2 - 1] + s[n // 2])


def _percentile(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (p / 100.0)
    i = int(k)
    if i + 1 >= len(s):
        return float(s[-1])
    f = k - i
    return float(s[i]) * (1.0 - f) + float(s[i + 1]) * f


def _axis_comp(p, axis):
    return p[0] * axis[0] + p[1] * axis[1] + p[2] * axis[2]


def _foot_xz(frame, up, side, forward, height):
    """Centroid of the lowest verts, in the ground plane (forward/side)."""
    ups = [_axis_comp(p, up) for p in frame]
    lo = min(ups)
    band = height * 0.05
    pts = [p for p, u in zip(frame, ups) if u <= lo + band]
    if len(pts) < 3:
        pts = frame
    fx = sum(_axis_comp(p, forward) for p in pts) / len(pts)
    sx = sum(_axis_comp(p, side) for p in pts) / len(pts)
    return (fx, sx)


def score_clip(frames, *, height, dt_sec, up=(0.0, 1.0, 0.0), side=(1.0, 0.0, 0.0),
               forward=(0.0, 0.0, 1.0), fps=30.0) -> dict:
    """Judge an in-place or traveling clip.

    `frames` is a list of vertex position sequences (same count each).
    Speeds are in **body-heights per second**, so 12 samples of a 30 fps run
    and a dense 30 fps dump of the same clip score the same way.

    In-place locomotion: feet travelling backward through stance is expected
    (treadmill). We subtract each foot-cluster's mean ground-plane velocity
    and only fail leftover pops.
    """
    if not frames or len(frames) < 4:
        return {
            "status": "not_run",
            "pass_": None,
            "reason": "Need at least 4 animation frames.",
        }
    n = len(frames[0])
    if any(len(f) != n for f in frames):
        return {
            "status": "not_run",
            "pass_": None,
            "reason": "Frame vertex counts differ.",
        }
    height = max(float(height) or 1.0, 1e-3)
    dt = max(float(dt_sec) or 1.0 / 30.0, 1e-4)
    step = max(1, n // 900)

    # Per-interval peak vertex speed (heights / second).
    speeds = []
    for a, b in zip(frames, frames[1:]):
        dmax = 0.0
        for i in range(0, n, step):
            d = _vlen(b[i], a[i])
            if d > dmax:
                dmax = d
        speeds.append(dmax / (dt * height))
    max_speed = max(speeds) if speeds else 0.0
    med_speed = _median(speeds)
    # Outlier vs the rest of the clip (a teleport), not vs a slow median of a run.
    if speeds:
        peak = max(speeds)
        others = [s for s in speeds if s < peak - 1e-12] or speeds[:-1] or speeds
        typical_peak = max(_percentile(others, 90), med_speed, 0.25)
    else:
        typical_peak = 0.25
    # Outlier vs the rest of the clip, plus a hard cap (teleport every frame).
    snap_fail = (max_speed > 6.0 and max_speed > 4.5 * typical_peak) or max_speed > 14.0

    first, last = frames[0], frames[-1]
    gap = sum(_vlen(last[i], first[i]) for i in range(0, n, step)) / max(1, len(range(0, n, step)))
    gap_h = gap / height

    def root_xz(fr):
        # Torso centroid, not AABB (swinging feet pull the bbox on a treadmill).
        ups = [_axis_comp(p, up) for p in fr]
        hi, lo = max(ups), min(ups)
        cut = lo + 0.55 * (hi - lo)
        pts = [p for p, u in zip(fr, ups) if u >= cut] or fr
        sx = sum(_axis_comp(p, side) for p in pts) / len(pts)
        fx = sum(_axis_comp(p, forward) for p in pts) / len(pts)
        return (sx, fx)

    roots = [root_xz(f) for f in frames]
    root_travel = max(math.hypot(r[0] - roots[0][0], r[1] - roots[0][1]) for r in roots)
    in_place = root_travel < 0.08 * height

    # Raw foot travel (for the report) — NOT used as a fail on in-place clips.
    f0 = _foot_xz(first, up, side, forward, height)
    raw_slides = [
        math.hypot(
            _foot_xz(f, up, side, forward, height)[0] - f0[0],
            _foot_xz(f, up, side, forward, height)[1] - f0[1],
        )
        for f in frames
    ]
    foot_travel = max(raw_slides) if raw_slides else 0.0

    foot_pop = 0.0
    foot_paths = [_foot_xz(f, up, side, forward, height) for f in frames]
    if len(foot_paths) >= 2:
        vels = [
            ((foot_paths[i + 1][0] - foot_paths[i][0]) / dt,
             (foot_paths[i + 1][1] - foot_paths[i][1]) / dt)
            for i in range(len(foot_paths) - 1)
        ]
        mean_v = (sum(v[0] for v in vels) / len(vels), sum(v[1] for v in vels) / len(vels))
        residuals = [
            math.hypot(v[0] - mean_v[0], v[1] - mean_v[1]) / max(height, 1e-6)
            for v in vels
        ]
        foot_pop = max(residuals) if residuals else 0.0
        med_pop = _median(residuals)
        typical_pop = max(_percentile(residuals, 90) if residuals else 0.0, med_pop, 0.4)
        # In-place: only a leftover pop (not the treadmill) fails.
        # Traveling: world-space foot travel much larger than root is skating.
        if in_place:
            slide_fail = foot_pop > 8.0 and foot_pop > 5.0 * typical_pop
        else:
            slide_fail = foot_travel > 0.35 * height and foot_travel > 2.5 * max(root_travel, 1e-4)
    else:
        slide_fail = False

    loop_warn = in_place and gap_h > 0.08
    if snap_fail:
        status, reason = "FAIL", "snapping between frames"
    elif slide_fail:
        status, reason = "FAIL", "foot sliding on in-place clip" if in_place else "foot skating vs root travel"
    elif loop_warn:
        status, reason = "WARN", "clip does not return to start (may not be a cycle)"
    else:
        status, reason = "PASS", None

    return {
        "status": status,
        "pass_": status != "FAIL",
        "severity": "warning" if status == "WARN" else None,
        "n_frames": len(frames),
        "dt_sec": round(dt, 5),
        "fps": round(float(fps), 3),
        "loop_gap": round(gap, 5),
        "foot_slide": round(foot_travel, 5),
        "foot_pop": round(foot_pop, 5),
        "max_frame_snap": round(max_speed * dt * height, 5),
        "max_speed_heights_per_sec": round(max_speed, 4),
        "median_speed_heights_per_sec": round(med_speed, 4),
        "root_travel": round(root_travel, 5),
        "in_place": in_place,
        "reason": reason,
    }
