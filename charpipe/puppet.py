"""Ingest existing 2.5D pose packs and a modest image-to-layered-puppet.

Does not claim Live2D Cubism rigging. Pose packs are PNG + manifest.json.
"""

from __future__ import annotations

import json
import os
import shutil

from .pngutil import read_png, write_rgba


MOUTH = ("closed", "half", "open", "blink")


def ingest_pose_pack(src_dir, dest_dir) -> dict:
    """Accept a folder with manifest.json (or infer poses from filenames)."""
    src_dir = os.path.abspath(os.path.expanduser(src_dir))
    dest_dir = os.path.abspath(os.path.expanduser(dest_dir))
    os.makedirs(dest_dir, exist_ok=True)
    man_path = os.path.join(src_dir, "manifest.json")
    if os.path.isfile(man_path):
        man = json.loads(open(man_path, encoding="utf-8").read())
        # Copy referenced files only; do not assume private character names matter.
        copied = {"poses": {}}
        poses = man.get("poses") or man
        if isinstance(poses, dict):
            for pose_name, spec in poses.items():
                if pose_name in ("head", "anchors", "version"):
                    continue
                copied["poses"][pose_name] = {}
                if isinstance(spec, dict):
                    for k, v in spec.items():
                        if isinstance(v, str) and os.path.isfile(os.path.join(src_dir, v)):
                            dest = os.path.join(dest_dir, os.path.basename(v))
                            shutil.copy2(os.path.join(src_dir, v), dest)
                            copied["poses"][pose_name][k] = os.path.basename(v)
                        elif isinstance(v, dict):
                            copied["poses"][pose_name][k] = v
                elif isinstance(spec, str) and os.path.isfile(os.path.join(src_dir, spec)):
                    dest = os.path.join(dest_dir, os.path.basename(spec))
                    shutil.copy2(os.path.join(src_dir, spec), dest)
                    copied["poses"][pose_name]["file"] = os.path.basename(spec)
        copied["source_kind"] = "manifest"
        copied["head"] = man.get("head") or man.get("anchors") or {}
        out_man = os.path.join(dest_dir, "manifest.json")
        with open(out_man, "w", encoding="utf-8") as f:
            json.dump(copied, f, indent=2)
        return copied

    # Infer: files named pose_closed.png etc.
    poses = {}
    for fn in os.listdir(src_dir):
        low = fn.lower()
        if not low.endswith((".png", ".jpg", ".jpeg", ".webp")):
            continue
        shutil.copy2(os.path.join(src_dir, fn), os.path.join(dest_dir, fn))
        stem = os.path.splitext(fn)[0]
        pose = "front"
        mouth = "closed"
        for m in MOUTH:
            if m in stem.lower():
                mouth = m
                pose = stem.lower().replace(m, "").strip("_-") or "front"
                break
        poses.setdefault(pose, {})[mouth] = fn
    man = {"source_kind": "inferred", "poses": poses, "head": {}}
    with open(os.path.join(dest_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=2)
    return man


def image_to_puppet(image_path, dest_dir) -> dict:
    """Modest layered 2.5D: alpha matte, head/body split, painted mouth + blink variants.

    Not Live2D. Output is a pose pack with one pose (`front`) and closed/half/open/blink.
    """
    image_path = os.path.abspath(os.path.expanduser(image_path))
    dest_dir = os.path.abspath(os.path.expanduser(dest_dir))
    os.makedirs(dest_dir, exist_ok=True)
    png = read_png(image_path)
    w, h, px = png["width"], png["height"], bytearray(png["pixels"])

    # Alpha matte: knock out near-white / near-black uniform borders.
    def luma(i):
        return (px[i] * 3 + px[i + 1] * 6 + px[i + 2]) // 10

    # flood from edges if opaque white/black
    from collections import deque
    n = w * h
    bg = bytearray(n)
    q = deque()
    def push(x, y):
        if 0 <= x < w and 0 <= y < h and not bg[y * w + x]:
            i = (y * w + x) * 4
            a = px[i + 3]
            L = luma(i)
            if a < 20 or L > 245 or L < 8:
                bg[y * w + x] = 1
                q.append((x, y))
    for x in range(w):
        push(x, 0)
        push(x, h - 1)
    for y in range(h):
        push(0, y)
        push(w - 1, y)
    while q:
        x, y = q.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and not bg[ny * w + nx]:
                i = (ny * w + nx) * 4
                L = luma(i)
                if abs(L - 250) < 20 or abs(L) < 12:
                    bg[ny * w + nx] = 1
                    q.append((nx, ny))
    for i in range(n):
        if bg[i]:
            px[i * 4 + 3] = 0

    ys = [y for y in range(h) for x in range(w) if px[(y * w + x) * 4 + 3] > 20]
    xs = [x for y in range(h) for x in range(w) if px[(y * w + x) * 4 + 3] > 20]
    if not ys:
        raise RuntimeError("Could not find a foreground in the image (matte emptied it).")
    y0, y1 = min(ys), max(ys)
    x0, x1 = min(xs), max(xs)
    body_h = y1 - y0 + 1
    head_cut = y0 + int(body_h * 0.38)
    cx = (x0 + x1) / 2.0
    hw = (x1 - x0) / 2.0
    mouth_cy = y0 + int(body_h * 0.28)
    mouth_cx = int(cx)

    def clone():
        return bytearray(px)

    def draw_mouth(buf, openness):
        # openness 0..1: dark ellipse over estimated mouth
        rx, ry = max(6, int(hw * 0.16)), max(3, int(body_h * 0.03 * (0.4 + openness * 1.6)))
        for y in range(mouth_cy - ry, mouth_cy + ry + 1):
            for x in range(mouth_cx - rx, mouth_cx + rx + 1):
                if 0 <= x < w and 0 <= y < h:
                    nx = (x - mouth_cx) / rx
                    ny = (y - mouth_cy) / ry
                    if nx * nx + ny * ny <= 1.0:
                        i = (y * w + x) * 4
                        if buf[i + 3] > 20:
                            shade = int(40 + 30 * (1 - openness))
                            buf[i] = shade
                            buf[i + 1] = shade // 2
                            buf[i + 2] = shade // 2

    def draw_blink(buf):
        eye_y = y0 + int(body_h * 0.16)
        for x in range(int(cx - hw * 0.28), int(cx + hw * 0.28)):
            for y in range(eye_y - 2, eye_y + 3):
                if 0 <= x < w and 0 <= y < h:
                    i = (y * w + x) * 4
                    if buf[i + 3] > 20:
                        buf[i:i+3] = bytes((30, 30, 40))

    files = {}
    for name, fn in (("closed", 0.05), ("half", 0.45), ("open", 0.9)):
        b = clone()
        draw_mouth(b, fn)
        dest = os.path.join(dest_dir, f"front_{name}.png")
        write_rgba(dest, w, h, bytes(b))
        files[name] = os.path.basename(dest)
    b = clone()
    draw_blink(b)
    dest = os.path.join(dest_dir, "front_blink.png")
    write_rgba(dest, w, h, bytes(b))
    files["blink"] = os.path.basename(dest)

    # layers (body vs head crops) for a 2.5D stack
    def crop_layer(y_start, y_end, fname):
        hh = y_end - y_start
        out = bytearray(w * hh * 4)
        for y in range(hh):
            src = ((y_start + y) * w) * 4
            out[y * w * 4 : (y + 1) * w * 4] = px[src : src + w * 4]
        write_rgba(os.path.join(dest_dir, fname), w, hh, bytes(out))
        return fname

    layers = {
        "head": crop_layer(y0, min(h, head_cut + 8), "layer_head.png"),
        "body": crop_layer(max(0, head_cut - 8), y1 + 1, "layer_body.png"),
    }
    man = {
        "source_kind": "built_in_2p5d",
        "not": "Live2D Cubism. Mouth/blink are painted overlays; poses crossfade, they do not tween.",
        "head": {"top": y0, "cx": cx, "hw": hw, "mouth": {"x": mouth_cx, "y": mouth_cy}},
        "layers": layers,
        "poses": {"front": files},
    }
    with open(os.path.join(dest_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=2)
    return man
