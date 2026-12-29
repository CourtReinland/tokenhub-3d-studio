"""Orthographic software rasterizer for silhouettes, depth, and grey-model views."""

from __future__ import annotations

from .math3d import vec_cross, vec_dot, vec_norm, vec_sub
from .pngutil import turbo_color, write_rgba


def bounds(positions):
    xs = [p[0] for p in positions]
    ys = [p[1] for p in positions]
    zs = [p[2] for p in positions]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def project_setup(positions, view="front", size=256, margin=1.12):
    import math

    mn, mx = bounds(positions)
    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5
    yaw = 0.0
    if view in ("three_quarter", "3/4", "tq"):
        # ~32° around Y so the torso front stays visible (not a side view).
        yaw = math.radians(32.0)
    cyaw, syaw = math.cos(yaw), math.sin(yaw)

    def to_uvd_raw(p):
        x, y, z = p[0] - cx, p[1] - cy, p[2] - cz
        if view == "front":
            u, v, d = x, y, z
        elif view == "back":
            u, v, d = -x, y, -z
        elif view == "left":
            # Character's left: camera on -X (Y-up Z-forward). Forward is screen-right.
            u, v, d = z, y, -x
        elif view == "right":
            u, v, d = -z, y, x
        elif view in ("three_quarter", "3/4", "tq"):
            u = x * cyaw + z * syaw
            v = y
            d = -x * syaw + z * cyaw
        else:
            u, v, d = x, y, z
        return u, v, d

    # Frame using the projected silhouette, not the unused world axis.
    us, vs = [], []
    for p in positions:
        u, v, _d = to_uvd_raw(p)
        us.append(u)
        vs.append(v)
    uc = (min(us) + max(us)) * 0.5
    vc = (min(vs) + max(vs)) * 0.5
    extent = max(max(us) - min(us), max(vs) - min(vs), 1e-6) * margin

    def to_uvd(p):
        u, v, d = to_uvd_raw(p)
        return u - uc, v - vc, d

    return to_uvd, extent, (cx, cy, cz)


