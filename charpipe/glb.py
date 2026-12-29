"""Minimal GLB (glTF 2.0) reader/writer + linear-blend skinning.

Enough for procedural humanoids and TokenHub GLB outputs. FBX is not parsed
here; the Blender backend imports FBX when Blender is installed.

Real-asset rules:
- Unskinned primitives are transformed by their node world matrix (multi-part
  models must not collapse to a blob).
- Skinned primitives stay in bind space (IBM + LBS).
- write_glb copies the source bytes when nothing mutated; otherwise it patches
  POSITION/WEIGHTS in the original BIN. It never rebuilds a textured/animated
  file into a stripped 16-bit mesh.
"""

from __future__ import annotations

import json
import os
import shutil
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
        self.positions = []  # rest display: bind-space if skinned, world if rigid
        self.local_positions = []  # file-local positions (for rigid posing)
        self.normals = []
        self.indices = []  # triangles, int
        self.joints = []  # list of 4 ints
        self.weights = []  # list of 4 floats
        self.uvs = []  # list of (u, v) or empty
        self.vertex_skinned = []  # bool per vertex
        self.vert_node = []  # node index that owns this vertex (rigid parts)
        self.nodes = []  # [{name, parent, translation, rotation, scale, mesh, children}]
        self.skins = []  # [{joints: [nodeIndex], ibm: [16 floats per joint]}]
        self.primitives = []  # [{name, kind, vert_start, vert_count, tri_start, tri_count}]
        self.extras = {}

    @property
    def has_vertex_skin(self):
        if self.vertex_skinned:
            return any(self.vertex_skinned)
        if not self.skins or not self.joints or not self.weights:
            return False
        for js, ws in zip(self.joints, self.weights):
            if any(int(js[k]) != 0 for k in range(4)) or abs(float(ws[0]) - 1.0) > 1e-4 or any(float(ws[k]) for k in (1, 2, 3)):
                return True
        return False

    @property
    def has_skin(self):
        """True only when vertices actually carry joint weights (not a dummy fill)."""
        return self.has_vertex_skin

    @property
    def has_armature(self):
        return bool(self.skins) or any((n.get("name") or "") for n in self.nodes)

    def clone(self):
        m = MeshData()
        m.positions = list(self.positions)
        m.local_positions = list(self.local_positions)
        m.normals = list(self.normals)
        m.indices = list(self.indices)
        m.joints = [tuple(j) for j in self.joints]
        m.weights = [tuple(w) for w in self.weights]
        m.uvs = [tuple(u) for u in self.uvs]
        m.vertex_skinned = list(self.vertex_skinned)
        m.vert_node = list(self.vert_node)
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
    path = os.path.abspath(path)
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"glTF":
        raise ValueError(f"Not a GLB: {path}")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if version != 2:
        raise ValueError(f"Unsupported glTF version {version}")
    offset = 12
    json_chunk = bin_chunk = b""
    bin_file_offset = 0
    while offset + 8 <= len(data):
        clen, ctype = struct.unpack_from("<I4s", data, offset)
        offset += 8
        chunk = data[offset : offset + clen]
        if ctype == b"JSON":
            json_chunk = chunk
        elif ctype == b"BIN\x00":
            bin_chunk = chunk
            bin_file_offset = offset
        offset += clen
    gltf = json.loads(json_chunk.decode("utf-8"))
    m = _mesh_from_gltf(gltf, bin_chunk, bin_file_offset=bin_file_offset)
    m.extras["source_path"] = path
    m.extras["source_size"] = len(data)
    m.extras["glb_bin_file_offset"] = bin_file_offset
    m.extras["mutated"] = False
    anims = gltf.get("animations") or []
    if anims:
        m.extras["animation_names"] = [a.get("name") or f"anim_{i}" for i, a in enumerate(anims)]
        m.extras["animation_count"] = len(anims)
    m.extras["gltf_node_count"] = len(gltf.get("nodes") or [])
    m.extras["gltf_mesh_count"] = len(gltf.get("meshes") or [])
    m.extras["has_images"] = bool(gltf.get("images"))
    m.extras["has_materials"] = bool(gltf.get("materials"))
    return m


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


