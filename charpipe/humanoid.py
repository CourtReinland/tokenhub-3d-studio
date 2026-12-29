"""Procedurally generate a license-clean T-pose humanoid GLB (good or deliberately broken)."""

from __future__ import annotations

import math

from .glb import MeshData, triangle_normals, write_glb
from .math3d import identity, invert_trs, translation, vec_add, vec_cross, vec_norm, vec_scale, vec_sub


JOINT_ORDER = [
    "Hips", "Spine", "Chest", "Neck", "Head",
    "LeftArm", "LeftForeArm", "LeftHand",
    "RightArm", "RightForeArm", "RightHand",
    "LeftUpLeg", "LeftLeg", "LeftFoot",
    "RightUpLeg", "RightLeg", "RightFoot",
]


def _box(cx, cy, cz, sx, sy, sz, segs=1):
    """Axis-aligned box centered at c, size s. Returns positions, indices."""
    hx, hy, hz = sx / 2, sy / 2, sz / 2
    corners = [
        (cx - hx, cy - hy, cz - hz), (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz), (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz), (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz), (cx - hx, cy + hy, cz + hz),
    ]
    faces = [
        (0, 1, 2, 3), (5, 4, 7, 6), (4, 0, 3, 7),
        (1, 5, 6, 2), (4, 5, 1, 0), (3, 2, 6, 7),
    ]
    pos = []
    idx = []
    for a, b, c, d in faces:
        base = len(pos)
        pos.extend([corners[a], corners[b], corners[c], corners[d]])
        idx.append((base, base + 1, base + 2))
        idx.append((base, base + 2, base + 3))
    return pos, idx


def _cylinder(a, b, radius, rings=6, segs=8):
    axis = vec_sub(b, a)
    length = (axis[0] ** 2 + axis[1] ** 2 + axis[2] ** 2) ** 0.5
    n = vec_norm(axis)
    helper = (1.0, 0.0, 0.0) if abs(n[1]) > 0.8 else (0.0, 1.0, 0.0)
    u = vec_norm(vec_cross(n, helper))
    v = vec_norm(vec_cross(n, u))
    pos = []
    idx = []
    for ri in range(rings + 1):
        t = ri / rings
        c = vec_add(a, vec_scale(axis, t))
        for s in range(segs):
            ang = 2 * math.pi * s / segs
            off = vec_add(vec_scale(u, math.cos(ang) * radius), vec_scale(v, math.sin(ang) * radius))
            pos.append(vec_add(c, off))
    def vid(r, s):
        return r * segs + (s % segs)
    for r in range(rings):
        for s in range(segs):
            a0 = vid(r, s)
            a1 = vid(r, s + 1)
            b0 = vid(r + 1, s)
            b1 = vid(r + 1, s + 1)
            idx.append((a0, b0, b1))
            idx.append((a0, b1, a1))
    # caps
    cap_a = len(pos)
    pos.append(a)
    cap_b = len(pos)
    pos.append(b)
    for s in range(segs):
        idx.append((cap_a, vid(0, s + 1), vid(0, s)))
        idx.append((cap_b, vid(rings, s), vid(rings, s + 1)))
    return pos, idx, length


def _add(mesh: MeshData, pos, idx, joint_i, radius_hint=0.0, part_name=None):
    base = len(mesh.positions)
    ts = len(mesh.indices)
    mesh.positions.extend(pos)
    mesh.indices.extend([(a + base, b + base, c + base) for a, b, c in idx])
    for _ in pos:
        mesh.joints.append((joint_i, 0, 0, 0))
        mesh.weights.append((1.0, 0.0, 0.0, 0.0))
    if part_name:
        mesh.primitives.append({
            "name": part_name,
            "kind": "body",
            "vert_start": base,
            "vert_count": len(pos),
            "tri_start": ts,
            "tri_count": len(idx),
            "vertex_skinned": True,
            "n_unique_joints": 1,
        })


def _set_weight(mesh, start, count, js, ws):
    for i in range(start, start + count):
        mesh.joints[i] = js
        mesh.weights[i] = ws


