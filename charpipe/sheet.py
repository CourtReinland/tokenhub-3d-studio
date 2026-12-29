"""One combined diagnostic contact sheet (inspiration: OpenCV-style self-check panels)."""

from __future__ import annotations

from .pngutil import blit, label_bar, write_rgba
from .raster import depth_heatmap, diff_heatmap, raster_mesh, save_rgba


PANEL = 256
LABEL_H = 22
GAP = 8
COLS = 4
ROWS = 3


def _panel_canvas():
    w = COLS * PANEL + (COLS + 1) * GAP
    h = ROWS * (PANEL + LABEL_H) + (ROWS + 1) * GAP
    px = bytearray(bytes((22, 26, 34, 255)) * (w * h))
    return px, w, h


def _place(dst, dw, dh, rgba, col, row, title):
    x = GAP + col * (PANEL + GAP)
    y = GAP + row * (PANEL + LABEL_H + GAP)
    bar = label_bar(PANEL, LABEL_H, title=title)
    blit(dst, dw, dh, bar, PANEL, LABEL_H, x, y)
    blit(dst, dw, dh, rgba, PANEL, PANEL, x, y + LABEL_H)


def build_sheet(mesh, posed_by_name, *, ref_rasters=None, before_rasters=None, out_path=None, size=PANEL):
    """posed_by_name: {label: positions}. Always includes rest front/side/back + ROM + heatmaps."""
    indices = mesh.indices
    rest = posed_by_name.get("rest") or posed_by_name.get("bind")
    if rest is None:
        rest = mesh.positions

    views = ("front", "three_quarter", "left", "back")
    rest_r = {v: raster_mesh(rest, indices, view=v, size=size) for v in views}

    elbow = posed_by_name.get("l_elbow_90")
    twist = posed_by_name.get("l_forearm_twist")
    elbow_r = raster_mesh(elbow, indices, view="front", size=size) if elbow else rest_r["front"]
    twist_r = raster_mesh(twist, indices, view="front", size=size) if twist else rest_r["front"]

    grey = raster_mesh(rest, indices, view="front", size=size, shade=True)
    depth = depth_heatmap(rest_r["front"]["depth"], rest_r["front"]["mask"], size)

    # Gap/diff vs before (or vs a flat empty mask)
    if before_rasters and "front" in before_rasters:
        gap = diff_heatmap(before_rasters["front"]["mask"], rest_r["front"]["mask"], size)
    else:
        gap = depth

    hidden = bytearray(size * size * 4)
    for i, m in enumerate(rest_r["front"]["mask"]):
        v = 255 if m else 0
        hidden[i * 4 : i * 4 + 4] = bytes((v, v, v, 255))
    hidden = bytes(hidden)

    ref_cmp = rest_r["front"]["rgba"]
    if ref_rasters and "front" in ref_rasters:
        ref_cmp = diff_heatmap(ref_rasters["front"]["mask"], rest_r["front"]["mask"], size)

    px, w, h = _panel_canvas()
    _place(px, w, h, rest_r["front"]["rgba"], 0, 0, "FRONT")
    _place(px, w, h, rest_r["three_quarter"]["rgba"], 1, 0, "THREE_QUARTER")
    _place(px, w, h, rest_r["left"]["rgba"], 2, 0, "LEFT")
    _place(px, w, h, rest_r["back"]["rgba"], 3, 0, "BACK")

    _place(px, w, h, hidden, 0, 1, "HIDDEN")
    _place(px, w, h, depth, 1, 1, "GAP")
    _place(px, w, h, grey["rgba"], 2, 1, "GREY")
    _place(px, w, h, ref_cmp, 3, 1, "COMPARE")

    _place(px, w, h, elbow_r["rgba"], 0, 2, "ELBOW_90")
    _place(px, w, h, twist_r["rgba"], 1, 2, "TWIST")
    _place(px, w, h, gap, 2, 2, "BEFORE_AFTER")
    # parts-style: side silhouette vs front silhouette stacked conceptually
    _place(px, w, h, rest_r["left"]["rgba"], 3, 2, "PARTS_SIDE")

    if out_path:
        write_rgba(out_path, w, h, bytes(px))
    return {"width": w, "height": h, "pixels": bytes(px), "rest_rasters": rest_r}