def _accessor_info(gltf, index, bin_file_offset):
    if index is None:
        return None
    acc = gltf["accessors"][index]
    bv = gltf["bufferViews"][acc["bufferView"]]
    fmt_ch, nbytes = COMPONENT[acc["componentType"]]
    ncomp = NUM_COMP[acc["type"]]
    off = (bv.get("byteOffset") or 0) + (acc.get("byteOffset") or 0)
    stride = bv.get("byteStride") or (nbytes * ncomp)
    return {
        "file_offset": int(bin_file_offset) + int(off),
        "count": int(acc["count"]),
        "componentType": int(acc["componentType"]),
        "type": acc["type"],
        "stride": int(stride),
        "ncomp": ncomp,
    }


def _node_trs(node):
    t = tuple(node.get("translation") or (0.0, 0.0, 0.0))
    r = tuple(node.get("rotation") or (0.0, 0.0, 0.0, 1.0))
    s = tuple(node.get("scale") or (1.0, 1.0, 1.0))
    if "matrix" in node:
        return {"matrix": list(node["matrix"]), "translation": t, "rotation": r, "scale": s, "name": node.get("name") or ""}
    return {"translation": t, "rotation": r, "scale": s, "name": node.get("name") or "", "matrix": None}


def _try_preview_texture(gltf, bin_chunk):
    """First embedded PNG, downsampled. JPEG/WebP stay unused (no decoder in stdlib)."""
    from .pngutil import read_png_bytes, resize_nearest

    for img in gltf.get("images") or []:
        mime = (img.get("mimeType") or "").lower()
        if img.get("bufferView") is None:
            continue
        if mime and "png" not in mime and "image/png" not in mime:
            continue
        bv = gltf["bufferViews"][img["bufferView"]]
        off = bv.get("byteOffset") or 0
        blob = bin_chunk[off : off + (bv.get("byteLength") or 0)]
        if blob[:8] != b"\x89PNG\r\n\x1a\n":
            continue
        try:
            png = read_png_bytes(blob)
            return resize_nearest(png, 256, 256)
        except Exception:
            continue
    return None


