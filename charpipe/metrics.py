"""Shape, mesh, likeness, deformation, and motion metrics. Missing checks are not_run."""

from __future__ import annotations

from collections import defaultdict

from .bones import BODY_REGIONS, LIMB_ROLES, map_bones
from .glb import bind_world_matrices, node_world_matrices, posed_positions, signed_volume, skin_positions
from .mesh_parts import deform_mesh, detect_length_unit
from .math3d import closest_on_segment, rotation_axis_angle, transform_point, vec_len, vec_sub
from .pngutil import iou_masks, read_png, resize_nearest, silhouette_mask
from .raster import raster_mesh


def _check(name, status, **kw):
    d = {"name": name, "status": status}
    d.update(kw)
    return d


def not_run(name, reason):
    return _check(name, "not_run", reason=reason, pass_=None)


def _weld_remap(positions, eps=1e-5):
    """Map UV-seam duplicate verts (same position, different index) onto one id."""
    key_of = {}
    remap = []
    for p in positions:
        key = (round(p[0] / eps), round(p[1] / eps), round(p[2] / eps))
        if key not in key_of:
            key_of[key] = len(key_of)
        remap.append(key_of[key])
    return remap, len(key_of)


def _prim_slices(mesh):
    prims = list(getattr(mesh, "primitives", None) or [])
    if prims:
        return prims
    return [{
        "vert_start": 0,
        "vert_count": len(mesh.positions),
        "tri_start": 0,
        "tri_count": len(mesh.indices),
    }]


def mesh_defects(mesh) -> dict:
    nvert = len(mesh.positions)
    ntri = len(mesh.indices)
    degenerate = 0
    raw_nonmanifold = 0
    raw_boundary = 0
    index_edges_not_two = 0
    nonmanifold = 0
    boundary = 0
    uv_dups = 0
    used = set()
    # Per primitive so abutting parts (torso vs arm boxes) are not welded into false T-junctions.
    for p in _prim_slices(mesh):
        vs = int(p.get("vert_start") or 0)
        vc = int(p.get("vert_count") or 0) or nvert
        ts = int(p.get("tri_start") or 0)
        tc = int(p.get("tri_count") or 0) or ntri
        pos = mesh.positions[vs : vs + vc]
        tris = mesh.indices[ts : ts + tc]
        local = []
        for a, b, c in tris:
            la, lb, lc = a - vs, b - vs, c - vs
            used.update((a, b, c))
            if not (0 <= la < vc and 0 <= lb < vc and 0 <= lc < vc):
                continue
            if len({la, lb, lc}) < 3:
                degenerate += 1
                continue
            local.append((la, lb, lc))
        raw_edges = defaultdict(int)
        for a, b, c in local:
            for u, v in ((a, b), (b, c), (c, a)):
                key = (u, v) if u < v else (v, u)
                raw_edges[key] += 1
        raw_nonmanifold += sum(1 for c in raw_edges.values() if c >= 3)
        raw_boundary += sum(1 for c in raw_edges.values() if c == 1)
        index_edges_not_two += sum(1 for c in raw_edges.values() if c != 2)
        if not pos:
            continue
        remap, n_welded = _weld_remap(pos)
        uv_dups += max(0, len(pos) - n_welded)
        welded_edges = defaultdict(int)
        for a, b, c in local:
            aa, bb, cc = remap[a], remap[b], remap[c]
            if len({aa, bb, cc}) < 3:
                continue
            for u, v in ((aa, bb), (bb, cc), (cc, aa)):
                key = (u, v) if u < v else (v, u)
                welded_edges[key] += 1
        nonmanifold += sum(1 for c in welded_edges.values() if c >= 3)
        boundary += sum(1 for c in welded_edges.values() if c == 1)
    vol = signed_volume(mesh.positions, mesh.indices)
    isolated = nvert - len(used)
    defects = []
    if degenerate:
        defects.append(f"{degenerate} degenerate triangles")
    if nonmanifold:
        defects.append(f"{nonmanifold} non-manifold edges after spatial weld")
    ok = degenerate == 0 and nonmanifold == 0
    return _check(
        "mesh_topology",
        "PASS" if ok else "FAIL",
        pass_=ok,
        verts=nvert,
        tris=ntri,
        degenerate=degenerate,
        nonmanifold_edges=nonmanifold,
        nonmanifold_edges_raw=raw_nonmanifold,
        index_edges_not_two=index_edges_not_two,
        uv_seam_duplicates=uv_dups,
        boundary_edges=boundary,
        unused_verts=isolated,
        volume=round(vol, 6),
        defects=defects,
        note="UV-seam duplicate vertices are welded by position per primitive; they are not non-manifold. Abutting parts are not fused.",
    )


