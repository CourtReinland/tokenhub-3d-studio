"""Minimal PNG read/write (8-bit grey/RGB/RGBA) using stdlib zlib.

JPEG/WebP decode goes through ffmpeg when present (ordinary drawings are often
JPEG bytes saved with a .png extension).
"""

from __future__ import annotations

import os
import struct
import subprocess
import tempfile
import zlib


def _chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def write_rgba(path, width: int, height: int, pixels: bytes) -> None:
    """pixels: width*height*4 bytes, RGBA top-to-bottom."""
    if len(pixels) != width * height * 4:
        raise ValueError("pixel buffer size mismatch")
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def write_grey(path, width: int, height: int, pixels: bytes) -> None:
    if len(pixels) != width * height:
        raise ValueError("pixel buffer size mismatch")
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * width : (y + 1) * width])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def sniff_image(path) -> str:
    """Return 'png' | 'jpeg' | 'webp' | 'unknown' from magic bytes, not the extension."""
    with open(path, "rb") as fh:
        b = fh.read(16)
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    return "unknown"


def load_rgba(path) -> dict:
    """Decode PNG, or JPEG/WebP via ffmpeg, to an RGBA dict like read_png."""
    kind = sniff_image(path)
    if kind == "png":
        return read_png(path)
    if kind in ("jpeg", "webp"):
        from .paths import ffmpeg_bin

        ff = ffmpeg_bin()
        if not ff:
            raise ValueError(
                f"Image is {kind.upper()} (not PNG). Install ffmpeg to decode it, "
                "or export the reference as a real PNG."
            )
        fd, dest = tempfile.mkstemp(prefix="charpipe_img_", suffix=".png")
        os.close(fd)
        try:
            r = subprocess.run(
                [ff, "-y", "-i", path, "-frames:v", "1", dest],
                capture_output=True, text=True,
            )
            if r.returncode != 0 or not os.path.isfile(dest) or os.path.getsize(dest) < 32:
                err = (r.stderr or r.stdout or "")[-240:]
                raise ValueError(f"Could not decode {kind.upper()} image: {err or 'ffmpeg failed'}")
            return read_png(dest)
        finally:
            try:
                os.remove(dest)
            except OSError:
                pass
    raise ValueError(
        f"Not a PNG/JPEG/WebP image (sniffed {kind}). "
        "Ordinary drawings work as PNG or JPEG; this file could not be decoded."
    )


def read_png(path) -> dict:
    """Return {width, height, mode: 'L'|'RGB'|'RGBA', pixels: bytes}."""
    with open(path, "rb") as fh:
        data = fh.read()
    return read_png_bytes(data)


