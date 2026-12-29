"""Classify multi-mesh characters (body / clothes / hair / eyes / teeth / accessories).

Deformation scoring uses vertices actually skinned to the tested joints, not a
generically named leftover primitive (hats named Mesh_13, a Torus, …). FBX files
that arrive in centimeters are detected from bounding-box height; ratios stay unitless.
"""

from __future__ import annotations

from .math3d import vec_len, vec_sub

ACCESSORY_TOKENS = (
    "acc", "accessory", "glass", "glasses", "hat", "cap", "weapon", "prop",
    "bag", "jewel", "earring", "horn", "wing", "tail_cloth", "buckle",
)
CLOTHES_TOKENS = (
    "cloth", "shirt", "pant", "dress", "jacket", "coat", "shoe", "boot",
    "sock", "glove", "skirt", "hoodie", "bottom", "top_", "outfit", "cuff",
)
HAIR_TOKENS = ("hair", "brow", "lash", "beard", "mustache", "bang")
EYE_TOKENS = ("eye", "iris", "pupil", "sclera", "cornea")
TEETH_TOKENS = ("tooth", "teeth", "gum", "tongue", "mouth_in")
BODY_TOKENS = (
    "body", "skin", "flesh", "character", "avatar", "mesh_body", "geo_body",
    "torso", "pelvis", "hips", "chest", "headm", "neckm",
)


def classify_part(name: str) -> str:
    n = (name or "").strip().lower().replace("-", "_")
    if any(t in n for t in EYE_TOKENS):
        return "eyes"
    if any(t in n for t in TEETH_TOKENS):
        return "teeth"
    if any(t in n for t in HAIR_TOKENS):
        return "hair"
    if any(t in n for t in ACCESSORY_TOKENS):
        return "accessory"
    if any(t in n for t in CLOTHES_TOKENS):
        return "clothes"
    if any(t in n for t in BODY_TOKENS):
        return "body"
    return "unknown"


def detect_length_unit(mesh) -> dict:
    """Guess meters vs centimeters from rest-pose height. Does not rewrite the mesh."""
    if not mesh.positions:
        return {"unit": "m", "to_meters": 1.0, "height": 0.0, "reason": "empty"}
    ys = [p[1] for p in mesh.positions]
    xs = [p[0] for p in mesh.positions]
    zs = [p[2] for p in mesh.positions]
    height = max(ys) - min(ys)
    width = max(xs) - min(xs)
    depth = max(zs) - min(zs)
    # Adult-ish character: ~1.5–2.0 m, or ~150–200 cm.
    if height > 10.0:
        return {
            "unit": "cm",
            "to_meters": 0.01,
            "height": height,
            "bbox": [width, height, depth],
            "reason": "bbox height > 10; treating as centimeter FBX/GLB scale",
        }
    return {
        "unit": "m",
        "to_meters": 1.0,
        "height": height,
        "bbox": [width, height, depth],
        "reason": "bbox height looks like meters (or already converted)",
    }


def _prim_skin_score(mesh, p):
    vs = int(p.get("vert_start") or 0)
    vc = int(p.get("vert_count") or 0)
    if vc <= 0 or not mesh.joints or vs + vc > len(mesh.joints):
        return 0, 0, vc
    joints = set()
    n_weighted = 0
    skinned_flag = p.get("vertex_skinned")
    for i in range(vs, vs + vc):
        if mesh.vertex_skinned and i < len(mesh.vertex_skinned) and not mesh.vertex_skinned[i]:
            continue
        js, ws = mesh.joints[i], mesh.weights[i] if i < len(mesh.weights) else (1, 0, 0, 0)
        hit = False
        for k in range(4):
            if float(ws[k]) > 0.05:
                joints.add(int(js[k]))
                hit = True
        if hit:
            n_weighted += 1
    if skinned_flag is False:
        return 0, 0, vc
    return len(joints), n_weighted, vc


def pick_deform_primitives(mesh) -> list:
    """Body meshes, else every primitive with real skin coverage, else the whole model.

    Never pick a leftover accessory just because it has the most vertices (Mesh_13 hats).
    """
    prims = list(getattr(mesh, "primitives", None) or [])
    if not prims:
        return []
    scored = []
    for p in prims:
        kind = p.get("kind") or classify_part(p.get("name") or "")
        uj, nw, vc = _prim_skin_score(mesh, p)
        scored.append((p, kind, uj, nw, vc))

    bodies = [s for s in scored if s[1] == "body"]
    if bodies:
        return [s[0] for s in bodies]

    skinned = [s for s in scored if s[2] >= 2 and s[1] not in ("accessory", "eyes", "teeth")]
    if skinned:
        max_j = max(s[2] for s in skinned)
        keep = [s[0] for s in skinned if s[2] >= max(2, int(max_j * 0.35))]
        return keep or [s[0] for s in skinned]

    # One unknown mesh with lots of unique joints (generic Mesh_0 body).
    by_joints = sorted((s for s in scored if s[1] not in ("accessory", "eyes", "teeth")), key=lambda s: (s[2], s[3], s[4]), reverse=True)
    if by_joints and by_joints[0][2] >= 4:
        winner = by_joints[0]
        return [s[0] for s in by_joints if s[2] >= max(4, int(winner[2] * 0.5))]

    usable = [s[0] for s in scored if s[1] not in ("accessory", "eyes", "teeth")]
    return usable or [s[0] for s in scored]