def limb_thickness(mesh, bone_map=None) -> dict:
    mesh = deform_mesh(mesh)
    names = [n.get("name") or f"node{i}" for i, n in enumerate(mesh.nodes)]
    roles = bone_map or map_bones(names)
    if not mesh.has_skin:
        return not_run("tube_limbs", "No skin/joints on this mesh; cannot assign vertices to bones.")
    worlds = bind_world_matrices(mesh)
    skin = mesh.skins[0]
    joint_nodes = skin["joints"]
    # joint index in skin -> node index
    role_joint = {}
    for role, node_i in roles.items():
        if node_i in joint_nodes:
            role_joint[role] = joint_nodes.index(node_i)

    reports = []
    tube_hits = []
    for role in LIMB_ROLES:
        if role not in role_joint:
            reports.append({"role": role, "status": "not_run", "reason": "bone not found"})
            continue
        ji = role_joint[role]
        node_i = joint_nodes[ji]
        head = transform_point(worlds[node_i], (0, 0, 0))
        kids = mesh.nodes[node_i].get("children") or []
        if kids:
            tail = transform_point(worlds[kids[0]], (0, 0, 0))
        else:
            tail = (head[0], head[1] - 0.1, head[2])
        bone_len = vec_len(vec_sub(tail, head)) or 1e-6
        radii = []
        for vi, js in enumerate(mesh.joints):
            ws = mesh.weights[vi]
            best = max(range(4), key=lambda k: ws[k])
            if int(js[best]) != ji or ws[best] < 0.45:
                continue
            p = mesh.positions[vi]
            closest, _ = closest_on_segment(p, head, tail)
            radii.append(vec_len(vec_sub(p, closest)))
        if len(radii) < 4:
            reports.append({"role": role, "status": "not_run", "reason": "too few skinned verts"})
            continue
        radii.sort()
        med = radii[len(radii) // 2]
        thickness = med * 2.0
        ratio = thickness / bone_len
        # Game-character limbs are typically 0.12–0.35 of bone length. Tubes << 0.08.
        is_tube = ratio < 0.08
        rec = {
            "role": role,
            "status": "FAIL" if is_tube else "PASS",
            "pass_": not is_tube,
            "bone_length": round(bone_len, 4),
            "median_thickness": round(thickness, 4),
            "thickness_ratio": round(ratio, 4),
            "n_verts": len(radii),
        }
        reports.append(rec)
        if is_tube:
            tube_hits.append(role)
    ran = [r for r in reports if r.get("status") in ("PASS", "FAIL")]
    if not ran:
        return not_run("tube_limbs", "No limb bones with enough skinned vertices.")
    ok = not tube_hits
    return _check(
        "tube_limbs",
        "PASS" if ok else "FAIL",
        pass_=ok,
        tube_roles=tube_hits,
        limbs=reports,
    )


def weight_quality(mesh) -> dict:
    mesh = deform_mesh(mesh)
    if not mesh.has_skin:
        return not_run("skin_weights", "No vertex skin weights on this mesh (rigid parts or unskinned).")
    bad_sum = 0
    over_infl = 0
    weak_max = 0
    candy = 0
    n_real = 0
    for i, (js, ws) in enumerate(zip(mesh.joints, mesh.weights)):
        if mesh.vertex_skinned and i < len(mesh.vertex_skinned) and not mesh.vertex_skinned[i]:
            continue
        w = [float(x) for x in ws]
        n_real += 1
        s = sum(w)
        if abs(s - 1.0) > 0.05:
            bad_sum += 1
        infl = sum(1 for x in w if x > 0.02)
        if infl > 4:
            over_infl += 1
        if max(w) < 0.45:
            weak_max += 1
        # candy-wrapper heuristic: two distant influences, almost none on in-between
        if infl == 2 and 0.35 < min([x for x in w if x > 0.02]) < 0.65:
            candy += 1
    if n_real < 4:
        return not_run("skin_weights", "Primitives have no real joint weights.")
    n = max(1, n_real)
    candy_frac = candy / n
    ok = (bad_sum / n) < 0.05 and candy_frac < 0.12
    return _check(
        "skin_weights",
        "PASS" if ok else "FAIL",
        pass_=ok,
        n_weighted_verts=n_real,
        weight_sum_bad=bad_sum,
        over_4_influences=over_infl,
        weak_max_weight=weak_max,
        candy_wrapper_verts=candy,
        candy_wrapper_frac=round(candy_frac, 4),
    )


def likeness_vs_images(positions, indices, ref_images: dict, size=256, loop_views=None) -> dict:
    """ref_images: {view_name: png_path}. Views not in loop_views are held-out."""
    if not ref_images:
        return not_run("likeness", "No reference images provided.")
    loop_views = set(loop_views or ("front", "left"))
    results = []
    for view, path in ref_images.items():
        try:
            png = read_png(path)
        except Exception as e:
            results.append({"view": view, "status": "not_run", "reason": f"could not read PNG: {e}"})
            continue
        png = resize_nearest(png, size, size)
        ref_mask = silhouette_mask(png)
        rast = raster_mesh(positions, indices, view=view if view in ("front", "back", "left", "right", "three_quarter") else "front", size=size)
        iou = iou_masks(ref_mask, rast["mask"])
        held = view not in loop_views
        results.append({
            "view": view,
            "status": "PASS" if iou >= 0.55 else "FAIL",
            "pass_": iou >= 0.55,
            "silhouette_iou": round(iou, 4),
            "held_out": held,
            "kind": "silhouette_only",
        })
    ran = [r for r in results if r.get("status") in ("PASS", "FAIL")]
    if not ran:
        return not_run("likeness", "No reference views could be compared.")
    loop = [r for r in ran if not r.get("held_out")]
    held = [r for r in ran if r.get("held_out")]
    loop_iou = sum(r["silhouette_iou"] for r in loop) / len(loop) if loop else None
    held_iou = sum(r["silhouette_iou"] for r in held) / len(held) if held else None
    ok = all(r["pass_"] for r in ran)
    return _check(
        "likeness",
        "PASS" if ok else "FAIL",
        pass_=ok,
        loop_mean_iou=loop_iou,
        held_out_mean_iou=held_iou,
        views=results,
        note="Silhouette IoU only. Untextured grey renders are not a textured likeness score.",
    )


def _pose_overrides_for_rom(mesh, bone_map):
    """Standard range-of-motion: elbow/knee 90°, shoulder raise, forearm twist."""
    import math

    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    poses = [("rest", {})]

    def rot(role, axis, deg):
        if role not in roles:
            return None
        return {roles[role]: rotation_axis_angle(axis, math.radians(deg))}

    p = rot("forearm.L", (0, 0, 1), 90)
    if p:
        poses.append(("l_elbow_90", p))
    p = rot("shin.L", (0, 0, 1), 90)
    if p:
        poses.append(("l_knee_90", p))
    p = rot("upperarm.L", (0, 0, 1), -90)
    if p:
        poses.append(("l_shoulder_up", p))
    p = rot("forearm.L", (1, 0, 0), 90)
    if p:
        poses.append(("l_forearm_twist", p))
    p = rot("forearm.R", (0, 0, 1), -90)
    if p:
        poses.append(("r_elbow_90", p))
    return poses


def _percentile(vals, p):
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (p / 100.0)
    i = int(k)
    if i + 1 >= len(s):
        return float(s[-1])
    f = k - i
    return float(s[i]) * (1.0 - f) + float(s[i + 1]) * f


def _skinned_vert_count(mesh, node_i, min_w=0.25) -> int:
    if not mesh.has_skin or node_i is None:
        return 0
    joints = mesh.skins[0]["joints"]
    if node_i not in joints:
        return 0
    ji = joints.index(node_i)
    n = 0
    for js, ws in zip(mesh.joints, mesh.weights):
        for k in range(4):
            if int(js[k]) == ji and float(ws[k]) >= min_w:
                n += 1
                break
    return n


def _region_losses(mesh, bone_map, poses) -> dict:
    """Per-body-region volume loss under ROM poses (body mesh verts only)."""
    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    if not mesh.has_skin:
        return {}
    skin = mesh.skins[0]
    role_of_joint = {}
    for role, node_i in roles.items():
        if node_i in skin["joints"]:
            role_of_joint[skin["joints"].index(node_i)] = role
    groups = {region: [] for region in BODY_REGIONS}
    for vi, js in enumerate(mesh.joints):
        ji = int(js[0])
        role = role_of_joint.get(ji, "")
        for region, members in BODY_REGIONS.items():
            if role in members:
                groups[region].append(vi)
                break
    rest = posed_positions(mesh, None)
    out = {}
    for region, vis in groups.items():
        if len(vis) < 8:
            out[region] = {"status": "not_run", "reason": "too few verts"}
            continue
        losses = []
        for pose_name, ov in poses:
            if pose_name == "rest":
                continue
            posed = posed_positions(mesh, ov)
            # AABB volume of the region as a cheap, topology-independent stand-in
            def _aabb_vol(pts):
                if not pts:
                    return 0.0
                xs, ys, zs = zip(*pts)
                return max(1e-12, (max(xs) - min(xs)) * (max(ys) - min(ys)) * (max(zs) - min(zs)))
            v0 = _aabb_vol([rest[i] for i in vis])
            v1 = _aabb_vol([posed[i] for i in vis])
            losses.append(max(0.0, 1.0 - v1 / v0))
        out[region] = {
            "n_verts": len(vis),
            "mean_volume_loss": round(sum(losses) / max(1, len(losses)), 4),
            "worst_volume_loss": round(max(losses) if losses else 0.0, 4),
        }
    return out


def _joint_neighborhood_indices(mesh, node_i, min_w=0.2):
    """Vertex indices influenced by a posed joint, or rigid verts under that node."""
    tagged = []
    if mesh.has_skin and mesh.skins:
        joints = mesh.skins[0]["joints"]
        subtree = set()
        stack = [node_i]
        while stack:
            i = stack.pop()
            if i in subtree:
                continue
            subtree.add(i)
            stack.extend(mesh.nodes[i].get("children") or [])
        jis = {joints.index(n) for n in subtree if n in joints}
        if jis:
            for vi, (js, ws) in enumerate(zip(mesh.joints, mesh.weights)):
                if mesh.vertex_skinned and vi < len(mesh.vertex_skinned) and not mesh.vertex_skinned[vi]:
                    continue
                for k in range(4):
                    if int(js[k]) in jis and float(ws[k]) >= min_w:
                        tagged.append(vi)
                        break
            if tagged:
                return tagged, "vertex_skin"
    # Rigid: verts whose owning node is the posed joint or a descendant.
    subtree = set()
    stack = [node_i]
    while stack:
        i = stack.pop()
        if i in subtree:
            continue
        subtree.add(i)
        stack.extend(mesh.nodes[i].get("children") or [])
    for vi, ni in enumerate(mesh.vert_node or []):
        if ni in subtree:
            tagged.append(vi)
    if tagged:
        return tagged, "rigid_node"
    return [], "none"


def _edge_ratios_near(rest, posed, indices, tagged):
    if not tagged:
        return []
    flag = [False] * len(rest)
    for i in tagged:
        if 0 <= i < len(flag):
            flag[i] = True
    ratios = []
    for a, b, c in indices:
        for u, v in ((a, b), (b, c), (c, a)):
            if not (flag[u] or flag[v]):
                continue
            r0 = vec_len(vec_sub(rest[v], rest[u])) or 1e-8
            r1 = vec_len(vec_sub(posed[v], posed[u]))
            if r1 <= 1e-12:
                ratios.append(99.0)
            else:
                ratios.append(max(r1 / r0, r0 / r1))
    return ratios


def deformation_rom(mesh, bone_map=None, reference_mesh=None) -> dict:
    body = deform_mesh(mesh)
    if not body.has_skin and not body.nodes:
        return not_run("deformation_rom", "Model has no armature/skin; ROM skipped.")
    unit = detect_length_unit(body)
    poses = _pose_overrides_for_rom(body, bone_map)
    if len(poses) <= 1:
        return not_run("deformation_rom", "Could not map elbow/knee/shoulder bones for ROM.")

    unskinned = []
    pose_moved = []
    for name, ov in poses:
        if name == "rest" or not ov:
            continue
        node_i = next(iter(ov.keys()))
        if _skinned_vert_count(body, node_i) < 4:
            unskinned.append(name)

    rest = posed_positions(body, None)
    rest_vol = signed_volume(rest, body.indices) or 1e-8
    pose_rows = []
    worst_vol = 0.0
    worst_stretch = 0.0
    stretch_measured = False
    snap = 0.0
    prev_pos = rest
    ran_poses = []
    for name, ov in poses:
        posed = posed_positions(body, ov)
        vol = signed_volume(posed, body.indices)
        vol_loss = max(0.0, 1.0 - vol / rest_vol)
        stretch = None
        nhood = 0
        if name != "rest" and ov:
            node_i = next(iter(ov.keys()))
            tagged, how = _joint_neighborhood_indices(body, node_i)
            nhood = len(tagged)
            ratios = _edge_ratios_near(rest, posed, body.indices, tagged)
            if ratios:
                stretch = _percentile(ratios, 95)
                stretch_measured = True
                worst_stretch = max(worst_stretch, stretch)
            jumps = [vec_len(vec_sub(posed[i], prev_pos[i])) for i in range(0, len(posed), 8)]
            jmax = max(jumps) if jumps else 0.0
            snap = max(snap, jmax)
            if jmax > 1e-5:
                pose_moved.append(name)
                ran_poses.append(name)
        clip = _limb_aabb_overlap(body, posed, bone_map)
        pose_rows.append({
            "pose": name,
            "volume": round(vol, 6),
            "volume_loss": round(vol_loss, 4),
            "p95_edge_stretch": None if stretch is None else round(stretch, 4),
            "neighborhood_verts": nhood,
            "limb_aabb_overlaps": clip,
        })
        worst_vol = max(worst_vol, vol_loss)
        prev_pos = posed

    regions = _region_losses(body, bone_map, poses)
    ref_row = None
    if reference_mesh is not None and (reference_mesh.has_skin or reference_mesh.skins):
        try:
            ref_regions = _cached_reference_regions(reference_mesh)
            compared = {}
            for region, cand in regions.items():
                ref = ref_regions.get(region) or {}
                if cand.get("status") == "not_run" or ref.get("status") == "not_run":
                    compared[region] = {"status": "not_run"}
                    continue
                compared[region] = {
                    "candidate_mean_loss": cand.get("mean_volume_loss"),
                    "reference_mean_loss": ref.get("mean_volume_loss"),
                    "delta": round((cand.get("mean_volume_loss") or 0) - (ref.get("mean_volume_loss") or 0), 4),
                }
            ref_row = {
                "mode": "per_region_not_bone_for_bone",
                "cached": bool(ref_regions.get("_cached")),
                "regions": compared,
                "note": "Reference is a local yardstick only. FBX exports usually lose driven correctives.",
            }
        except Exception as e:
            ref_row = {"status": "not_run", "reason": str(e)}

    if not pose_moved and not stretch_measured:
        return not_run(
            "deformation_rom",
            "ROM poses did not move neighborhood vertices (unmapped bones or no skin/parenting).",
        )
    # Fail if volume collapses > 25%, p95 neighborhood edges stretch > 2.5x, or a
    # posed bone has almost no skinned verts (candy-wrapper / unbound limb).
    ok = worst_vol < 0.25 and (not stretch_measured or worst_stretch < 2.5)
    if body.has_skin and unskinned:
        ok = False
    return _check(
        "deformation_rom",
        "PASS" if ok else "FAIL",
        pass_=ok,
        rest_volume=round(rest_vol, 6),
        worst_volume_loss=round(worst_vol, 4),
        worst_edge_stretch=round(worst_stretch, 4) if stretch_measured else None,
        stretch_scope="joint_neighborhood",
        max_vertex_jump=round(snap, 4),
        poses_moved=pose_moved,
        unskinned_posed_bones=unskinned if body.has_skin else [],
        length_unit=unit,
        body_primitive=(body.extras or {}).get("deform_source_primitive"),
        regions=regions,
        poses=pose_rows,
        reference=ref_row,
    )


def _cached_reference_regions(reference_mesh) -> dict:
    import json
    import os

    from .config import cache_dir

    src = (reference_mesh.extras or {}).get("source_path")
    path = None
    if src and os.path.isfile(src):
        st = os.stat(src)
        key = f"{os.path.basename(src)}_{st.st_size}_{int(st.st_mtime)}"
        path = os.path.join(cache_dir("ref_profiles"), f"{key}.json")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            data["_cached"] = True
            return data
    ref_body = deform_mesh(reference_mesh)
    ref_poses = _pose_overrides_for_rom(ref_body, None)
    ref_regions = _region_losses(ref_body, None, ref_poses)
    if path:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(ref_regions, f)
        except OSError:
            pass
    return ref_regions


def motion_loop_quality(frame_positions, *, required_poses=None, poses_ran=None, max_jump=None) -> dict:
    """frame_positions: list of list of xyz, one per frame. Last should nearly equal first (in-place loop)."""
    required_poses = tuple(required_poses or ("l_elbow_90", "l_knee_90"))
    ran = set(poses_ran or [])
    if poses_ran is not None:
        missing = [p for p in required_poses if p not in ran]
        if missing:
            return not_run("motion_loop", f"Required poses never ran: {', '.join(missing)}")
    if max_jump is not None and max_jump < 1e-5:
        return not_run("motion_loop", "ROM sequence did not move vertices.")
    if not frame_positions or len(frame_positions) < 4:
        return not_run("motion_loop", "Need at least 4 animation frames (export or local ROM sequence).")
    first, last = frame_positions[0], frame_positions[-1]
    if len(first) != len(last):
        return not_run("motion_loop", "Frame vertex counts differ.")
    diffs = [vec_len(vec_sub(last[i], first[i])) for i in range(0, len(first), 5)]
    loop_gap = sum(diffs) / max(1, len(diffs))
    # foot sliding: vertices with lowest Y should not travel far in XZ if in-place
    def foot_xz(frame):
        ys = [p[1] for p in frame]
        lo = min(ys)
        pts = [p for p in frame if p[1] <= lo + 0.05]
        if not pts:
            return (0.0, 0.0)
        return (sum(p[0] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts))
    f0 = foot_xz(first)
    slides = [vec_len((foot_xz(f)[0] - f0[0], 0.0, foot_xz(f)[1] - f0[1])) for f in frame_positions]
    foot_slide = max(slides) if slides else 0.0
    # snapping: consecutive frame jumps
    snaps = []
    for a, b in zip(frame_positions, frame_positions[1:]):
        snaps.append(max(vec_len(vec_sub(b[i], a[i])) for i in range(0, len(a), 11)))
    max_snap = max(snaps) if snaps else 0.0
    ok = loop_gap < 0.04 and foot_slide < 0.08
    return _check(
        "motion_loop",
        "PASS" if ok else "FAIL",
        pass_=ok,
        loop_gap=round(loop_gap, 4),
        foot_slide=round(foot_slide, 4),
        max_frame_snap=round(max_snap, 4),
        n_frames=len(frame_positions),
    )


def _edge_lengths(positions, indices):
    out = []
    for a, b, c in indices:
        out.append(vec_len(vec_sub(positions[b], positions[a])))
        out.append(vec_len(vec_sub(positions[c], positions[b])))
        out.append(vec_len(vec_sub(positions[a], positions[c])))
    return out


def _limb_aabb_overlap(mesh, posed, bone_map):
    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    if not mesh.has_skin:
        return 0
    groups = {"arm.L": [], "arm.R": [], "leg.L": [], "leg.R": []}
    role_of_joint = {}
    skin = mesh.skins[0]
    for role, node_i in roles.items():
        if node_i in skin["joints"]:
            role_of_joint[skin["joints"].index(node_i)] = role
    for vi, js in enumerate(mesh.joints):
        ji = int(js[0])
        role = role_of_joint.get(ji, "")
        if role.startswith("upperarm.L") or role.startswith("forearm.L") or role.startswith("hand.L"):
            groups["arm.L"].append(posed[vi])
        elif role.startswith("upperarm.R") or role.startswith("forearm.R") or role.startswith("hand.R"):
            groups["arm.R"].append(posed[vi])
        elif role.startswith("thigh.L") or role.startswith("shin.L") or role.startswith("foot.L"):
            groups["leg.L"].append(posed[vi])
        elif role.startswith("thigh.R") or role.startswith("shin.R") or role.startswith("foot.R"):
            groups["leg.R"].append(posed[vi])
    pairs = (("arm.L", "arm.R"), ("leg.L", "leg.R"), ("arm.L", "leg.L"), ("arm.R", "leg.R"))
    hits = 0
    for a, b in pairs:
        if _aabb_overlap(groups[a], groups[b]):
            hits += 1
    return hits


def _aabb_overlap(pa, pb, pad=-0.01):
    if not pa or not pb:
        return False
    def bb(pts):
        xs, ys, zs = zip(*pts)
        return min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)
    a = bb(pa)
    b = bb(pb)
    return not (a[3] < b[0] + pad or b[3] < a[0] + pad or a[4] < b[1] + pad or b[4] < a[1] + pad or a[5] < b[2] + pad or b[5] < a[2] + pad)