def _mesh_from_gltf(gltf, bin_chunk, bin_file_offset=0) -> MeshData:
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

    # Rest-pose worlds so unskinned (rigid) primitives assemble correctly.
    tmp = MeshData()
    tmp.nodes = m.nodes
    worlds = node_world_matrices(tmp, None)

    meshes = gltf.get("meshes") or []
    tex = _try_preview_texture(gltf, bin_chunk)
    if tex:
        m.extras["preview_texture"] = tex
        m.extras["texture_kind"] = "png_embedded"
    else:
        images = gltf.get("images") or []
        if images:
            m.extras["texture_kind"] = "present_but_not_png"
        else:
            m.extras["texture_kind"] = "none"

    # Walk nodes (not the mesh list) so instances and TRS are not dropped.
    for node_i, node in enumerate(m.nodes):
        mi = node.get("mesh")
        if mi is None or not (0 <= int(mi) < len(meshes)):
            continue
        gmesh = meshes[int(mi)]
        mesh_name = gmesh.get("name") or f"mesh_{mi}"
        node_name = node.get("name") or ""
        node_has_skin = node.get("skin") is not None
        for pi, prim in enumerate(gmesh.get("primitives") or []):
            attrs = prim.get("attributes") or {}
            pos = _acc(gltf, bin_chunk, attrs.get("POSITION"))
            if not pos:
                continue
            local = [tuple(p)[:3] for p in pos]
            skinned = "JOINTS_0" in attrs and "WEIGHTS_0" in attrs
            vert_start = len(m.positions)
            m.local_positions.extend(local)
            if skinned:
                m.positions.extend(local)
                m.vertex_skinned.extend([True] * len(local))
            else:
                wmat = worlds[node_i] if node_i < len(worlds) else identity()
                m.positions.extend(transform_point(wmat, p) for p in local)
                m.vertex_skinned.extend([False] * len(local))
            m.vert_node.extend([node_i] * len(local))
            nrm = _acc(gltf, bin_chunk, attrs.get("NORMAL")) if "NORMAL" in attrs else []
            if nrm:
                m.normals.extend(tuple(n)[:3] for n in nrm)
            else:
                m.normals.extend([(0.0, 1.0, 0.0)] * len(local))
            uv = _acc(gltf, bin_chunk, attrs.get("TEXCOORD_0")) if "TEXCOORD_0" in attrs else []
            if uv:
                m.uvs.extend((float(u[0]), float(u[1])) for u in uv)
            else:
                m.uvs.extend([(0.0, 0.0)] * len(local))
            inds = _acc(gltf, bin_chunk, prim.get("indices"))
            tri_start = len(m.indices)
            if inds:
                flat = [int(x) + vert_start for x in inds]
                m.indices.extend(zip(flat[0::3], flat[1::3], flat[2::3]))
            else:
                m.indices.extend(
                    (vert_start + i, vert_start + i + 1, vert_start + i + 2)
                    for i in range(0, len(local) - 2, 3)
                )
            unique_joints = set()
            if skinned:
                js_raw = _acc(gltf, bin_chunk, attrs["JOINTS_0"])
                ws_raw = _acc(gltf, bin_chunk, attrs["WEIGHTS_0"])
                for j, w in zip(js_raw, ws_raw):
                    jt = tuple(int(x) for x in (j[:4] + (0,) * 4)[:4])
                    wt = tuple(float(x) for x in (tuple(w)[:4] + (0.0,) * 4)[:4])
                    m.joints.append(jt)
                    m.weights.append(wt)
                    for k in range(4):
                        if wt[k] > 0.02:
                            unique_joints.add(jt[k])
            else:
                m.joints.extend([(0, 0, 0, 0)] * len(local))
                m.weights.extend([(1.0, 0.0, 0.0, 0.0)] * len(local))
            label = node_name or mesh_name
            if pi:
                label = f"{label}_{pi}"
            kind = classify_part(label) if classify_part(label) != "unknown" else classify_part(mesh_name)
            m.primitives.append({
                "name": label,
                "mesh_name": mesh_name,
                "node_name": node_name,
                "kind": kind,
                "vert_start": vert_start,
                "vert_count": len(local),
                "tri_start": tri_start,
                "tri_count": len(m.indices) - tri_start,
                "gltf_mesh": int(mi),
                "node_index": node_i,
                "vertex_skinned": skinned,
                "n_unique_joints": len(unique_joints),
                "pos_info": _accessor_info(gltf, attrs.get("POSITION"), bin_file_offset),
                "weights_info": _accessor_info(gltf, attrs.get("WEIGHTS_0"), bin_file_offset) if skinned else None,
                "joints_info": _accessor_info(gltf, attrs.get("JOINTS_0"), bin_file_offset) if skinned else None,
            })
            _ = node_has_skin  # retained for honesty notes; vertex_skinned is the source of truth

    if m.positions and not m.joints:
        m.joints = []
        m.weights = []

    for skin in gltf.get("skins") or []:
        joints = list(skin.get("joints") or [])
        ibm_raw = _acc(gltf, bin_chunk, skin.get("inverseBindMatrices")) if skin.get("inverseBindMatrices") is not None else []
        ibm = []
        for row in ibm_raw:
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
        m.skins.append({"joints": joints, "ibm": ibm, "name": skin.get("name") or ""})
    return m