def raster_mesh(positions, indices, *, view="front", size=256, shade=True, uvs=None, texture=None, max_tris=120000):
    """Return dict of numpy-less buffers: rgba (bytes), mask, depth (floats)."""
    to_uvd, extent, _ = project_setup(positions, view, size)
    half = size * 0.5
    scale = (half * 0.92) / (extent * 0.5)

    def xy(p):
        u, v, d = to_uvd(p)
        return half + u * scale, half - v * scale, d

    proj = [xy(p) for p in positions]
    depth = [-1e9] * (size * size)
    mask = bytearray(size * size)
    rgba = bytearray(size * size * 4)
    bg = (14, 16, 22, 255)
    for i in range(size * size):
        rgba[i * 4 : i * 4 + 4] = bytes(bg)

    def edge(ax, ay, bx, by, px, py):
        return (px - ax) * (by - ay) - (py - ay) * (bx - ax)

    ntri = len(indices)
    step = 1
    if max_tris and ntri > max_tris:
        step = max(1, ntri // max_tris)
    tex_px = tex_w = tex_h = None
    use_tex = bool(texture and uvs and len(uvs) >= len(positions))
    if use_tex:
        tex_px = texture.get("pixels")
        tex_w = int(texture.get("width") or 0)
        tex_h = int(texture.get("height") or 0)
        if not tex_px or tex_w < 2 or tex_h < 2:
            use_tex = False
    for ti in range(0, ntri, step):
        ia, ib, ic = indices[ti]
        ax, ay, ad = proj[ia]
        bx, by, bd = proj[ib]
        cx, cy, cd = proj[ic]
        minx = max(0, int(min(ax, bx, cx)))
        maxx = min(size - 1, int(max(ax, bx, cx)))
        miny = max(0, int(min(ay, by, cy)))
        maxy = min(size - 1, int(max(ay, by, cy)))
        area = edge(ax, ay, bx, by, cx, cy)
        if abs(area) < 1e-8:
            continue
        # lighting from face normal in view space
        e1 = (bx - ax, by - ay, bd - ad)
        e2 = (cx - ax, cy - ay, cd - ad)
        nx = e1[1] * e2[2] - e1[2] * e2[1]
        ny = e1[2] * e2[0] - e1[0] * e2[2]
        nz = e1[0] * e2[1] - e1[1] * e2[0]
        ln = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
        # camera looks down +d; lambert on -d? use facing
        lambert = max(0.18, min(1.0, 0.25 + 0.85 * abs(nz) / ln))
        shade_c = int(40 + 180 * lambert) if shade else 220
        col = (shade_c, shade_c + 4 if shade_c < 250 else shade_c, shade_c + 8 if shade_c < 247 else shade_c, 255)
        ua = ub = uc = va = vb = vc = 0.0
        if use_tex:
            ua, va = uvs[ia][0], uvs[ia][1]
            ub, vb = uvs[ib][0], uvs[ib][1]
            uc, vc = uvs[ic][0], uvs[ic][1]
        for y in range(miny, maxy + 1):
            py = y + 0.5
            row = y * size
            for x in range(minx, maxx + 1):
                px = x + 0.5
                w0 = edge(bx, by, cx, cy, px, py) / area
                w1 = edge(cx, cy, ax, ay, px, py) / area
                w2 = edge(ax, ay, bx, by, px, py) / area
                if w0 < 0 or w1 < 0 or w2 < 0:
                    continue
                d = w0 * ad + w1 * bd + w2 * cd
                i = row + x
                if d >= depth[i]:
                    depth[i] = d
                    mask[i] = 255
                    if use_tex:
                        uu = w0 * ua + w1 * ub + w2 * uc
                        vv = w0 * va + w1 * vb + w2 * vc
                        tx = int((uu % 1.0) * (tex_w - 1))
                        ty = int((1.0 - (vv % 1.0)) * (tex_h - 1))
                        si = (ty * tex_w + tx) * 4
                        r = int(tex_px[si] * lambert)
                        g = int(tex_px[si + 1] * lambert)
                        b = int(tex_px[si + 2] * lambert)
                        rgba[i * 4 : i * 4 + 4] = bytes((r, g, b, 255))
                    else:
                        rgba[i * 4 : i * 4 + 4] = bytes(col)
    return {
        "size": size,
        "rgba": bytes(rgba),
        "mask": bytes(mask),
        "depth": depth,
        "view": view,
        "textured": bool(use_tex),
        "tri_stride": step,
    }


def depth_heatmap(depth, mask, size):
    vals = [d for d, m in zip(depth, mask) if m]
    if not vals:
        return bytes([14, 16, 22, 255]) * (size * size)
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    out = bytearray(size * size * 4)
    for i, (d, m) in enumerate(zip(depth, mask)):
        if not m:
            out[i * 4 : i * 4 + 4] = bytes((14, 16, 22, 255))
        else:
            r, g, b, a = turbo_color((d - lo) / span)
            out[i * 4 : i * 4 + 4] = bytes((r, g, b, a))
    return bytes(out)


def diff_heatmap(mask_a, mask_b, size):
    """Red = only A, cyan = only B, white = both, dark = neither."""
    out = bytearray(size * size * 4)
    for i, (a, b) in enumerate(zip(mask_a, mask_b)):
        aa, bb = a > 127, b > 127
        if aa and bb:
            col = (240, 240, 245, 255)
        elif aa:
            col = (220, 50, 70, 255)
        elif bb:
            col = (40, 200, 210, 255)
        else:
            col = (14, 16, 22, 255)
        out[i * 4 : i * 4 + 4] = bytes(col)
    return bytes(out)


def save_rgba(path, rgba, size):
    write_rgba(path, size, size, rgba)
