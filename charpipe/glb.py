"""Minimal GLB (glTF 2.0) reader/writer + linear-blend skinning.

Enough for procedural humanoids and TokenHub GLB outputs. FBX is not parsed
here; the Blender backend imports FBX when Blender is installed.
"""

from __future__ import annotations

import json
import struct

from .math3d import (
    compose_trs,
    identity,
    invert_trs,
    mat_mul,
    transform_point,
    translation,
    vec_add,
    vec_scale,
)


COMPONENT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
NUM_COMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class MeshData:
    def __init__(self):
        self.positions = []  # list of (x,y,z)
        self.normals = []
        self.indices = []  # triangles, int
        self.joints = []  # list of 4 ints
        self.weights = []  # list of 4 floats
        self.nodes = []  # [{name, parent, translation, rotation, scale, mesh, children}]
        self.skins = []  # [{joints: [nodeIndex], ibm: [16 floats per joint]}]
        self.primitives = []  # [{name, kind, vert_start, vert_count, tri_start, tri_count}]
        self.extras = {}

    @property
    def has_skin(self):
        return bool(self.skins) and bool(self.joints)

    def clone(self):
        m = MeshData()
        m.positions = list(self.positions)
        m.normals = list(self.normals)
        m.indices = list(self.indices)
        m.joints = [tuple(j) for j in self.joints]
        m.weights = [tuple(w) for w in self.weights]
        m.nodes = []
        for n in self.nodes:
            nn = dict(n)
            nn["children"] = list(n.get("children") or [])
            if n.get("translation") is not None:
                nn["translation"] = tuple(n["translation"])
            if n.get("rotation") is not None:
                nn["rotation"] = tuple(n["rotation"])
            if n.get("scale") is not None:
                nn["scale"] = tuple(n["scale"])
            if n.get("matrix"):
                nn["matrix"] = list(n["matrix"])
            m.nodes.append(nn)
        m.skins = []
        for s in self.skins:
            m.skins.append({"joints": list(s["joints"]), "ibm": [list(row) if isinstance(row, (list, tuple)) else row for row in s["ibm"]]})
        m.primitives = [dict(p) for p in (self.primitives or [])]
        m.extras = dict(self.extras)
        return m


def read_glb(path) -> MeshData:
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"glTF":
        raise ValueError(f"Not a GLB: {path}")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if version != 2:
        raise ValueError(f"Unsupported glTF version {version}")
    offset = 12
    json_chunk = bin_chunk = b""
    while offset + 8 <= len(data):
        clen, ctype = struct.unpack_from("<I4s", data, offset)
        offset += 8
        chunk = data[offset : offset + clen]
        offset += clen
        if ctype == b"JSON":
            json_chunk = chunk
        elif ctype == b"BIN\x00":
            bin_chunk = chunk
    gltf = json.loads(json_chunk.decode("utf-8"))
    return _mesh_from_gltf(gltf, bin_chunk)


def _acc(gltf, bin_chunk, index):
    if index is None:
        return []
    acc = gltf["accessors"][index]
    bv = gltf["bufferViews"][acc["bufferView"]]
    fmt_ch, nbytes = COMPONENT[acc["componentType"]]
    ncomp = NUM_COMP[acc["type"]]
    count = acc["count"]
    off = (bv.get("byteOffset") or 0) + (acc.get("byteOffset") or 0)
    stride = bv.get("byteStride") or (nbytes * ncomp)
    out = []
    for i in range(count):
        start = off + i * stride
        vals = struct.unpack_from("<" + fmt_ch * ncomp, bin_chunk, start)
        out.append(vals[0] if ncomp == 1 else vals)
    return out


def _node_trs(node):
    t = tuple(node.get("translation") or (0.0, 0.0, 0.0))
    r = tuple(node.get("rotation") or (0.0, 0.0, 0.0, 1.0))
    s = tuple(node.get("scale") or (1.0, 1.0, 1.0))
    if "matrix" in node:
        return {"matrix": list(node["matrix"]), "translation": t, "rotation": r, "scale": s, "name": node.get("name") or ""}
    return {"translation": t, "rotation": r, "scale": s, "name": node.get("name") or "", "matrix": None}


