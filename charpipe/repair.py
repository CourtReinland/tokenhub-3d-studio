"""Bounded local repairs. A change is kept only when the caller sees a better score."""

from __future__ import annotations

from collections import defaultdict

from .bones import LIMB_ROLES, map_bones
from .glb import bind_world_matrices, triangle_normals
from .math3d import closest_on_segment, transform_point, vec_add, vec_len, vec_scale, vec_sub


def normalize_weights(mesh):
    n = 0
    for i, ws in enumerate(mesh.weights):
        w = [max(0.0, float(x)) for x in ws]
        s = sum(w)
        if s <= 1e-8:
            w = [1.0, 0.0, 0.0, 0.0]
            n += 1
        elif abs(s - 1.0) > 1e-4:
            w = [x / s for x in w]
            n += 1
        # keep top 4
        mesh.weights[i] = tuple((w + [0, 0, 0, 0])[:4])
    return n


def inflate_tube_limbs(mesh, *, target_ratio=0.13, max_scale=6.0):
    """Push limb vertices away from their bone axis so thickness/length approaches target_ratio."""
    if not mesh.has_skin:
        return 0
    names = [n.get("name") for n in mesh.nodes]
    roles = map_bones(names)
    worlds = bind_world_matrices(mesh)
    skin = mesh.skins[0]
    joint_nodes = skin["joints"]
    moved = 0
    for role in LIMB_ROLES:
        if role not in roles or roles[role] not in joint_nodes:
            continue
        ji = joint_nodes.index(roles[role])
        node_i = joint_nodes[ji]
        head = transform_point(worlds[node_i], (0, 0, 0))
        kids = mesh.nodes[node_i].get("children") or []
        tail = transform_point(worlds[kids[0]], (0, 0, 0)) if kids else (head[0], head[1] - 0.1, head[2])
        bone_len = vec_len(vec_sub(tail, head)) or 1e-6
        verts = []
        for vi, js in enumerate(mesh.joints):
            ws = mesh.weights[vi]
            best = max(range(4), key=lambda k: ws[k])
            if int(js[best]) != ji or ws[best] < 0.4:
                continue
            verts.append(vi)
        if len(verts) < 4:
            continue
        radii = []
        for vi in verts:
            closest, _ = closest_on_segment(mesh.positions[vi], head, tail)
            radii.append(vec_len(vec_sub(mesh.positions[vi], closest)))
        radii.sort()
        med = radii[len(radii) // 2] or 1e-6
        ratio = (med * 2.0) / bone_len
        if ratio >= target_ratio:
            continue
        scale = min(max_scale, target_ratio / max(ratio, 1e-4))
        # Bounded: never more than max_scale, and lerp 85% of the way.
        scale = 1.0 + 0.85 * (scale - 1.0)
        for vi in verts:
            p = mesh.positions[vi]
            closest, _ = closest_on_segment(p, head, tail)
            radial = vec_sub(p, closest)
            if vec_len(radial) < 1e-8:
                continue
            mesh.positions[vi] = vec_add(closest, vec_scale(radial, scale))
            moved += 1
    if moved:
        mesh.normals = triangle_normals(mesh.positions, mesh.indices)
    return moved


def rebind_candy_wrapper(mesh):
    """If a vertex is weighted 50/50 to two joints that have a joint between them
    in the skeleton, add the in-between joint as the primary influence."""
    if not mesh.has_skin:
        return 0
    parent_of = {i: n.get("parent", -1) for i, n in enumerate(mesh.nodes)}
    skin = mesh.skins[0]
    node_of_joint = skin["joints"]
    joint_of_node = {n: j for j, n in enumerate(node_of_joint)}
    fixed = 0
    for vi, (js, ws) in enumerate(zip(mesh.joints, mesh.weights)):
        pairs = [(int(js[k]), float(ws[k])) for k in range(4) if ws[k] > 0.2]
        if len(pairs) != 2:
            continue
        (j0, w0), (j1, w1) = pairs
        if abs(w0 - 0.5) > 0.2 or abs(w1 - 0.5) > 0.2:
            continue
        n0, n1 = node_of_joint[j0], node_of_joint[j1]
        # walk from n1 up to see if n0 is an ancestor (or vice versa)
        mid = None
        cur = n1
        chain = []
        for _ in range(8):
            p = parent_of.get(cur, -1)
            if p < 0:
                break
            chain.append(p)
            if p == n0:
                mid = chain[0] if chain[0] != n0 else None
                break
            cur = p
        if mid is None:
            cur = n0
            chain = []
            for _ in range(8):
                p = parent_of.get(cur, -1)
                if p < 0:
                    break
                chain.append(p)
                if p == n1:
                    mid = chain[0] if chain[0] != n1 else None
                    break
                cur = p
        if mid is None or mid not in joint_of_node:
            continue
        jm = joint_of_node[mid]
        mesh.joints[vi] = (jm, j0, j1, 0)
        mesh.weights[vi] = (0.7, 0.15, 0.15, 0.0)
        fixed += 1
    return fixed


def weld_close_vertices(mesh, eps=1e-5):
    """Merge positions that sit on top of each other; remap indices. Weights keep the first."""
    key_of = {}
    remap = list(range(len(mesh.positions)))
    new_pos, new_nrm, new_j, new_w = [], [], [], []
    for i, p in enumerate(mesh.positions):
        key = (round(p[0] / eps), round(p[1] / eps), round(p[2] / eps))
        if key in key_of:
            remap[i] = key_of[key]
            continue
        key_of[key] = len(new_pos)
        remap[i] = len(new_pos)
        new_pos.append(p)
        new_nrm.append(mesh.normals[i] if i < len(mesh.normals) else (0, 1, 0))
        if mesh.joints:
            new_j.append(mesh.joints[i])
            new_w.append(mesh.weights[i])
    if len(new_pos) == len(mesh.positions):
        return 0
    mesh.positions = new_pos
    mesh.normals = new_nrm
    mesh.joints = new_j
    mesh.weights = new_w
    new_idx = []
    for a, b, c in mesh.indices:
        a, b, c = remap[a], remap[b], remap[c]
        if len({a, b, c}) == 3:
            new_idx.append((a, b, c))
    dropped = len(mesh.indices) - len(new_idx)
    mesh.indices = new_idx
    return dropped


def smooth_joint_weights(mesh, iterations=1, mix=0.35):
    """Average mixed-influence weights with 1-ring neighbors. Leaves 1-bone verts alone."""
    if not mesh.has_skin or not mesh.indices:
        return 0
    adj = [[] for _ in mesh.positions]
    for a, b, c in mesh.indices:
        adj[a].extend((b, c))
        adj[b].extend((a, c))
        adj[c].extend((a, b))
    changed = 0
    for _ in range(max(1, iterations)):
        new_w = list(mesh.weights)
        for vi, nbrs in enumerate(adj):
            if not nbrs or vi >= len(mesh.weights):
                continue
            if mesh.vertex_skinned and vi < len(mesh.vertex_skinned) and not mesh.vertex_skinned[vi]:
                continue
            ws = [float(x) for x in mesh.weights[vi]]
            if max(ws) > 0.92:
                continue
            js = mesh.joints[vi]
            acc = [0.0, 0.0, 0.0, 0.0]
            n = 0
            for nb in nbrs:
                if nb >= len(mesh.weights):
                    continue
                nws = mesh.weights[nb]
                njs = mesh.joints[nb]
                if njs != js:
                    continue
                for k in range(4):
                    acc[k] += float(nws[k])
                n += 1
            if n < 2:
                continue
            blended = tuple((1.0 - mix) * ws[k] + mix * (acc[k] / n) for k in range(4))
            s = sum(blended) or 1.0
            blended = tuple(x / s for x in blended)
            if any(abs(blended[k] - ws[k]) > 1e-4 for k in range(4)):
                new_w[vi] = blended
                changed += 1
        mesh.weights = new_w
    return changed


NOT_AUTO_REPAIRED = (
    "Hole filling and retopology",
    "Texture / UV / material reconstruction",
    "Animation-track repair",
    "Tube limbs (needs sculpt, or call inflate_tube_limbs explicitly)",
    "Candy-wrapper rebind (opt-in rebind_candy_wrapper)",
    "Bone renaming / re-parenting",
)


def apply_repairs(mesh, *, max_steps=4) -> dict:
    """Conservative default: normalize + 1-ring weight smooth.

    inflate_tube_limbs and rebind_candy_wrapper stay available for fixtures and
    explicit callers. They are not applied automatically on real assets.
    """
    log = []
    n0 = normalize_weights(mesh)
    log.append({"op": "normalize_weights", "changed": n0})
    n1 = smooth_joint_weights(mesh)
    log.append({"op": "smooth_joint_weights", "changed": n1})
    n2 = normalize_weights(mesh)
    log.append({"op": "normalize_weights", "changed": n2})
    mutated = bool(n0 or n1 or n2)
    if mutated:
        mesh.extras = dict(mesh.extras or {})
        mesh.extras["mutated"] = True
    log.append({"skipped": list(NOT_AUTO_REPAIRED)})
    return {
        "steps": log,
        "n_ops": sum(1 for s in log if s.get("changed")),
        "mutated": mutated,
        "not_auto_repaired": list(NOT_AUTO_REPAIRED),
    }