def write_glb(path, mesh: MeshData) -> dict:
    """Write mesh to path. Real assets: copy or patch the original GLB.

    Returns {"mode": "copy"|"patch"|"rebuild"|"copy_fallback", ...}.
    """
    src = (mesh.extras or {}).get("source_path")
    mutated = bool((mesh.extras or {}).get("mutated"))
    if src and os.path.isfile(src):
        if not mutated:
            _copy_src(src, path)
            return {"mode": "copy", "src": src}
        patched = _try_patch_source(src, path, mesh)
        if patched:
            return {"mode": "patch", "src": src}
        _copy_src(src, path)
        mesh.extras["write_fallback"] = "could not patch original GLB; copied input unchanged"
        return {"mode": "copy_fallback", "src": src, "reason": mesh.extras["write_fallback"]}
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
    return {"mode": "rebuild"}


def _copy_src(src, dest):
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copy2(src, dest)


def _try_patch_source(src, dest, mesh: MeshData) -> bool:
    """Patch float POSITION / WEIGHTS accessors in the original BIN. Leave the rest."""
    try:
        with open(src, "rb") as fh:
            data = bytearray(fh.read())
    except OSError:
        return False
    wrote = False
    for prim in mesh.primitives or []:
        vs = int(prim.get("vert_start") or 0)
        vc = int(prim.get("vert_count") or 0)
        wi = prim.get("weights_info")
        if wi and wi.get("componentType") == 5126 and wi.get("type") == "VEC4" and vs + vc <= len(mesh.weights):
            off0 = int(wi["file_offset"])
            stride = int(wi["stride"])
            for i in range(min(vc, int(wi["count"]))):
                w = mesh.weights[vs + i]
                struct.pack_into("<ffff", data, off0 + i * stride, float(w[0]), float(w[1]), float(w[2]), float(w[3]))
            wrote = True
        pi = prim.get("pos_info")
        # Only write bind-space positions back (skinned verts). World-baked rigid
        # positions must not be stuffed into a local accessor.
        if (
            pi
            and pi.get("componentType") == 5126
            and pi.get("type") == "VEC3"
            and prim.get("vertex_skinned")
            and (mesh.extras or {}).get("positions_mutated")
            and vs + vc <= len(mesh.positions)
        ):
            off0 = int(pi["file_offset"])
            stride = int(pi["stride"])
            src_pos = mesh.local_positions if mesh.local_positions else mesh.positions
            for i in range(min(vc, int(pi["count"]))):
                p = src_pos[vs + i]
                struct.pack_into("<fff", data, off0 + i * stride, float(p[0]), float(p[1]), float(p[2]))
            wrote = True
    if not wrote:
        return False
    _copy_src(src, dest)
    with open(dest, "wb") as fh:
        fh.write(data)
    return True


def _pack_f32(seq):
    return b"".join(struct.pack("<f", float(x)) for x in seq)


def _pack_u16(seq):
    return b"".join(struct.pack("<H", int(x) & 0xFFFF) for x in seq)