def _mesh_from_gltf(gltf, bin_chunk) -> MeshData:
    m = MeshData()
    nodes = gltf.get("nodes") or []
    for i, n in enumerate(nodes):
        info = _node_trs(n)
        info["parent"] = -1
        info["children"] = list(n.get("children") or [])
        info["mesh"] = n.get("mesh")
        info["skin"] = n.get("skin")
        m.nodes.append(info)
    for i, n in enumerate(m.nodes):
        for c in n["children"]:
            if 0 <= c < len(m.nodes):
                m.nodes[c]["parent"] = i

    from .mesh_parts import classify_part

    meshes = gltf.get("meshes") or []
    for mi, gmesh in enumerate(meshes):
        mesh_name = gmesh.get("name") or f"mesh_{mi}"
        for pi, prim in enumerate(gmesh.get("primitives") or []):
            attrs = prim.get("attributes") or {}
            pos = _acc(gltf, bin_chunk, attrs.get("POSITION"))
            if not pos:
                continue
            vert_start = len(m.positions)
            m.positions.extend(tuple(p)[:3] for p in pos)
            nrm = _acc(gltf, bin_chunk, attrs.get("NORMAL")) if "NORMAL" in attrs else []
            if nrm:
                m.normals.extend(tuple(n)[:3] for n in nrm)
            else:
                m.normals.extend([(0.0, 1.0, 0.0)] * len(pos))
            inds = _acc(gltf, bin_chunk, prim.get("indices"))
            tri_start = len(m.indices)
            if inds:
                flat = [int(x) + vert_start for x in inds]
                m.indices.extend(zip(flat[0::3], flat[1::3], flat[2::3]))
            else:
                m.indices.extend(
                    (vert_start + i, vert_start + i + 1, vert_start + i + 2)
                    for i in range(0, len(pos) - 2, 3)
                )
            if "JOINTS_0" in attrs and "WEIGHTS_0" in attrs:
                m.joints.extend(
                    tuple(int(x) for x in j[:4]) + (0,) * (4 - len(j))
                    for j in _acc(gltf, bin_chunk, attrs["JOINTS_0"])
                )
                m.weights.extend(
                    tuple(float(x) for x in w[:4]) + (0.0,) * (4 - len(w))
                    for w in _acc(gltf, bin_chunk, attrs["WEIGHTS_0"])
                )
            else:
                m.joints.extend([(0, 0, 0, 0)] * len(pos))
                m.weights.extend([(1.0, 0.0, 0.0, 0.0)] * len(pos))
            pname = mesh_name if pi == 0 else f"{mesh_name}_{pi}"
            m.primitives.append({
                "name": pname,
                "kind": classify_part(pname),
                "vert_start": vert_start,
                "vert_count": len(pos),
                "tri_start": tri_start,
                "tri_count": len(m.indices) - tri_start,
                "gltf_mesh": mi,
            })
    if m.positions and not m.joints:
        m.joints = []
        m.weights = []
    elif m.joints and not any(any(j) for j in m.joints) and not any(
        w[0] != 1.0 or w[1] or w[2] or w[3] for w in m.weights
    ):
        # All primitives were unskinned placeholders
        if not gltf.get("skins"):
            m.joints = []
            m.weights = []

    for skin in gltf.get("skins") or []:
        joints = list(skin.get("joints") or [])
        ibm_raw = _acc(gltf, bin_chunk, skin.get("inverseBindMatrices")) if skin.get("inverseBindMatrices") is not None else []
        ibm = []
        for row in ibm_raw:
            # glTF MAT4 is column-major. Convert to our row-major 4x4.
            cm = list(row)
            rm = [
                cm[0], cm[4], cm[8], cm[12],
                cm[1], cm[5], cm[9], cm[13],
                cm[2], cm[6], cm[10], cm[14],
                cm[3], cm[7], cm[11], cm[15],
            ]
            ibm.append(rm)
        if not ibm:
            ibm = [identity() for _ in joints]
        m.skins.append({"joints": joints, "ibm": ibm})
    return m


def write_glb(path, mesh: MeshData) -> None:
    gltf, blob = _gltf_from_mesh(mesh)
    js = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(js) % 4:
        js += b" "
    while len(blob) % 4:
        blob += b"\x00"
    length = 12 + 8 + len(js) + 8 + len(blob)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, length))
        f.write(struct.pack("<I4s", len(js), b"JSON"))
        f.write(js)
        f.write(struct.pack("<I4s", len(blob), b"BIN\x00"))
        f.write(blob)


def _pack_f32(seq):
    return b"".join(struct.pack("<f", float(x)) for x in seq)


def _pack_u16(seq):
    return b"".join(struct.pack("<H", int(x)) for x in seq)