def make_humanoid(*, broken=False, tube_arms=True, bad_weights=True) -> MeshData:
    """T-pose Y-up character. Mixamo-ish bone names.

    broken=True: pencil-thin (tube) arms and candy-wrapper forearm weights.
    broken=False: plausible limb thickness and clean 1-bone weights.
    """
    m = MeshData()
    # Bind-pose joint world translations (Y-up, character faces +Z).
    hips = (0.0, 0.95, 0.0)
    spine = (0.0, 1.15, 0.0)
    chest = (0.0, 1.38, 0.0)
    neck = (0.0, 1.58, 0.0)
    head = (0.0, 1.68, 0.0)
    l_arm = (0.18, 1.50, 0.0)
    l_fore = (0.46, 1.50, 0.0)
    l_hand = (0.70, 1.50, 0.0)
    r_arm = (-0.18, 1.50, 0.0)
    r_fore = (-0.46, 1.50, 0.0)
    r_hand = (-0.70, 1.50, 0.0)
    l_up = (0.09, 0.95, 0.0)
    l_leg = (0.09, 0.50, 0.0)
    l_foot = (0.09, 0.08, 0.08)
    r_up = (-0.09, 0.95, 0.0)
    r_leg = (-0.09, 0.50, 0.0)
    r_foot = (-0.09, 0.08, 0.08)
    worlds = [
        hips, spine, chest, neck, head,
        l_arm, l_fore, l_hand, r_arm, r_fore, r_hand,
        l_up, l_leg, l_foot, r_up, r_leg, r_foot,
    ]
    parents = [-1, 0, 1, 2, 3, 2, 5, 6, 2, 8, 9, 0, 11, 12, 0, 14, 15]
    children = [[] for _ in JOINT_ORDER]
    for i, p in enumerate(parents):
        if p >= 0:
            children[p].append(i)

    def local_t(i):
        if parents[i] < 0:
            return worlds[i]
        px, py, pz = worlds[parents[i]]
        x, y, z = worlds[i]
        return (x - px, y - py, z - pz)

    m.nodes = []
    for i, name in enumerate(JOINT_ORDER):
        m.nodes.append({
            "name": name,
            "parent": parents[i],
            "children": children[i],
            "translation": local_t(i),
            "rotation": (0.0, 0.0, 0.0, 1.0),
            "scale": (1.0, 1.0, 1.0),
            "mesh": None,
            "skin": None,
            "matrix": None,
        })
    # Mesh lives on a dedicated node parented to Hips so glTF has a skinned mesh node.
    mesh_node = {
        "name": "Body",
        "parent": 0,
        "children": [],
        "translation": (0.0, 0.0, 0.0),
        "rotation": (0.0, 0.0, 0.0, 1.0),
        "scale": (1.0, 1.0, 1.0),
        "mesh": 0,
        "skin": 0,
        "matrix": None,
    }
    m.nodes.append(mesh_node)
    m.nodes[0]["children"] = [c for c in m.nodes[0]["children"] if True] + [len(JOINT_ORDER)]

    ibm = []
    for w in worlds:
        ibm.append(invert_trs(translation(*w)))
    m.skins = [{"joints": list(range(len(JOINT_ORDER))), "ibm": ibm}]

    arm_r = 0.006 if (broken and tube_arms) else 0.055
    leg_r = 0.012 if (broken and tube_arms) else 0.07
    torso_r = 0.12

    # Torso / head / hips
    for pos, idx, j in [
        (*_box(0.0, 1.05, 0.0, 0.28, 0.22, 0.16), 0),
        (*_box(0.0, 1.26, 0.0, 0.24, 0.22, 0.14), 1),
        (*_box(0.0, 1.48, 0.0, 0.32, 0.18, 0.16), 2),
        (*_box(0.0, 1.63, 0.0, 0.10, 0.10, 0.10), 3),
        (*_box(0.0, 1.78, 0.0, 0.18, 0.22, 0.18), 4),
    ]:
        _add(m, pos, idx, j, part_name=f"Body_{JOINT_ORDER[j]}")

    def limb(a, b, radius, bone_i, next_i=None, wrinkle=False):
        pos, idx, _ = _cylinder(a, b, radius)
        start = len(m.positions)
        _add(m, pos, idx, bone_i, part_name=f"Body_{JOINT_ORDER[bone_i]}")
        if wrinkle and next_i is not None:
            # Candy-wrapper: skip the forearm bone, 50/50 upperarm+hand.
            _set_weight(m, start, len(pos), (bone_i - 1 if bone_i else 0, next_i, 0, 0), (0.5, 0.5, 0.0, 0.0))
        return start, len(pos)

    wrinkle = bool(broken and bad_weights)
    limb(l_arm, l_fore, arm_r, 5)
    limb(l_fore, l_hand, arm_r, 6, 7, wrinkle=wrinkle)
    limb(l_hand, (0.82, 1.50, 0.0), arm_r * 0.7, 7)
    limb(r_arm, r_fore, arm_r, 8)
    limb(r_fore, r_hand, arm_r, 9, 10, wrinkle=wrinkle)
    limb(r_hand, (-0.82, 1.50, 0.0), arm_r * 0.7, 10)
    limb(l_up, l_leg, leg_r, 11)
    limb(l_leg, (0.09, 0.08, 0.0), leg_r * 0.9, 12)
    limb((0.09, 0.08, 0.0), l_foot, leg_r * 0.7, 13)
    limb(r_up, r_leg, leg_r, 14)
    limb(r_leg, (-0.09, 0.08, 0.0), leg_r * 0.9, 15)
    limb((-0.09, 0.08, 0.0), r_foot, leg_r * 0.7, 16)

    m.normals = triangle_normals(m.positions, m.indices)
    m.extras = {
        "broken": bool(broken),
        "tube_arms": bool(broken and tube_arms),
        "bad_weights": bool(broken and bad_weights),
        "arm_radius": arm_r,
        "leg_radius": leg_r,
    }
    return m


def write_humanoid(path, **kw) -> MeshData:
    m = make_humanoid(**kw)
    write_glb(path, m)
    return m