def _pack_u32(seq):
    return b"".join(struct.pack("<I", int(x) & 0xFFFFFFFF) for x in seq)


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
        max_idx = max(idx_flat) if idx_flat else 0
        if max_idx > 65535:
            iv = add_view(_pack_u32(idx_flat), 34963)
            idx_ctype, idx_count_acc = 5125, len(idx_flat)
        else:
            iv = add_view(_pack_u16(idx_flat), 34963)
            idx_ctype, idx_count_acc = 5123, len(idx_flat)
        idx_acc = len(accessors)
        accessors.append({"bufferView": iv, "componentType": idx_ctype, "count": idx_count_acc, "type": "SCALAR"})
        attrs = {"POSITION": pos_acc, "NORMAL": nrm_acc}
        if mesh.uvs and vs + vc <= len(mesh.uvs) and any(mesh.uvs[vs:vs + vc]):
            uv_flat = [c for uv in mesh.uvs[vs:vs + vc] for c in uv]
            uvv = add_view(_pack_f32(uv_flat), 34962)
            attrs["TEXCOORD_0"] = len(accessors)
            accessors.append({"bufferView": uvv, "componentType": 5126, "count": vc, "type": "VEC2"})
        skinned_slice = mesh.vertex_skinned[vs:vs + vc] if mesh.vertex_skinned else []
        write_skin = mesh.joints and mesh.weights and vs + vc <= len(mesh.joints) and (
            (not skinned_slice) or any(skinned_slice)
        )
        if write_skin:
            js = mesh.joints[vs:vs + vc]
            ws = mesh.weights[vs:vs + vc]
            max_j = max((int(j) for row in js for j in row[:4]), default=0)
            if max_j > 65535:
                jv = add_view(_pack_u32([j for row in js for j in row[:4]]))
                jctype = 5125
            else:
                jv = add_view(_pack_u16([j for row in js for j in row[:4]]))
                jctype = 5123
            attrs["JOINTS_0"] = len(accessors)
            accessors.append({"bufferView": jv, "componentType": jctype, "count": len(js), "type": "VEC4"})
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

    # Extra mesh nodes only for primitives that no existing node already references.
    used_meshes = {n.get("mesh") for n in mesh.nodes if n.get("mesh") is not None}
    if len(gltf_meshes) > 1:
        host = next((i for i, n in enumerate(mesh.nodes) if n.get("mesh") is not None), 0)
        if not gltf_nodes:
            gltf_nodes.append({"name": "root", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]})
            host = 0
        for mi in range(len(gltf_meshes)):
            if mi in used_meshes:
                continue
            node_i = len(gltf_nodes)
            child = {"name": gltf_meshes[mi].get("name") or f"mesh_{mi}", "mesh": mi, "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]}
            if mesh.skins:
                child["skin"] = 0
            gltf_nodes.append(child)
            gltf_nodes[host].setdefault("children", []).append(node_i)

    if not gltf_nodes and gltf_meshes:
        gn = {
            "name": "mesh",
            "mesh": 0,
            "translation": [0, 0, 0],
            "rotation": [0, 0, 0, 1],
            "scale": [1, 1, 1],
        }
        if mesh.skins:
            gn["skin"] = 0
        gltf_nodes.append(gn)

    gltf = {
        "asset": {"version": "2.0", "generator": "charpipe"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
        "meshes": gltf_meshes,
        "nodes": gltf_nodes,
        "scenes": [{"nodes": [i for i, n in enumerate(mesh.nodes) if n.get("parent", -1) < 0] or [0]}],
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


def posed_positions(mesh: MeshData, pose_overrides=None):
    """Rest or posed display positions.

    Skinned verts: linear blend skinning from bind-space positions.
    Rigid verts: transform file-local positions by the (posed) node world matrix.
    """
    pose_overrides = pose_overrides or {}
    worlds = node_world_matrices(mesh, pose_overrides)
    n = len(mesh.positions)
    if n == 0:
        return []

    joint_mats = None
    if mesh.has_vertex_skin and mesh.skins:
        skin = mesh.skins[0]
        joint_nodes = skin["joints"]
        ibms = skin["ibm"]
        joint_mats = []
        for ji, node_i in enumerate(joint_nodes):
            ibm = ibms[ji] if ji < len(ibms) else identity()
            joint_mats.append(mat_mul(worlds[node_i], ibm))

    local = mesh.local_positions if len(mesh.local_positions) == n else mesh.positions
    skinned = mesh.vertex_skinned if len(mesh.vertex_skinned) == n else None
    vnodes = mesh.vert_node if len(mesh.vert_node) == n else None
    out = [None] * n
    for vi in range(n):
        use_lbs = joint_mats is not None and (skinned[vi] if skinned is not None else True)
        if use_lbs:
            p = mesh.positions[vi]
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
                out[vi] = p
            elif abs(wsum - 1.0) > 1e-4:
                out[vi] = vec_scale(acc, 1.0 / wsum)
            else:
                out[vi] = acc
        else:
            ni = vnodes[vi] if vnodes is not None else 0
            if ni < 0 or ni >= len(worlds):
                ni = 0
            out[vi] = transform_point(worlds[ni], local[vi])
    return out


def skin_positions(mesh: MeshData, pose_overrides=None):
    """Back-compat alias for posed_positions."""
    return posed_positions(mesh, pose_overrides)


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