def skeleton_quality(mesh, bone_map=None) -> dict:
    """Flag implausible rigs: tiny bones vs height, or almost no skin coverage."""
    if not mesh.nodes:
        return not_run("skeleton_quality", "No nodes.")
    if not mesh.has_skin:
        return not_run(
            "skeleton_quality",
            "No vertex skin / armature skin; rigid node hierarchy only.",
        )
    unit = detect_length_unit(mesh)
    height = float(unit.get("height") or 0.0) or 1.0
    worlds = bind_world_matrices(mesh)
    short = []
    lengths = []
    for i, n in enumerate(mesh.nodes):
        kids = n.get("children") or []
        if not kids:
            continue
        head = transform_point(worlds[i], (0, 0, 0))
        tail = transform_point(worlds[kids[0]], (0, 0, 0))
        length = vec_len(vec_sub(tail, head))
        lengths.append(length)
        if length < 0.008 * height:
            short.append({"name": n.get("name") or f"node{i}", "length": round(length, 5)})
    n_weighted = 0
    if mesh.has_skin:
        for i, ws in enumerate(mesh.weights):
            if mesh.vertex_skinned and i < len(mesh.vertex_skinned) and not mesh.vertex_skinned[i]:
                continue
            if max(float(x) for x in ws) > 0.05:
                n_weighted += 1
    frac = n_weighted / max(1, len(mesh.positions))
    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    reasons = []
    implausible = False
    if mesh.has_skin and frac < 0.12:
        implausible = True
        reasons.append(f"low skin coverage ({frac:.1%} of verts)")
    if len(short) >= 8:
        implausible = True
        reasons.append(f"{len(short)} bones shorter than 0.8% of height")
    if mesh.has_skin and len(roles) < 4:
        reasons.append(f"only {len(roles)} deform roles mapped")
    status = "FAIL" if implausible else "PASS"
    return _check(
        "skeleton_quality",
        status,
        pass_=not implausible,
        implausible=implausible,
        reasons=reasons,
        short_bones=short[:24],
        n_short_bones=len(short),
        skin_coverage=round(frac, 4),
        mapped_roles=sorted(roles.keys()),
        height=round(height, 4),
    )