def _gltf_from_mesh(mesh: MeshData):
    blob = bytearray()
    accessors = []
    views = []

    def add_view(data, target=None):
        off = len(blob)
        blob.extend(data)
        while len(blob) % 4:
            blob.append(0)
        view = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target is not None:
            view["target"] = target
        views.append(view)
        return len(views) - 1

    nrm_all = mesh.normals or [(0.0, 1.0, 0.0)] * len(mesh.positions)
    prims = list(mesh.primitives or [])
    if not prims:
        prims = [{
            "name": "mesh_0",
            "vert_start": 0,
            "vert_count": len(mesh.positions),
            "tri_start": 0,
            "tri_count": len(mesh.indices),
        }]

    gltf_meshes = []
    for prim in prims:
        vs = int(prim.get("vert_start") or 0)
        vc = int(prim.get("vert_count") or 0) or len(mesh.positions)
        ts = int(prim.get("tri_start") or 0)
        tc = int(prim.get("tri_count") or 0) or len(mesh.indices)
        pos = mesh.positions[vs:vs + vc]
        nrm = nrm_all[vs:vs + vc]
        tris = mesh.indices[ts:ts + tc]
        idx_flat = [i - vs for tri in tris for i in tri]
        pos_flat = [c for p in pos for c in p]
        vmin = [min(p[i] for p in pos) for i in range(3)] if pos else [0, 0, 0]
        vmax = [max(p[i] for p in pos) for i in range(3)] if pos else [0, 0, 0]
        pv = add_view(_pack_f32(pos_flat), 34962)
        pos_acc = len(accessors)
        accessors.append({"bufferView": pv, "componentType": 5126, "count": len(pos), "type": "VEC3", "min": vmin, "max": vmax})
        nv = add_view(_pack_f32([c for n in nrm for c in n]), 34962)
        nrm_acc = len(accessors)
        accessors.append({"bufferView": nv, "componentType": 5126, "count": len(nrm), "type": "VEC3"})
        iv = add_view(_pack_u16(idx_flat), 34963)
        idx_acc = len(accessors)
        accessors.append({"bufferView": iv, "componentType": 5123, "count": len(idx_flat), "type": "SCALAR"})
        attrs = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if mesh.joints and mesh.weights and vs + vc <= len(mesh.joints):
            js = mesh.joints[vs:vs + vc]
            ws = mesh.weights[vs:vs + vc]
            jv = add_view(_pack_u16([j for row in js for j in row[:4]]))
            attrs["JOINTS_0"] = len(accessors)
            accessors.append({"bufferView": jv, "componentType": 5123, "count": len(js), "type": "VEC4"})
            wv = add_view(_pack_f32([w for row in ws for w in row[:4]]))
            attrs["WEIGHTS_0"] = len(accessors)
            accessors.append({"bufferView": wv, "componentType": 5126, "count": len(ws), "type": "VEC4"})
        gltf_meshes.append({
            "name": prim.get("name") or "mesh",
            "primitives": [{"attributes": attrs, "indices": idx_acc, "mode": 4}],
        })

    ibm_acc = None
    if mesh.skins:
        flats = []
        for row in mesh.skins[0]["ibm"]:
            rm = list(row)
            cm = [
                rm[0], rm[4], rm[8], rm[12],
                rm[1], rm[5], rm[9], rm[13],
                rm[2], rm[6], rm[10], rm[14],
                rm[3], rm[7], rm[11], rm[15],
            ]
            flats.extend(cm)
        ibv = add_view(_pack_f32(flats))
        ibm_acc = len(accessors)
        accessors.append({"bufferView": ibv, "componentType": 5126, "count": len(mesh.skins[0]["joints"]), "type": "MAT4"})

    gltf_nodes = []
    for n in mesh.nodes:
        gn = {"name": n.get("name") or ""}
        if n.get("children"):
            gn["children"] = list(n["children"])
        gn["translation"] = list(n.get("translation") or (0, 0, 0))
        gn["rotation"] = list(n.get("rotation") or (0, 0, 0, 1))
        gn["scale"] = list(n.get("scale") or (1, 1, 1))
        if n.get("mesh") is not None:
            gn["mesh"] = n["mesh"]
        if n.get("skin") is not None:
            gn["skin"] = n["skin"]
        gltf_nodes.append(gn)

    # Extra mesh nodes so every primitive is reachable (skinned characters).
    if len(gltf_meshes) > 1:
        host = next((i for i, n in enumerate(mesh.nodes) if n.get("mesh") is not None), 0)
        for mi in range(len(gltf_meshes)):
            if mi == 0 and gltf_nodes and "mesh" in gltf_nodes[host]:
                gltf_nodes[host]["mesh"] = 0
                if mesh.skins:
                    gltf_nodes[host]["skin"] = 0
                continue
            node_i = len(gltf_nodes)
            child = {"name": gltf_meshes[mi].get("name") or f"mesh_{mi}", "mesh": mi, "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}
            if mesh.skins:
                child["skin"] = 0
            gltf_nodes.append(child)
            gltf_nodes[host].setdefault("children", []).append(node_i)

    gltf = {
        "asset": {"version": "2.0", "generator": "charpipe"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
        "meshes": gltf_meshes,
        "nodes": gltf_nodes,
        "scenes": [{"nodes": [i for i, n in enumerate(mesh.nodes) if n.get("parent", -1) < 0]}],
        "scene": 0,
    }
    if mesh.skins:
        gltf["skins"] = [{"joints": mesh.skins[0]["joints"], "inverseBindMatrices": ibm_acc}]
        for gn in gltf_nodes:
            if "mesh" in gn and "skin" not in gn:
                gn["skin"] = 0
    return gltf, bytes(blob)


def node_world_matrices(mesh: MeshData, pose_overrides=None):
    """pose_overrides: {node_index or name: extra 4x4 local rotation to apply}."""
    pose_overrides = pose_overrides or {}
    worlds = [identity() for _ in mesh.nodes]
    visited = [False] * len(mesh.nodes)

    def local_of(i):
        n = mesh.nodes[i]
        if n.get("matrix"):
            loc = list(n["matrix"])
        else:
            loc = compose_trs(n.get("translation") or (0, 0, 0), n.get("rotation") or (0, 0, 0, 1), n.get("scale") or (1, 1, 1))
        extra = pose_overrides.get(i) or pose_overrides.get(n.get("name"))
        if extra is not None:
            loc = mat_mul(loc, extra)
        return loc

    def rec(i, parent_world):
        if visited[i]:
            return
        visited[i] = True
        worlds[i] = mat_mul(parent_world, local_of(i))
        for c in mesh.nodes[i].get("children") or []:
            rec(c, worlds[i])

    for i, n in enumerate(mesh.nodes):
        if n.get("parent", -1) < 0:
            rec(i, identity())
    for i in range(len(mesh.nodes)):
        if not visited[i]:
            rec(i, identity())
    return worlds


def bind_world_matrices(mesh: MeshData):
    return node_world_matrices(mesh, None)


def skin_positions(mesh: MeshData, pose_overrides=None):
    """Linear blend skinning. Returns posed vertex positions."""
    if not mesh.has_skin:
        worlds = node_world_matrices(mesh, pose_overrides)
        # unskinned: transform by first mesh node if any
        mesh_node = next((i for i, n in enumerate(mesh.nodes) if n.get("mesh") is not None), 0)
        m = worlds[mesh_node] if worlds else identity()
        return [transform_point(m, p) for p in mesh.positions]

    skin = mesh.skins[0]
    worlds = node_world_matrices(mesh, pose_overrides)
    joint_nodes = skin["joints"]
    ibms = skin["ibm"]
    joint_mats = []
    for ji, node_i in enumerate(joint_nodes):
        ibm = ibms[ji] if ji < len(ibms) else identity()
        joint_mats.append(mat_mul(worlds[node_i], ibm))

    out = []
    for vi, p in enumerate(mesh.positions):
        js = mesh.joints[vi] if vi < len(mesh.joints) else (0, 0, 0, 0)
        ws = mesh.weights[vi] if vi < len(mesh.weights) else (1.0, 0, 0, 0)
        acc = (0.0, 0.0, 0.0)
        wsum = 0.0
        for k in range(4):
            w = float(ws[k])
            if w <= 1e-8:
                continue
            j = int(js[k])
            if j < 0 or j >= len(joint_mats):
                continue
            tp = transform_point(joint_mats[j], p)
            acc = vec_add(acc, vec_scale(tp, w))
            wsum += w
        if wsum <= 1e-8:
            out.append(p)
        elif abs(wsum - 1.0) > 1e-4:
            out.append(vec_scale(acc, 1.0 / wsum))
        else:
            out.append(acc)
    return out


def triangle_normals(positions, indices):
    from .math3d import vec_cross, vec_norm, vec_sub

    nrms = [(0.0, 0.0, 0.0)] * len(positions)
    nrms = [list(x) for x in nrms]
    for a, b, c in indices:
        e1 = vec_sub(positions[b], positions[a])
        e2 = vec_sub(positions[c], positions[a])
        n = vec_cross(e1, e2)
        for i in (a, b, c):
            nrms[i][0] += n[0]
            nrms[i][1] += n[1]
            nrms[i][2] += n[2]
    return [vec_norm(tuple(n)) for n in nrms]


def signed_volume(positions, indices) -> float:
    """Mesh volume via signed tetrahedra at origin."""
    v = 0.0
    for a, b, c in indices:
        ax, ay, az = positions[a]
        bx, by, bz = positions[b]
        cx, cy, cz = positions[c]
        v += ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)
    return abs(v) / 6.0