def read_png_bytes(data: bytes) -> dict:
    """Decode an 8-bit PNG from bytes. Same return shape as read_png."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Not a PNG")
    pos = 8
    width = height = None
    bit_depth = color_type = None
    idat = bytearray()
    palette = None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + ln]
        pos += 12 + ln
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, _inter = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or _inter != 0:
                raise ValueError("Only 8-bit non-interlaced PNG is supported")
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"IDAT":
            idat.extend(chunk)
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    if color_type == 0:
        ch = 1
        mode = "L"
    elif color_type == 2:
        ch = 3
        mode = "RGB"
    elif color_type == 3:
        ch = 1
        mode = "P"
    elif color_type == 4:
        ch = 2
        mode = "LA"
    elif color_type == 6:
        ch = 4
        mode = "RGBA"
    else:
        raise ValueError(f"Unsupported PNG color type {color_type}")
    stride = width * ch
    out = bytearray(height * stride)
    prev = bytearray(stride)
    i = 0
    for y in range(height):
        ftype = raw[i]
        i += 1
        scan = bytearray(raw[i : i + stride])
        i += stride
        if ftype == 1:
            for x in range(stride):
                left = scan[x - ch] if x >= ch else 0
                scan[x] = (scan[x] + left) & 255
        elif ftype == 2:
            for x in range(stride):
                scan[x] = (scan[x] + prev[x]) & 255
        elif ftype == 3:
            for x in range(stride):
                left = scan[x - ch] if x >= ch else 0
                scan[x] = (scan[x] + ((left + prev[x]) // 2)) & 255
        elif ftype == 4:
            for x in range(stride):
                left = scan[x - ch] if x >= ch else 0
                up = prev[x]
                ul = prev[x - ch] if x >= ch else 0
                scan[x] = (scan[x] + _paeth(left, up, ul)) & 255
        elif ftype != 0:
            raise ValueError(f"Unknown PNG filter {ftype}")
        out[y * stride : (y + 1) * stride] = scan
        prev = scan
    pixels = bytes(out)
    if mode == "P":
        rgba = bytearray(width * height * 4)
        for n, idx in enumerate(pixels):
            rgba[n * 4] = palette[idx * 3]
            rgba[n * 4 + 1] = palette[idx * 3 + 1]
            rgba[n * 4 + 2] = palette[idx * 3 + 2]
            rgba[n * 4 + 3] = 255
        return {"width": width, "height": height, "mode": "RGBA", "pixels": bytes(rgba)}
    if mode == "LA":
        rgba = bytearray(width * height * 4)
        for n in range(width * height):
            g = pixels[n * 2]
            a = pixels[n * 2 + 1]
            rgba[n * 4 : n * 4 + 4] = bytes((g, g, g, a))
        return {"width": width, "height": height, "mode": "RGBA", "pixels": bytes(rgba)}
    if mode == "RGB":
        rgba = bytearray(width * height * 4)
        for n in range(width * height):
            rgba[n * 4] = pixels[n * 3]
            rgba[n * 4 + 1] = pixels[n * 3 + 1]
            rgba[n * 4 + 2] = pixels[n * 3 + 2]
            rgba[n * 4 + 3] = 255
        return {"width": width, "height": height, "mode": "RGBA", "pixels": bytes(rgba)}
    if mode == "L":
        rgba = bytearray(width * height * 4)
        for n, g in enumerate(pixels):
            rgba[n * 4 : n * 4 + 4] = bytes((g, g, g, 255))
        return {"width": width, "height": height, "mode": "RGBA", "pixels": bytes(rgba)}
    return {"width": width, "height": height, "mode": "RGBA", "pixels": pixels}


def _luma(r, g, b):
    return (r * 3 + g * 6 + b) // 10


def _color_dist(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


def silhouette_mask(png: dict, *, luma_thresh: int = 18) -> bytes:
    """1 byte per pixel, 255 = foreground.

    Transparent studio renders use alpha. Opaque drawings (light paper, JPEG
    turnarounds) flood-fill from the image border so the paper is background
    even when it is brighter than the figure.
    """
    w, h, px = png["width"], png["height"], png["pixels"]
    n = w * h
    n_trans = 0
    for i in range(n):
        if px[i * 4 + 3] < 12:
            n_trans += 1
    mask = bytearray(n)
    if n_trans > 0.02 * n:
        for i in range(n):
            a = px[i * 4 + 3]
            if a < 12:
                mask[i] = 0
            else:
                r, g, b = px[i * 4], px[i * 4 + 1], px[i * 4 + 2]
                luma = _luma(r, g, b)
                # Dark studio bg with opaque film: near-black is empty.
                if a > 250 and luma < luma_thresh:
                    mask[i] = 0
                else:
                    mask[i] = 255
        return bytes(mask)

    # Opaque image: sample corners as paper, flood from every border pixel
    # close to that color.
    corners = (
        0,
        (w - 1) * 4,
        (h - 1) * w * 4,
        ((h - 1) * w + (w - 1)) * 4,
    )
    br = sum(px[i] for i in corners) // 4
    bg = sum(px[i + 1] for i in corners) // 4
    bb = sum(px[i + 2] for i in corners) // 4
    bg_rgb = (br, bg, bb)
    # Paper vs ink: 40/255 per channel is enough for anti-aliased line art.
    thresh = 48 * 3
    is_bg = bytearray(n)
    for i in range(n):
        r, g, b = px[i * 4], px[i * 4 + 1], px[i * 4 + 2]
        if _color_dist((r, g, b), bg_rgb) <= thresh:
            is_bg[i] = 1
    visited = bytearray(n)
    stack = []
    for x in range(w):
        stack.append(x)
        stack.append((h - 1) * w + x)
    for y in range(h):
        stack.append(y * w)
        stack.append(y * w + (w - 1))
    while stack:
        i = stack.pop()
        if i < 0 or i >= n or visited[i]:
            continue
        visited[i] = 1
        if not is_bg[i]:
            continue
        mask[i] = 0  # background
        x = i % w
        y = i // w
        if x > 0:
            stack.append(i - 1)
        if x + 1 < w:
            stack.append(i + 1)
        if y > 0:
            stack.append(i - w)
        if y + 1 < h:
            stack.append(i + w)
    for i in range(n):
        if not visited[i] or not is_bg[i]:
            mask[i] = 255
        # visited + is_bg already 0
    # If flood ate almost everything or almost nothing, fall back to luma vs paper.
    n_fg = sum(1 for v in mask if v)
    if n_fg < 0.01 * n or n_fg > 0.94 * n:
        paper_luma = _luma(*bg_rgb)
        dark_paper = paper_luma < 80
        for i in range(n):
            r, g, b = px[i * 4], px[i * 4 + 1], px[i * 4 + 2]
            luma = _luma(r, g, b)
            if dark_paper:
                mask[i] = 255 if luma >= luma_thresh else 0
            else:
                mask[i] = 255 if abs(luma - paper_luma) > 28 else 0
    return bytes(mask)


def iou_masks(a: bytes, b: bytes) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    inter = union = 0
    for x, y in zip(a, b):
        aa = x > 127
        bb = y > 127
        if aa and bb:
            inter += 1
        if aa or bb:
            union += 1
    return inter / union if union else 1.0


def crop_to_foreground(png: dict, mask: bytes, *, pad=0.08):
    """Crop RGBA + mask to the foreground bbox so off-center drawings still compare."""
    w, h, px = png["width"], png["height"], png["pixels"]
    xs = [i % w for i, v in enumerate(mask) if v > 127]
    ys = [i // w for i, v in enumerate(mask) if v > 127]
    if not xs:
        return png, mask
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    pxpad = int(max(bw, bh) * pad) + 1
    x0 = max(0, x0 - pxpad)
    y0 = max(0, y0 - pxpad)
    x1 = min(w - 1, x1 + pxpad)
    y1 = min(h - 1, y1 + pxpad)
    nw, nh = x1 - x0 + 1, y1 - y0 + 1
    out = bytearray(nw * nh * 4)
    out_m = bytearray(nw * nh)
    for y in range(nh):
        sy = y0 + y
        for x in range(nw):
            sx = x0 + x
            di = (y * nw + x)
            si = sy * w + sx
            out[di * 4 : di * 4 + 4] = px[si * 4 : si * 4 + 4]
            out_m[di] = mask[si]
    cropped = {"width": nw, "height": nh, "mode": "RGBA", "pixels": bytes(out)}
    return cropped, bytes(out_m)


def letterbox_mask(mask: bytes, sw: int, sh: int, tw: int, th: int) -> bytes:
    """Fit a 1-byte mask into tw×th without stretching; pad with 0 (background)."""
    if sw < 1 or sh < 1:
        return bytes(tw * th)
    scale = min(tw / sw, th / sh)
    nw = max(1, int(round(sw * scale)))
    nh = max(1, int(round(sh * scale)))
    ox = (tw - nw) // 2
    oy = (th - nh) // 2
    out = bytearray(tw * th)
    for y in range(nh):
        sy = min(sh - 1, y * sh // nh)
        for x in range(nw):
            sx = min(sw - 1, x * sw // nw)
            dx = ox + x
            dy = oy + y
            if 0 <= dx < tw and 0 <= dy < th:
                out[dy * tw + dx] = mask[sy * sw + sx]
    return bytes(out)


def letterbox(src: dict, tw: int, th: int, fill=(8, 10, 14, 255)) -> dict:
    """Fit src into tw×th without stretching; pad with fill."""
    sw, sh, sp = src["width"], src["height"], src["pixels"]
    if sw < 1 or sh < 1:
        return {"width": tw, "height": th, "mode": "RGBA", "pixels": bytes(fill) * (tw * th)}
    scale = min(tw / sw, th / sh)
    nw = max(1, int(round(sw * scale)))
    nh = max(1, int(round(sh * scale)))
    ox = (tw - nw) // 2
    oy = (th - nh) // 2
    out = bytearray(bytes(fill) * (tw * th))
    for y in range(nh):
        sy = min(sh - 1, y * sh // nh)
        for x in range(nw):
            sx = min(sw - 1, x * sw // nw)
            si = (sy * sw + sx) * 4
            dx = ox + x
            dy = oy + y
            if 0 <= dx < tw and 0 <= dy < th:
                di = (dy * tw + dx) * 4
                out[di : di + 4] = sp[si : si + 4]
    return {"width": tw, "height": th, "mode": "RGBA", "pixels": bytes(out)}


def color_mae(a: dict, b: dict, mask_a: bytes, mask_b: bytes) -> float:
    """Mean abs RGB error on overlapping foreground, 0..1."""
    n = min(len(mask_a), len(mask_b), a["width"] * a["height"], b["width"] * b["height"])
    pa, pb = a["pixels"], b["pixels"]
    acc = 0.0
    k = 0
    for i in range(n):
        if mask_a[i] < 127 or mask_b[i] < 127:
            continue
        sa, sb = i * 4, i * 4
        acc += abs(pa[sa] - pb[sb]) + abs(pa[sa + 1] - pb[sb + 1]) + abs(pa[sa + 2] - pb[sb + 2])
        k += 1
    if k < 8:
        return None
    return (acc / k) / (3 * 255.0)


def resize_nearest(src: dict, tw: int, th: int) -> dict:
    sw, sh, sp = src["width"], src["height"], src["pixels"]
    out = bytearray(tw * th * 4)
    for y in range(th):
        sy = min(sh - 1, y * sh // th)
        for x in range(tw):
            sx = min(sw - 1, x * sw // tw)
            si = (sy * sw + sx) * 4
            di = (y * tw + x) * 4
            out[di : di + 4] = sp[si : si + 4]
    return {"width": tw, "height": th, "mode": "RGBA", "pixels": bytes(out)}


def turbo_color(t: float) -> tuple:
    """Cheap turbo-ish ramp, t in 0..1."""
    t = max(0.0, min(1.0, t))
    r = int(255 * max(0.0, min(1.0, 1.6 * t - 0.1)))
    g = int(255 * max(0.0, min(1.0, 1.5 - abs(t - 0.55) * 2.4)))
    b = int(255 * max(0.0, min(1.0, 1.2 - t * 1.4)))
    return r, g, b, 255


def label_bar(width, height, text_color=(230, 235, 245, 255), bg=(18, 22, 30, 255), title=""):
    """Solid bar with a dotted Morse-like title (no font renderer)."""
    px = bytearray(bytes(bg) * (width * height))
    # Draw title as a simple 5x7 bitmap for A-Z 0-9 _ -
    if title:
        bits = _glyph_line(title.upper()[:48])
        x0, y0 = 8, max(2, height // 2 - 4)
        for gx, gy in bits:
            x, y = x0 + gx, y0 + gy
            if 0 <= x < width and 0 <= y < height:
                i = (y * width + x) * 4
                px[i : i + 4] = bytes(text_color)
    return bytes(px)


# 5x7 glyphs for labels on the diagnostic sheet.
_FONT = {
    "A": "0111010001111111000110001",
    "B": "1111010001111101000111110",
    "C": "0111110000100001000001111",
    "D": "1111010001100011000111110",
    "E": "1111110000111101000011111",
    "F": "1111110000111101000010000",
    "G": "0111110000101111000101111",
    "H": "1000110001111111000110001",
    "I": "1111100100001000010011111",
    "J": "0011100010000101001001110",
    "K": "1000110010111001001010001",
    "L": "1000010000100001000011111",
    "M": "1000111011101011000110001",
    "N": "1000111001101011001110001",
    "O": "0111010001100011000101110",
    "P": "1111010001111101000010000",
    "Q": "0111010001100011001001111",
    "R": "1111010001111101001010001",
    "S": "0111110000011100000111110",
    "T": "1111100100001000010000100",
    "U": "1000110001100011000101110",
    "V": "1000110001100010101000100",
    "W": "1000110001101011101110001",
    "X": "1000101010001000101010001",
    "Y": "1000101010001000010000100",
    "Z": "1111100010001000100011111",
    "0": "0111010001100011000101110",
    "1": "0010001100001000010001110",
    "2": "1111000001011101000011111",
    "3": "1111000001011100000111110",
    "4": "1000110001111110000100001",
    "5": "1111110000111100000111110",
    "6": "0111110000111101000101110",
    "7": "1111100001000100010001000",
    "8": "0111010001011101000101110",
    "9": "0111010001011110000101110",
    "_": "0000000000000000000011111",
    "-": "0000000000011100000000000",
    " ": "0000000000000000000000000",
    ".": "0000000000000000010000000",
    "/": "0000100010001000100010000",
    ":": "0000000100000000010000000",
    "%": "1000100010001000100010001",
    "(": "0010001000100001000001000",
    ")": "0100000100000010001000100",
    "+": "0000000100011100010000000",
}


def _glyph_line(text: str):
    pts = []
    x = 0
    for ch in text:
        bits = _FONT.get(ch, _FONT[" "])
        for i, bit in enumerate(bits):
            if bit == "1":
                pts.append((x + i % 5, i // 5))
        x += 6
    return pts


def blit(dst, dw, dh, src_pixels, sw, sh, x, y):
    """Blit RGBA src onto RGBA dst bytearrays."""
    for sy in range(sh):
        dy = y + sy
        if dy < 0 or dy >= dh:
            continue
        for sx in range(sw):
            dx = x + sx
            if dx < 0 or dx >= dw:
                continue
            si = (sy * sw + sx) * 4
            di = (dy * dw + dx) * 4
            a = src_pixels[si + 3]
            if a == 0:
                continue
            if a == 255:
                dst[di : di + 4] = src_pixels[si : si + 4]
            else:
                inv = 255 - a
                for k in range(3):
                    dst[di + k] = (src_pixels[si + k] * a + dst[di + k] * inv) // 255
                dst[di + 3] = 255