def overall_score(checks: list) -> dict:
    ran = [c for c in checks if c.get("status") in ("PASS", "FAIL")]
    if not ran:
        return {"score": None, "status": "not_run", "reason": "No checks ran."}
    weights = {
        "tube_limbs": 1.4,
        "mesh_topology": 0.8,
        "skin_weights": 1.1,
        "deformation_rom": 1.4,
        "likeness": 1.0,
        "motion_loop": 0.8,
        "skeleton_quality": 0.9,
    }
    num = den = 0.0
    for c in ran:
        w = weights.get(c["name"], 1.0)
        val = 1.0 if c.get("pass_") else 0.0
        # partial credit from continuous metrics
        if c["name"] == "likeness" and c.get("loop_mean_iou") is not None:
            val = max(0.0, min(1.0, c["loop_mean_iou"]))
        if c["name"] == "tube_limbs" and c.get("limbs"):
            ratios = [x.get("thickness_ratio") for x in c["limbs"] if x.get("thickness_ratio") is not None]
            if ratios:
                # 0.12+ is full credit
                val = max(0.0, min(1.0, (sum(min(r, 0.12) for r in ratios) / len(ratios)) / 0.12))
        if c["name"] == "deformation_rom":
            vl = c.get("worst_volume_loss") or 0
            st = c.get("worst_edge_stretch")
            stretch_term = 1.0 if st is None else max(0.0, min(1.0, 2.5 / max(st, 1.0)))
            val = max(0.0, 1.0 - vl * 2.0) * stretch_term
            if c.get("unskinned_posed_bones"):
                val = min(val, 0.35)
        num += w * val
        den += w
    score = num / den if den else 0.0
    fails = [c["name"] for c in ran if not c.get("pass_")]
    status = "PASS" if score >= 0.7 and not fails else "FAIL"
    return {
        "score": round(score, 4),
        "status": status,
        "failed_checks": fails,
        "n_ran": len(ran),
        "n_not_run": sum(1 for c in checks if c.get("status") == "not_run"),
    }
