"""Diagnostic contact sheet: only real views, real before/after, readable labels."""

from __future__ import annotations

import os

from .pngutil import blit, label_bar, write_rgba
from .raster import diff_heatmap, raster_mesh


PANEL = 256
LABEL_H = 22
GAP = 8
COLS = 4


def _panel_canvas(rows):
    w = COLS * PANEL + (COLS + 1) * GAP
    h = rows * (PANEL + LABEL_H) + (rows + 1) * GAP
    px = bytearray(bytes((22, 26, 34, 255)) * (w * h))
    return px, w, h


def _place(dst, dw, dh, rgba, col, row, title):
    x = GAP + col * (PANEL + GAP)
    y = GAP + row * (PANEL + LABEL_H + GAP)
    bar = label_bar(PANEL, LABEL_H, title=title)
    blit(dst, dw, dh, bar, PANEL, LABEL_H, x, y)
    blit(dst, dw, dh, rgba, PANEL, PANEL, x, y + LABEL_H)


def _score_panel(checks, size=PANEL):
    """Simple status bars. Green PASS, red FAIL, grey not_run."""
    px = bytearray(bytes((18, 22, 30, 255)) * (size * size))
    rows = list(checks or [])[:10]
    if not rows:
        return bytes(px)
    pad = 12
    row_h = max(16, (size - 2 * pad) // max(1, len(rows)))
    for i, c in enumerate(rows):
        y0 = pad + i * row_h
        st = c.get("status") or "not_run"
        if st == "PASS":
            col = (46, 160, 90, 255)
        elif st == "FAIL":
            col = (200, 60, 70, 255)
        elif st == "WARN":
            col = (196, 150, 40, 255)
        elif st == "not_applicable":
            col = (70, 78, 92, 255)
        else:
            col = (80, 86, 96, 255)
        bar_w = size - 2 * pad
        for y in range(y0, min(size - pad, y0 + row_h - 4)):
            for x in range(pad, pad + bar_w):
                di = (y * size + x) * 4
                px[di : di + 4] = bytes(col)
        name = (c.get("name") or "")[:18].replace("_", " ").upper()
        bar = label_bar(bar_w, 11, title=f"{name} {st}", bg=(0, 0, 0, 0), text_color=(245, 245, 248, 255))
        blit(px, size, size, bar, bar_w, 11, pad, y0 + 2)
    return bytes(px)


def _silhouette(mask, size):
    hidden = bytearray(size * size * 4)
    for i, m in enumerate(mask):
        v = 255 if m else 0
        hidden[i * 4 : i * 4 + 4] = bytes((v, v, v, 255))
    return bytes(hidden)


def _rast(positions, indices, view, size, mesh=None, shade=True):
    uvs = getattr(mesh, "uvs", None) if mesh is not None else None
    tex = None
    if mesh is not None:
        tex = (mesh.extras or {}).get("preview_texture")
    return raster_mesh(
        positions, indices, view=view, size=size, shade=shade,
        uvs=uvs, texture=tex,
    )


def build_sheet(
    mesh,
    posed_by_name,
    *,
    ref_rasters=None,
    before_rasters=None,
    checks=None,
    out_path=None,
    size=PANEL,
):
    """posed_by_name: {label: positions}.

    Panels that exist:
      rest front / 3-4 / left / back (shaded, textured when a PNG is embedded)
      elbow / knee / twist / silhouette
      before / after / compare (only when a real before raster exists)
      scores
    """
    indices = mesh.indices
    rest = posed_by_name.get("rest") or posed_by_name.get("bind")
    if rest is None:
        rest = mesh.positions

    views = ("front", "three_quarter", "left", "back")
    rest_r = {v: _rast(rest, indices, v, size, mesh) for v in views}

    def pose_r(key, fallback_view="front"):
        pos = posed_by_name.get(key)
        if pos is None:
            return None
        return _rast(pos, indices, fallback_view, size, mesh)

    elbow_r = pose_r("l_elbow_90")
    knee_r = pose_r("l_knee_90")
    twist_r = pose_r("l_forearm_twist")

    tex_kind = (mesh.extras or {}).get("texture_kind") or "none"
    front_label = "FRONT TEX" if rest_r["front"].get("textured") else "FRONT SHADED"
    tq_label = "3/4 SHADED"
    if tex_kind == "present_but_not_png":
        front_label = "FRONT SHADED NO PNG"

    panels = [
        (rest_r["front"]["rgba"], front_label),
        (rest_r["three_quarter"]["rgba"], tq_label),
        (rest_r["left"]["rgba"], "LEFT"),
        (rest_r["back"]["rgba"], "BACK"),
    ]
    if elbow_r:
        panels.append((elbow_r["rgba"], "ELBOW 90"))
    if knee_r:
        panels.append((knee_r["rgba"], "KNEE 90"))
    if twist_r:
        panels.append((twist_r["rgba"], "TWIST"))
    panels.append((_silhouette(rest_r["front"]["mask"], size), "SILHOUETTE"))

    before = after = compare = None
    if before_rasters and "front" in before_rasters:
        before = before_rasters["front"]
        after = rest_r["front"]
        compare = diff_heatmap(before["mask"], after["mask"], size)
        panels.append((before["rgba"], "BEFORE"))
        panels.append((after["rgba"], "AFTER"))
        panels.append((compare, "COMPARE"))
    elif ref_rasters and "front" in ref_rasters:
        compare = diff_heatmap(ref_rasters["front"]["mask"], rest_r["front"]["mask"], size)
        panels.append((compare, "VS REF"))

    if checks:
        panels.append((_score_panel(checks, size), "SCORES"))

    rows = (len(panels) + COLS - 1) // COLS
    px, w, h = _panel_canvas(rows)
    for i, (rgba, title) in enumerate(panels):
        _place(px, w, h, rgba, i % COLS, i // COLS, title)

    if out_path:
        write_rgba(out_path, w, h, bytes(px))
    return {
        "width": w,
        "height": h,
        "pixels": bytes(px),
        "rest_rasters": rest_r,
        "panels": [t for _r, t in panels],
        "textured": bool(rest_r["front"].get("textured")),
    }


def _png_panel(path, size=PANEL):
    from .pngutil import letterbox, load_rgba

    png = letterbox(load_rgba(path), size, size)
    return png["pixels"]


def _silhouette_panel(path, size=PANEL):
    """White figure on black from a Blender silhouette (alpha or flood-fill)."""
    from .pngutil import letterbox_mask, load_rgba, silhouette_mask

    raw = load_rgba(path)
    mask = letterbox_mask(
        silhouette_mask(raw), raw["width"], raw["height"], size, size,
    )
    return _silhouette(mask, size)


def build_sheet_from_blender(blend_result, checks, out_path, *, size=PANEL):
    """Compose a sheet from Blender Workbench PNGs (textures, grey form, heatmaps)."""
    panels_map = blend_result.get("panels") or {}
    order = [
        ("rest_front_tex", "FRONT TEX"),
        ("rest_front_grey", "FRONT GREY"),
        ("rest_three_quarter", "3/4 TEX"),
        ("rest_left", "LEFT"),
        ("rest_back", "BACK"),
        ("l_elbow_90", "ELBOW 90"),
        ("l_knee_90", "KNEE 90"),
        ("l_forearm_twist", "TWIST"),
        ("l_elbow_90_heatmap", "ELBOW HEAT"),
        ("l_knee_90_heatmap", "KNEE HEAT"),
        ("rest_silhouette", "SILHOUETTE"),  # special-cased below
        ("l_shoulder_up", "SHOULDER UP"),
        ("l_hip_flex", "HIP FLEX"),
    ]
    panels = []
    for key, title in order:
        path = panels_map.get(key)
        if path and os.path.isfile(path):
            try:
                if key == "rest_silhouette":
                    panels.append((_silhouette_panel(path, size), title))
                else:
                    panels.append((_png_panel(path, size), title))
            except Exception:
                continue
    if checks:
        panels.append((_score_panel(checks, size), "SCORES"))
    if not panels:
        return {"width": 0, "height": 0, "pixels": b"", "panels": []}
    rows = (len(panels) + COLS - 1) // COLS
    px, w, h = _panel_canvas(rows)
    for i, (rgba, title) in enumerate(panels):
        _place(px, w, h, rgba, i % COLS, i // COLS, title)
    if out_path:
        write_rgba(out_path, w, h, bytes(px))
    return {
        "width": w,
        "height": h,
        "pixels": bytes(px),
        "panels": [t for _r, t in panels],
        "textured": True,
        "renderer": "blender_workbench",
    }
