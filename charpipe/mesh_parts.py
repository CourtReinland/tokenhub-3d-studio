"""Classify multi-mesh characters (body / clothes / hair / eyes / teeth / accessories).

Deformation scoring uses the body mesh and skips rigid accessories. FBX files that
arrive in centimeters are detected from bounding-box height; ratios stay unitless.
"""

from __future__ import annotations

from .math3d import vec_len, vec_sub

ACCESSORY_TOKENS = (
    "acc", "accessory", "glass", "glasses", "hat", "cap", "weapon", "prop",
    "bag", "jewel", "earring", "horn", "wing", "tail_cloth", "buckle",
)
CLOTHES_TOKENS = (
    "cloth", "shirt", "pant", "dress", "jacket", "coat", "shoe", "boot",
    "sock", "glove", "skirt", "hoodie", "bottom", "top_", "outfit",
)
HAIR_TOKENS = ("hair", "brow", "lash", "beard", "mustache", "bang")
EYE_TOKENS = ("eye", "iris", "pupil", "sclera", "cornea")
TEETH_TOKENS = ("tooth", "teeth", "gum", "tongue", "mouth_in")
BODY_TOKENS = ("body", "skin", "flesh", "character", "avatar", "mesh_body", "geo_body")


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


def pick_deform_primitive(mesh) -> dict | None:
    """Prefer an explicit body mesh; else the largest non-accessory primitive."""
    prims = list(getattr(mesh, "primitives", None) or [])
    if not prims:
        return None
    bodies = [p for p in prims if p.get("kind") == "body"]
    if bodies:
        return max(bodies, key=lambda p: int(p.get("vert_count") or 0))
    usable = [p for p in prims if p.get("kind") not in ("accessory", "eyes", "teeth")]
    pool = usable or prims
    return max(pool, key=lambda p: int(p.get("vert_count") or 0))


def deform_mesh(mesh):
    """Clone using only the body (or largest non-accessory) verts. Shares skeleton."""
    prim = pick_deform_primitive(mesh)
    if not prim:
        return mesh
    vs = int(prim.get("vert_start") or 0)
    vc = int(prim.get("vert_count") or 0)
    ts = int(prim.get("tri_start") or 0)
    tc = int(prim.get("tri_count") or 0)
    if vc <= 0 or vc >= len(mesh.positions):
        # whole mesh already
        if vs == 0 and vc == len(mesh.positions):
            return mesh
    if vc <= 0 or vs + vc > len(mesh.positions):
        return mesh
    m = mesh.clone()
    m.positions = list(mesh.positions[vs : vs + vc])
    m.normals = list(mesh.normals[vs : vs + vc]) if mesh.normals else []
    m.joints = list(mesh.joints[vs : vs + vc]) if mesh.joints else []
    m.weights = list(mesh.weights[vs : vs + vc]) if mesh.weights else []
    tris = mesh.indices[ts : ts + tc] if tc else mesh.indices
    m.indices = [(a - vs, b - vs, c - vs) for a, b, c in tris]
    m.primitives = [{
        "name": prim.get("name") or "body",
        "kind": "body",
        "vert_start": 0,
        "vert_count": len(m.positions),
        "tri_start": 0,
        "tri_count": len(m.indices),
    }]
    m.extras = dict(mesh.extras)
    m.extras["deform_source_primitive"] = prim.get("name")
    return m


def bbox_diag(mesh) -> float:
    if not mesh.positions:
        return 0.0
    xs = [p[0] for p in mesh.positions]
    ys = [p[1] for p in mesh.positions]
    zs = [p[2] for p in mesh.positions]
    return vec_len(vec_sub((max(xs), max(ys), max(zs)), (min(xs), min(ys), min(zs))))
