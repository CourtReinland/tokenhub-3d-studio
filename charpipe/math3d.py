"""Tiny 3D math (stdlib). Matrices are 4x4 row-major lists of 16 floats."""

from __future__ import annotations

import math


def vec_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vec_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def vec_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vec_cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def vec_len(a):
    return math.sqrt(vec_dot(a, a))


def vec_norm(a):
    n = vec_len(a)
    if n < 1e-12:
        return (0.0, 0.0, 0.0)
    return vec_scale(a, 1.0 / n)


def identity():
    return [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def mat_mul(a, b):
    out = [0.0] * 16
    for r in range(4):
        for c in range(4):
            out[r * 4 + c] = (
                a[r * 4 + 0] * b[0 * 4 + c]
                + a[r * 4 + 1] * b[1 * 4 + c]
                + a[r * 4 + 2] * b[2 * 4 + c]
                + a[r * 4 + 3] * b[3 * 4 + c]
            )
    return out


def translation(x, y, z):
    m = identity()
    m[3], m[7], m[11] = float(x), float(y), float(z)
    return m


def scale_mat(sx, sy, sz):
    m = identity()
    m[0], m[5], m[10] = float(sx), float(sy), float(sz)
    return m


def rotation_axis_angle(axis, radians):
    x, y, z = vec_norm(axis)
    c = math.cos(radians)
    s = math.sin(radians)
    t = 1.0 - c
    r00 = t * x * x + c
    r01 = t * x * y - s * z
    r02 = t * x * z + s * y
    r10 = t * x * y + s * z
    r11 = t * y * y + c
    r12 = t * y * z - s * x
    r20 = t * x * z - s * y
    r21 = t * y * z + s * x
    r22 = t * z * z + c
    return [r00, r01, r02, 0.0, r10, r11, r12, 0.0, r20, r21, r22, 0.0, 0.0, 0.0, 0.0, 1.0]


def transform_point(m, p):
    x, y, z = p
    w = m[12] * x + m[13] * y + m[14] * z + m[15]
    rx = m[0] * x + m[1] * y + m[2] * z + m[3]
    ry = m[4] * x + m[5] * y + m[6] * z + m[7]
    rz = m[8] * x + m[9] * y + m[10] * z + m[11]
    if abs(w) > 1e-12 and abs(w - 1.0) > 1e-6:
        return (rx / w, ry / w, rz / w)
    return (rx, ry, rz)


def transform_dir(m, d):
    x, y, z = d
    return (m[0] * x + m[1] * y + m[2] * z, m[4] * x + m[5] * y + m[6] * z, m[8] * x + m[9] * y + m[10] * z)


def invert_trs(m):
    """Invert a rigid-ish TRS matrix (orthonormal rotation + translation)."""
    r00, r01, r02 = m[0], m[1], m[2]
    r10, r11, r12 = m[4], m[5], m[6]
    r20, r21, r22 = m[8], m[9], m[10]
    tx, ty, tz = m[3], m[7], m[11]
    # transpose rotation
    out = identity()
    out[0], out[1], out[2] = r00, r10, r20
    out[4], out[5], out[6] = r01, r11, r21
    out[8], out[9], out[10] = r02, r12, r22
    out[3] = -(out[0] * tx + out[1] * ty + out[2] * tz)
    out[7] = -(out[4] * tx + out[5] * ty + out[6] * tz)
    out[11] = -(out[8] * tx + out[9] * ty + out[10] * tz)
    return out


def closest_on_segment(p, a, b):
    ab = vec_sub(b, a)
    t = vec_dot(vec_sub(p, a), ab)
    denom = vec_dot(ab, ab)
    if denom < 1e-18:
        return a, 0.0
    t = max(0.0, min(1.0, t / denom))
    return vec_add(a, vec_scale(ab, t)), t


def quat_from_axis_angle(axis, radians):
    x, y, z = vec_norm(axis)
    s = math.sin(radians * 0.5)
    return (x * s, y * s, z * s, math.cos(radians * 0.5))


def quat_to_mat(q):
    x, y, z, w = q
    xx, yy, zz = x * x, y * y, z * z
    xy, xz, yz = x * y, x * z, y * z
    wx, wy, wz = w * x, w * y, w * z
    return [
        1 - 2 * (yy + zz), 2 * (xy - wz), 2 * (xz + wy), 0.0,
        2 * (xy + wz), 1 - 2 * (xx + zz), 2 * (yz - wx), 0.0,
        2 * (xz - wy), 2 * (yz + wx), 1 - 2 * (xx + yy), 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]


def compose_trs(t, q, s):
    rm = quat_to_mat(q)
    sm = scale_mat(s[0], s[1], s[2])
    tm = translation(t[0], t[1], t[2])
    return mat_mul(tm, mat_mul(rm, sm))
