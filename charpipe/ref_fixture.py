"""License-clean fixture that mimics a high-end multi-mesh, namespaced rig.

This is NOT anyone's private asset. It exists so the loader can be tested against:
- many separate meshes (body, clothes, hair, eyes, teeth, rigid accessory)
- centimeter-scale positions (FBX-like)
- dozens of deform bones plus helper `_scale_joint` / `_stretchRig_twist_n_joint` / `_psd_*`
- namespaced names: L_arm_1_joint, L_leg_1_joint, M_spine_1_joint..7
- T-pose, no animation
"""

from __future__ import annotations

from .glb import MeshData, triangle_normals, write_glb
from .humanoid import _add, _box, _cylinder
from .math3d import identity, invert_trs, translation
from .mesh_parts import classify_part


def make_namespaced_rig(*, scale_cm=True, extra_helpers=40) -> MeshData:
    s = 100.0 if scale_cm else 1.0
    mesh = MeshData()
    # Spine 1..7 + limbs. Indices must stay stable for parenting.
    names = [
        "M_spine_1_joint", "M_spine_2_joint", "M_spine_3_joint", "M_spine_4_joint",
        "M_spine_5_joint", "M_spine_6_joint", "M_spine_7_joint",
        "L_arm_1_joint", "L_arm_2_joint", "L_arm_3_joint",
        "R_arm_1_joint", "R_arm_2_joint", "R_arm_3_joint",
        "L_leg_1_joint", "L_leg_2_joint", "L_leg_3_joint",
        "R_leg_1_joint", "R_leg_2_joint", "R_leg_3_joint",
    ]
    parents = {
        0: -1, 1: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5,
        7: 4, 8: 7, 9: 8,
        10: 4, 11: 10, 12: 11,
        13: 0, 14: 13, 15: 14,
        16: 0, 17: 16, 18: 17,
    }
    # Bind translations in meters, then multiplied by s at the end of positions.
    trans = {
        0: (0, 1.0, 0), 1: (0, 0.12, 0), 2: (0, 0.12, 0), 3: (0, 0.12, 0),
        4: (0, 0.1, 0), 5: (0, 0.08, 0), 6: (0, 0.12, 0),
        7: (-0.18, 0.05, 0), 8: (-0.28, 0, 0), 9: (-0.25, 0, 0),
        10: (0.18, 0.05, 0), 11: (0.28, 0, 0), 12: (0.25, 0, 0),
        13: (-0.1, -0.08, 0), 14: (0, -0.42, 0), 15: (0, -0.4, 0),
        16: (0.1, -0.08, 0), 17: (0, -0.42, 0), 18: (0, -0.4, 0),
    }
    for i, name in enumerate(names):
        t = trans[i]
        mesh.nodes.append({
            "name": name,
            "parent": parents[i],
            "children": [],
            "translation": t,
            "rotation": (0, 0, 0, 1),
            "scale": (1, 1, 1),
            "matrix": None,
            "mesh": None,
            "skin": None,
        })
    for i, n in enumerate(mesh.nodes):
        p = n["parent"]
        if p >= 0:
            mesh.nodes[p]["children"].append(i)

    # Helper bones that must be skipped by the mapper.
    base = len(mesh.nodes)
    hips = 0
    for k in range(extra_helpers):
        if k % 3 == 0:
            name = f"L_arm_1_scale_joint" if k == 0 else f"M_spine_2_scale_joint_{k}"
        elif k % 3 == 1:
            name = f"L_arm_1_stretchRig_twist_{k}_joint"
        else:
            name = f"L_arm_1_psd_{k}_joint"
        mesh.nodes.append({
            "name": name,
            "parent": hips,
            "children": [],
            "translation": (0.0, 0.01 * k, 0.0),
            "rotation": (0, 0, 0, 1),
            "scale": (1, 1, 1),
            "matrix": None,
            "mesh": None,
            "skin": None,
        })
        mesh.nodes[hips]["children"].append(base + k)

    deform_joints = list(range(len(names)))
    from .math3d import mat_mul
    ibm = []
    for i in deform_joints:
        w = identity()
        chain = []
        cur = i
        while cur >= 0:
            chain.append(cur)
            cur = mesh.nodes[cur]["parent"]
        for idx in reversed(chain):
            w = mat_mul(w, translation(*mesh.nodes[idx]["translation"]))
        ibm.append(invert_trs(w))
    mesh.skins.append({"joints": deform_joints, "ibm": ibm})

    def _part(name, pos, idx, joint_i):
        vs = len(mesh.positions)
        ts = len(mesh.indices)
        _add(mesh, pos, idx, joint_i)
        mesh.primitives.append({
            "name": name,
            "kind": classify_part(name),
            "vert_start": vs,
            "vert_count": len(mesh.positions) - vs,
            "tri_start": ts,
            "tri_count": len(mesh.indices) - ts,
        })

    # Body (meters), then scale positions.
    pos, idx, _ = _cylinder((0, 1.0, 0), (0, 1.55, 0), 0.14, rings=5, segs=8)
    _part("Body", pos, idx, 2)
    pos, idx = _box(0, 1.7, 0, 0.18, 0.18, 0.18)
    _part("Body_head", pos, idx, 6)
    pos, idx, _ = _cylinder((-0.18, 1.5, 0), (-0.46, 1.5, 0), 0.055, rings=4, segs=6)
    _part("Body", pos, idx, 7)
    pos, idx, _ = _cylinder((0.18, 1.5, 0), (0.46, 1.5, 0), 0.055, rings=4, segs=6)
    _part("Body", pos, idx, 10)
    pos, idx, _ = _cylinder((-0.1, 1.0, 0), (-0.1, 0.55, 0), 0.07, rings=4, segs=6)
    _part("Body", pos, idx, 13)
    pos, idx, _ = _cylinder((0.1, 1.0, 0), (0.1, 0.55, 0), 0.07, rings=4, segs=6)
    _part("Body", pos, idx, 16)

    pos, idx = _box(0, 1.25, 0.12, 0.32, 0.45, 0.08)
    _part("Shirt", pos, idx, 2)
    pos, idx = _box(0, 1.78, 0, 0.2, 0.12, 0.2)
    _part("Hair", pos, idx, 6)
    pos, idx = _box(-0.04, 1.72, 0.09, 0.04, 0.03, 0.03)
    _part("Eye_L", pos, idx, 6)
    pos, idx = _box(0.04, 1.72, 0.09, 0.04, 0.03, 0.03)
    _part("Eye_R", pos, idx, 6)
    pos, idx = _box(0, 1.64, 0.08, 0.08, 0.03, 0.04)
    _part("Teeth", pos, idx, 6)
    pos, idx = _box(0, 1.9, 0, 0.22, 0.08, 0.22)
    _part("Hat", pos, idx, 6)

    if s != 1.0:
        mesh.positions = [(p[0] * s, p[1] * s, p[2] * s) for p in mesh.positions]
        for n in mesh.nodes:
            t = n.get("translation") or (0, 0, 0)
            n["translation"] = (t[0] * s, t[1] * s, t[2] * s)
        # inverse bind matrices must match scaled bind pose
        mesh.skins[0]["ibm"] = []
        for i in deform_joints:
            w = identity()
            chain = []
            cur = i
            while cur >= 0:
                chain.append(cur)
                cur = mesh.nodes[cur]["parent"]
            for idx_n in reversed(chain):
                w = mat_mul(w, translation(*mesh.nodes[idx_n]["translation"]))
            mesh.skins[0]["ibm"].append(invert_trs(w))

    mesh.normals = triangle_normals(mesh.positions, mesh.indices)
    mesh.nodes[0]["mesh"] = 0
    mesh.nodes[0]["skin"] = 0
    mesh.extras["length_unit"] = "cm" if scale_cm else "m"
    mesh.extras["fixture"] = "namespaced_multimesh"
    return mesh


def write_namespaced_rig(path, **kw):
    mesh = make_namespaced_rig(**kw)
    write_glb(path, mesh)
    return mesh