def pick_deform_primitive(mesh):
    prims = pick_deform_primitives(mesh)
    if not prims:
        return None
    return max(prims, key=lambda p: int(p.get("vert_count") or 0) * (1 + int(p.get("n_unique_joints") or 0)))


def _slice_list(seq, vs, vc):
    if not seq:
        return []
    return list(seq[vs : vs + vc])


def _subset_prims(mesh, prims):
    """Concatenate selected primitives into a clone. Shares skeleton."""
    if not prims:
        return mesh
    # Whole mesh already
    if len(prims) == 1:
        p = prims[0]
        vs = int(p.get("vert_start") or 0)
        vc = int(p.get("vert_count") or 0)
        if vs == 0 and vc >= len(mesh.positions):
            out = mesh
            extras = dict(mesh.extras)
            extras["deform_source_primitive"] = p.get("name")
            extras["deform_source_primitives"] = [p.get("name")]
            mesh.extras = extras
            return mesh
    m = mesh.clone()
    new_pos, new_local, new_nrm, new_j, new_w, new_uv = [], [], [], [], [], []
    new_sk, new_vn = [], []
    new_idx = []
    new_prims = []
    names = []
    for p in prims:
        vs = int(p.get("vert_start") or 0)
        vc = int(p.get("vert_count") or 0)
        ts = int(p.get("tri_start") or 0)
        tc = int(p.get("tri_count") or 0)
        if vc <= 0 or vs + vc > len(mesh.positions):
            continue
        base = len(new_pos)
        new_pos.extend(mesh.positions[vs : vs + vc])
        new_local.extend(_slice_list(mesh.local_positions, vs, vc))
        new_nrm.extend(_slice_list(mesh.normals, vs, vc))
        new_j.extend(_slice_list(mesh.joints, vs, vc))
        new_w.extend(_slice_list(mesh.weights, vs, vc))
        new_uv.extend(_slice_list(mesh.uvs, vs, vc))
        new_sk.extend(_slice_list(mesh.vertex_skinned, vs, vc))
        new_vn.extend(_slice_list(mesh.vert_node, vs, vc))
        tris = mesh.indices[ts : ts + tc] if tc else []
        tri_start = len(new_idx)
        for a, b, c in tris:
            new_idx.append((a - vs + base, b - vs + base, c - vs + base))
        q = dict(p)
        q["vert_start"] = base
        q["vert_count"] = vc
        q["tri_start"] = tri_start
        q["tri_count"] = len(new_idx) - tri_start
        new_prims.append(q)
        names.append(p.get("name"))
    if not new_pos:
        return mesh
    m.positions = new_pos
    m.local_positions = new_local
    m.normals = new_nrm
    m.joints = new_j
    m.weights = new_w
    m.uvs = new_uv
    m.vertex_skinned = new_sk
    m.vert_node = new_vn
    m.indices = new_idx
    m.primitives = new_prims
    m.extras = dict(mesh.extras)
    m.extras["deform_source_primitive"] = names[0] if len(names) == 1 else "+".join(str(n) for n in names[:6])
    m.extras["deform_source_primitives"] = names
    return m


def deform_mesh(mesh):
    """Clone using body / well-skinned verts. Shares skeleton. Rigid multi-part stays whole."""
    if not getattr(mesh, "has_vertex_skin", False):
        extras = dict(mesh.extras or {})
        extras["deform_source_primitive"] = "all_rigid"
        extras["deform_source_primitives"] = [p.get("name") for p in (mesh.primitives or [])]
        mesh.extras = extras
        return mesh
    prims = pick_deform_primitives(mesh)
    if not prims:
        return mesh
    if len(prims) == len(list(getattr(mesh, "primitives", None) or [])):
        mesh.extras = dict(mesh.extras)
        mesh.extras["deform_source_primitive"] = "all"
        mesh.extras["deform_source_primitives"] = [p.get("name") for p in prims]
        return mesh
    return _subset_prims(mesh, prims)


def bbox_diag(mesh) -> float:
    if not mesh.positions:
        return 0.0
    xs = [p[0] for p in mesh.positions]
    ys = [p[1] for p in mesh.positions]
    zs = [p[2] for p in mesh.positions]
    return vec_len(vec_sub((max(xs), max(ys), max(zs)), (min(xs), min(ys), min(zs))))
