"""Runs INSIDE Blender 5.x: import, anatomical pose, Workbench render, animation sample.

Invoked as: blender --factory-startup -b --python analyze.py -- args.json

Compatible with Blender 5.0–5.3 (EEVEE renamed, EEVEE_NEXT gone; Workbench is
BLENDER_WORKBENCH). Cycles remains CYCLES. Avoid 4.x-only EEVEE_NEXT.
"""
from __future__ import annotations

import json
import math
import os
import sys

import bpy
from mathutils import Matrix, Vector, Quaternion, Euler


def _args_path():
    if "--" in sys.argv:
        i = sys.argv.index("--")
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    raise SystemExit("missing args json")


def _ensure_charpipe(repo_root):
    if repo_root and repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def _clear_scene():
    # Do not read_factory_settings: that can unload the bundled glTF importer.
    # --factory-startup already gave a clean scene; drop the default cube.
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def _import(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        try:
            bpy.ops.wm.obj_import(filepath=path)
        except Exception:
            bpy.ops.import_scene.obj(filepath=path)
    elif ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=path)
    else:
        raise RuntimeError(f"unsupported import {ext}")


def _armatures():
    return [o for o in bpy.data.objects if o.type == "ARMATURE"]


def _skinned_meshes():
    out = []
    for o in bpy.data.objects:
        if o.type != "MESH":
            continue
        if any(m.type == "ARMATURE" for m in o.modifiers):
            out.append(o)
    return out


def _all_meshes():
    return [o for o in bpy.data.objects if o.type == "MESH"]


def _reset_pose(arm):
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def _bone_head_world(arm, pb):
    return arm.matrix_world @ pb.matrix.to_translation()


def _bone_tail_world(arm, pb):
    return arm.matrix_world @ pb.tail


def _map_roles(arm):
    from charpipe.bones import map_bones

    names = [b.name for b in arm.data.bones]
    idx = map_bones(names)
    # role -> pose bone
    out = {}
    for role, i in idx.items():
        if 0 <= i < len(names):
            name = names[i]
            if name in arm.pose.bones:
                out[role] = arm.pose.bones[name]
    return out


def _apply_world_axis_rotation(arm, pb, axis_world, radians):
    """Rotate pose bone around a world-space axis through its head (right-hand)."""
    axis_world = Vector(axis_world).normalized()
    # Pose-bone matrix is armature space. Convert world axis into bone local.
    mw = arm.matrix_world @ pb.matrix
    rot3 = mw.to_3x3()
    try:
        axis_local = rot3.inverted() @ axis_world
    except Exception:
        axis_local = rot3.transposed() @ axis_world
    if axis_local.length < 1e-8:
        return False
    q = Quaternion(axis_local.normalized(), radians)
    pb.rotation_mode = "QUATERNION"
    pb.rotation_quaternion = q @ pb.rotation_quaternion
    return True


def _depsgraph():
    return bpy.context.evaluated_depsgraph_get()


def _evaluated_positions(meshes):
    dg = _depsgraph()
    pts = []
    for obj in meshes:
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        mw = obj.matrix_world
        for v in me.vertices:
            pts.append(tuple(mw @ v.co))
        ev.to_mesh_clear()
    return pts


def _evaluated_mesh_arrays(meshes):
    """positions, edges (pairs of vertex indices into the concatenated array)."""
    dg = _depsgraph()
    pts = []
    edges = []
    groups = []  # per-mesh vertex-group name -> local indices, shifted
    for obj in meshes:
        base = len(pts)
        ev = obj.evaluated_get(dg)
        me = ev.to_mesh()
        mw = obj.matrix_world
        for v in me.vertices:
            pts.append(tuple(mw @ v.co))
        for e in me.edges:
            edges.append((base + e.vertices[0], base + e.vertices[1]))
        gmap = {}
        # vertex groups live on the original object
        name_of = {g.index: g.name for g in obj.vertex_groups}
        src = obj.data
        if src and src.vertices and obj.vertex_groups:
            for vi, v in enumerate(src.vertices):
                for g in v.groups:
                    gn = name_of.get(g.group)
                    if not gn:
                        continue
                    gmap.setdefault(gn, []).append(base + vi)
        groups.append(gmap)
        ev.to_mesh_clear()
    merged = {}
    for gmap in groups:
        for k, vis in gmap.items():
            merged.setdefault(k, []).extend(vis)
    return pts, edges, merged


def _bbox(pts):
    xs, ys, zs = zip(*pts)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _look_at(cam_obj, location, target, up=(0.0, 1.0, 0.0)):
    loc = Vector(location)
    tgt = Vector(target)
    direction = tgt - loc
    if direction.length < 1e-8:
        cam_obj.location = loc
        return
    z = -direction.normalized()  # camera looks down local -Z
    upv = Vector(up).normalized()
    if abs(z.dot(upv)) > 0.92:
        upv = Vector((1.0, 0.0, 0.0))
        if abs(z.dot(upv)) > 0.92:
            upv = Vector((0.0, 0.0, 1.0))
    x = upv.cross(z)
    if x.length < 1e-8:
        x = Vector((0.0, 1.0, 0.0)).cross(z)
    x.normalize()
    y = z.cross(x).normalized()
    mat = Matrix((
        (x.x, y.x, z.x, loc.x),
        (x.y, y.y, z.y, loc.y),
        (x.z, y.z, z.z, loc.z),
        (0.0, 0.0, 0.0, 1.0),
    ))
    cam_obj.matrix_world = mat


def _has_image_textures():
    for img in bpy.data.images:
        try:
            if img.users and img.size[0] > 1 and img.size[1] > 1:
                return True
        except Exception:
            continue
    return False


def _setup_workbench(scene, mode="texture", size=256):
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    try:
        w, h = size
        scene.render.resolution_x = int(w)
        scene.render.resolution_y = int(h)
    except (TypeError, ValueError):
        scene.render.resolution_x = int(size)
        scene.render.resolution_y = int(size)
    scene.render.resolution_percentage = 100
    try:
        scene.render.dither_intensity = 0.0
    except Exception:
        pass
    sh = scene.display.shading
    # No harsh shadows/cavity. Grey + pose close-ups use STUDIO so form reads;
    # textured rest panels stay FLAT so likeness lighting is even. Human-facing
    # motion/turntable previews use STUDIO + texture on an opaque grey ground.
    sh.show_shadows = False
    sh.show_specular_highlight = False
    sh.show_cavity = False
    try:
        # Camera-space by default. World-locked studio light turns the far
        # side of a turntable into a silhouette.
        sh.use_world_space_lighting = False
        sh.studiolight_intensity = 1.0
        sh.studiolight_rotate_z = 0.0
    except Exception:
        pass
    if mode == "silhouette":
        sh.light = "FLAT"
        sh.color_type = "SINGLE"
        sh.single_color = (1.0, 1.0, 1.0)
        scene.render.film_transparent = True
    elif mode == "grey":
        sh.light = "STUDIO"
        sh.color_type = "SINGLE"
        sh.single_color = (0.72, 0.74, 0.78)
        sh.show_specular_highlight = True
        try:
            sh.use_world_space_lighting = False
            sh.studiolight_intensity = 1.6
        except Exception:
            pass
    elif mode == "vertex":
        sh.light = "FLAT"
        sh.color_type = "VERTEX"
    elif mode == "pose":
        sh.light = "STUDIO"
        sh.show_specular_highlight = True
        try:
            sh.use_world_space_lighting = False
            sh.studiolight_intensity = 1.6
            sh.studiolight_rotate_z = 0.0
        except Exception:
            pass
        if _has_image_textures():
            sh.color_type = "TEXTURE"
        else:
            sh.color_type = "MATERIAL"
    elif mode == "preview":
        from charpipe.preview import (
            PREVIEW_BG,
            PREVIEW_STUDIO_EXPOSURE,
            PREVIEW_STUDIO_INTENSITY,
            PREVIEW_STUDIO_ROTATE_Z,
            PREVIEW_STUDIO_WORLD_SPACE,
        )

        sh.light = "STUDIO"
        sh.show_specular_highlight = True
        sh.show_shadows = False
        try:
            sh.use_world_space_lighting = bool(PREVIEW_STUDIO_WORLD_SPACE)
            sh.studiolight_intensity = float(PREVIEW_STUDIO_INTENSITY)
            sh.studiolight_rotate_z = float(PREVIEW_STUDIO_ROTATE_Z)
        except Exception:
            pass
        if _has_image_textures():
            sh.color_type = "TEXTURE"
        else:
            sh.color_type = "MATERIAL"
        scene.render.film_transparent = False
        try:
            scene.view_settings.view_transform = "Standard"
            scene.view_settings.look = "None"
            scene.view_settings.exposure = float(PREVIEW_STUDIO_EXPOSURE)
        except Exception:
            pass
        try:
            scene.render.image_settings.color_mode = "RGB"
        except Exception:
            pass
        try:
            scene.display.render_aa = "8"
        except Exception:
            pass
        world = scene.world
        if world is None:
            world = bpy.data.worlds.new("charpipe_preview")
            scene.world = world
        try:
            world.use_nodes = False
        except Exception:
            pass
        world.color = tuple(PREVIEW_BG)
    else:
        sh.light = "FLAT"
        if mode == "texture" and _has_image_textures():
            sh.color_type = "TEXTURE"
        else:
            sh.color_type = "MATERIAL"


def _frame_ortho_camera(scene, cam_obj, pts, look_dir, up, target=None, pad=1.32):
    mn, mx = _bbox(pts)
    center = Vector(((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5))
    if target is not None:
        center = Vector(target)
    extent = max(mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2], 0.05)
    look = Vector(look_dir).normalized()
    upv = Vector(up).normalized()
    dist = extent * 2.4
    loc = center - look * dist
    _look_at(cam_obj, loc, center, upv)
    cam = cam_obj.data
    cam.type = "ORTHO"
    cam.clip_start = 0.01
    cam.clip_end = 10000.0
    # Project pts onto camera right/up to preserve aspect (square sensor).
    right = look.cross(upv)
    if right.length < 1e-6:
        right = Vector((1.0, 0.0, 0.0))
    right.normalize()
    true_up = right.cross(look).normalized()
    us, vs = [], []
    for p in pts:
        r = Vector(p) - center
        us.append(r.dot(right))
        vs.append(r.dot(true_up))
    span = max(max(us) - min(us), max(vs) - min(vs), 0.05) * float(pad)
    cam.ortho_scale = span
    scene.camera = cam_obj


def _apply_ortho_camera(scene, cam_obj, look_dir, up, center, ortho_scale):
    """Place a locked ortho camera (center + scale already planned)."""
    look = Vector(look_dir).normalized()
    upv = Vector(up).normalized()
    center = Vector(center)
    scale = max(float(ortho_scale), 0.05)
    loc = center - look * (scale * 2.4)
    _look_at(cam_obj, loc, center, upv)
    cam = cam_obj.data
    cam.type = "ORTHO"
    cam.clip_start = 0.01
    cam.clip_end = 10000.0
    cam.ortho_scale = scale
    scene.camera = cam_obj


def _set_frame_float(scene, t):
    from charpipe.preview import split_frame

    whole, sub = split_frame(t)
    scene.frame_set(whole, subframe=sub)


def _sync_scene_animation(scene):
    """Keep the imported clip's frame range (do not bake factory 1–250)."""
    actions = list(bpy.data.actions)
    if not actions:
        return
    a = actions[0]
    try:
        scene.frame_start = int(round(float(a.frame_range[0])))
        scene.frame_end = int(round(float(a.frame_range[1])))
    except Exception:
        pass


def _export_glb(path):
    _sync_scene_animation(bpy.context.scene)
    kwargs = dict(filepath=path, export_format="GLB", export_skins=True, export_animations=True)
    try:
        bpy.ops.export_scene.gltf(export_frame_range=True, **kwargs)
    except TypeError:
        bpy.ops.export_scene.gltf(**kwargs)


def _render_png(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    return path


def _set_stretch_colors(meshes, rest_pts, posed_pts, rest_edges, vis):
    """Color neighborhood verts by local edge stretch; rigid child motion stays cool."""
    vis_set = set(vis or [])
    heat = [0.0] * len(rest_pts)
    for a, b in rest_edges:
        if a not in vis_set and b not in vis_set:
            continue
        if a >= len(rest_pts) or b >= len(rest_pts) or a >= len(posed_pts) or b >= len(posed_pts):
            continue
        r0 = (Vector(rest_pts[b]) - Vector(rest_pts[a])).length
        if r0 < 1e-5:
            continue
        r1 = (Vector(posed_pts[b]) - Vector(posed_pts[a])).length
        s = (max(r1 / r0, r0 / max(r1, 1e-12)) - 1.0)
        if s > heat[a]:
            heat[a] = s
        if s > heat[b]:
            heat[b] = s
    i = 0
    for obj in meshes:
        me = obj.data
        if "heat" not in me.color_attributes:
            me.color_attributes.new(name="heat", type="FLOAT_COLOR", domain="POINT")
        attr = me.color_attributes["heat"]
        me.color_attributes.active_color = attr
        try:
            me.color_attributes.render_color_index = list(me.color_attributes).index(attr)
        except Exception:
            pass
        n = len(me.vertices)
        for vi in range(n):
            if i >= len(heat):
                break
            if i not in vis_set:
                col = (0.42, 0.44, 0.48, 1.0)
            else:
                t = max(0.0, min(1.0, heat[i] / 0.45))
                col = (
                    min(1.0, 0.12 + t * 1.5),
                    max(0.0, 0.85 - abs(t - 0.4) * 1.9),
                    max(0.0, 1.0 - t * 1.25),
                    1.0,
                )
            try:
                attr.data[vi].color = col
            except Exception:
                pass
            i += 1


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


def _cross_section(pts, origin, axis, vis):
    ax = Vector(axis).normalized()
    o = Vector(origin)
    rads = []
    for i in vis:
        if i >= len(pts):
            continue
        rel = Vector(pts[i]) - o
        perp = rel - ax * rel.dot(ax)
        rads.append(perp.length)
    if len(rads) < 4:
        return None
    return _percentile(rads, 50)


def _region_bones(roles, arm):
    from charpipe.bones import BODY_REGIONS

    extra = {
        "torso": ("spine", "chest", "hips", "waist", "pelvis", "stomach"),
        "head": ("neck", "head"),
        "arm.L": ("arm", "hand", "shoulder"),
        "arm.R": ("arm", "hand", "shoulder"),
        "leg.L": ("leg", "upleg", "thigh", "calf", "foot", "shin"),
        "leg.R": ("leg", "upleg", "thigh", "calf", "foot", "shin"),
    }
    grouped = {r: [] for r in BODY_REGIONS}
    for role, pb in roles.items():
        for region, members in BODY_REGIONS.items():
            if role in members:
                grouped[region].append(pb)
                break
    # Catch split spines / extra bones not in the 17-role map.
    used = {pb.name for bones in grouped.values() for pb in bones}
    for pb in arm.pose.bones:
        if pb.name in used:
            continue
        n = (pb.name or "").lower().replace("mixamorig:", "").replace(":", "")
        for region, keys in extra.items():
            if region.endswith(".L") and not any(x in n for x in ("left", ".l", "_l")):
                continue
            if region.endswith(".R") and not any(x in n for x in ("right", ".r", "_r")):
                continue
            if any(k in n for k in keys):
                grouped[region].append(pb)
                break
    return grouped


def analyze(job):
    from charpipe.poses import (
        POSE_SPECS,
        character_frame,
        flex_axis,
        want_vector,
        pose_camera_look,
        rest_view_look,
    )

    src = job["src"]
    out_dir = job["out_dir"]
    os.makedirs(out_dir, exist_ok=True)
    panel_dir = os.path.join(out_dir, "panels")
    os.makedirs(panel_dir, exist_ok=True)

    _import(src)
    # Workbench samples the full image; 4k albedo is slow and does not help 256px panels.
    for img in list(bpy.data.images):
        try:
            w, h = int(img.size[0]), int(img.size[1])
        except Exception:
            continue
        if w > 1024 or h > 1024:
            nw = min(w, 1024)
            nh = max(1, int(round(h * nw / max(w, 1))))
            try:
                img.scale(nw, nh)
            except Exception:
                pass
    arms = _armatures()
    meshes = _skinned_meshes() or _all_meshes()
    scene = bpy.context.scene
    _setup_workbench(scene, "texture")

    cam_data = bpy.data.cameras.new("charpipe_cam")
    cam_obj = bpy.data.objects.new("charpipe_cam", cam_data)
    scene.collection.objects.link(cam_obj)

    rest_pts = _evaluated_positions(meshes) if meshes else []
    if not rest_pts:
        return {"ok": False, "error": "no mesh vertices after import"}
    mn, mx = _bbox(rest_pts)
    # Blender is Z-up after glTF import; height is the largest AABB axis.
    height = max(mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2], 0.05)
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)

    result = {
        "ok": True,
        "blender": bpy.app.version_string,
        "engine": "BLENDER_WORKBENCH",
        "n_verts": len(rest_pts),
        "n_meshes": len(meshes),
        "has_armature": bool(arms),
        "armature_names": [a.name for a in arms],
        "panels": {},
        "poses": [],
        "motion": None,
        "regions": {},
        "roles": [],
        "frame": None,
    }

    # Rest cameras: front / 3/4 / left / back in character space.
    arm = arms[0] if arms else None
    roles = _map_roles(arm) if arm else {}
    result["roles"] = sorted(roles.keys())
    heads = {}
    if arm:
        if arm.animation_data:
            arm.animation_data.action = None
        _reset_pose(arm)
        bpy.context.view_layer.update()
        rest_pts = _evaluated_positions(meshes)
        mn, mx = _bbox(rest_pts)
        height = max(mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2], 0.05)
        for role, pb in roles.items():
            heads[role] = tuple(_bone_head_world(arm, pb))
    if heads:
        frame = character_frame(heads)
    else:
        # glTF import is Z-up. Default Y-up/Z-forward would top-down a standing mesh.
        dx, dy, dz = mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]
        if dz >= dy and dz >= dx * 0.7:
            frame = {
                "forward": (0.0, -1.0, 0.0), "up": (0.0, 0.0, 1.0),
                "side": (-1.0, 0.0, 0.0), "back": (0.0, 1.0, 0.0),
            }
        else:
            frame = {
                "forward": (0.0, 0.0, 1.0), "up": (0.0, 1.0, 0.0),
                "side": (1.0, 0.0, 0.0), "back": (0.0, 0.0, -1.0),
            }
    result["frame"] = {k: [round(x, 5) for x in v] for k, v in frame.items()}

    # _frame_ortho_camera places the camera at center - look*dist, looking along
    # `look`. Named sides are the character's left/right.
    rest_views = {
        "front": (rest_view_look(frame, "front"), frame["up"]),
        "three_quarter": (rest_view_look(frame, "three_quarter"), frame["up"]),
        "left": (rest_view_look(frame, "left"), frame["up"]),
        "right": (rest_view_look(frame, "right"), frame["up"]),
        "back": (rest_view_look(frame, "back"), frame["up"]),
    }

    def render_view(name, look, up, mode, pts=None, target=None, size=256, pad=1.32):
        _setup_workbench(scene, mode, size=size)
        _frame_ortho_camera(scene, cam_obj, pts or rest_pts, look, up, target=target, pad=pad)
        path = os.path.join(panel_dir, f"{name}.png")
        _render_png(path)
        result["panels"][name] = path
        return path

    render_view("rest_front_tex", rest_views["front"][0], rest_views["front"][1], "texture")
    render_view("rest_front_grey", rest_views["front"][0], rest_views["front"][1], "grey")
    render_view("rest_three_quarter", rest_views["three_quarter"][0], rest_views["three_quarter"][1], "texture")
    render_view("rest_left", rest_views["left"][0], rest_views["left"][1], "texture")
    render_view("rest_right", rest_views["right"][0], rest_views["right"][1], "texture")
    render_view("rest_back", rest_views["back"][0], rest_views["back"][1], "texture")
    render_view("rest_silhouette", rest_views["front"][0], rest_views["front"][1], "silhouette")

    skinned_ok = bool(_skinned_meshes())
    if not arm or not roles or not skinned_ok:
        result["deformation"] = {
            "status": "not_applicable",
            "pass_": None,
            "reason": (
                "No armature / vertex skin; rigid node-assembled model — "
                "deformation is not applicable."
            ),
        }
    else:
        rest_pts, rest_edges, rest_groups = _evaluated_mesh_arrays(meshes)
        pose_rows = []
        worst_stretch = 1.0
        worst_collapse = 0.0
        low_influence = []
        unskinned = []
        poses_moved = []
        child_dirs = {}

        for name, rotate_role, child_role, want, deg in POSE_SPECS:
            if rotate_role not in roles or child_role not in roles:
                continue
            _reset_pose(arm)
            bpy.context.view_layer.update()
            pb = roles[rotate_role]
            child = roles[child_role]
            origin = Vector(_bone_head_world(arm, pb))
            child_h = Vector(_bone_head_world(arm, child))
            bone_dir = child_h - origin
            if bone_dir.length < 1e-6:
                continue
            if want == "twist":
                axis = bone_dir.normalized()
            else:
                wv = Vector(want_vector(frame, want, tuple(bone_dir)))
                axis = Vector(flex_axis(tuple(bone_dir), tuple(wv), frame["side"]))
            ok_rot = _apply_world_axis_rotation(arm, pb, tuple(axis), math.radians(deg))
            bpy.context.view_layer.update()
            posed_child = Vector(_bone_head_world(arm, child))
            delta = posed_child - child_h
            posed_pts, posed_edges, posed_groups = _evaluated_mesh_arrays(meshes)

            # Neighborhood: vertex groups for this bone + descendants.
            nameset = {pb.name}
            stack = list(pb.children)
            while stack:
                c = stack.pop()
                nameset.add(c.name)
                stack.extend(list(c.children))
            vis = []
            for gn, idxs in rest_groups.items():
                gnl = gn.lower()
                if any(n.lower() == gnl or n.lower() in gnl or gnl in n.lower() for n in nameset):
                    vis.extend(idxs)
            vis = sorted(set(vis))
            n_direct = len(rest_groups.get(pb.name, []))
            if n_direct < 8 and vis:
                low_influence.append({"pose": name, "bone": pb.name, "direct_verts": n_direct, "neighborhood": len(vis)})
            if not vis and n_direct == 0:
                unskinned.append(name)

            ratios = []
            flag = set(vis)
            src_edges = rest_edges
            if flag:
                for a, b in src_edges:
                    if a not in flag and b not in flag:
                        continue
                    if a >= len(rest_pts) or b >= len(rest_pts) or a >= len(posed_pts) or b >= len(posed_pts):
                        continue
                    r0 = (Vector(rest_pts[b]) - Vector(rest_pts[a])).length
                    if r0 < 1e-5:
                        continue
                    r1 = (Vector(posed_pts[b]) - Vector(posed_pts[a])).length
                    if r1 <= 1e-12:
                        ratios.append(99.0)
                    else:
                        ratios.append(max(r1 / r0, r0 / r1))
            p95 = _percentile(ratios, 95) if ratios else None
            if p95:
                worst_stretch = max(worst_stretch, p95)

            cs_rest = _cross_section(rest_pts, tuple(origin), tuple(bone_dir), vis) if vis else None
            cs_pose = _cross_section(posed_pts, tuple(_bone_head_world(arm, pb)), tuple(posed_child - Vector(_bone_head_world(arm, pb))), vis) if vis else None
            collapse = 0.0
            if cs_rest and cs_pose and cs_rest > 1e-8:
                collapse = max(0.0, 1.0 - cs_pose / cs_rest)
                worst_collapse = max(worst_collapse, collapse)

            moved = delta.length > 1e-4
            if moved:
                poses_moved.append(name)
            child_dirs[name] = {
                "delta": [round(x, 5) for x in delta],
                "delta_len": round(delta.length, 5),
                "dot_forward": round(delta.normalized().dot(Vector(frame["forward"])) if delta.length > 1e-8 else 0.0, 4),
                "dot_back": round(delta.normalized().dot(Vector(frame["back"])) if delta.length > 1e-8 else 0.0, 4),
                "dot_up": round(delta.normalized().dot(Vector(frame["up"])) if delta.length > 1e-8 else 0.0, 4),
                "dot_side": round(delta.normalized().dot(Vector(frame["side"])) if delta.length > 1e-8 else 0.0, 4),
            }

            # Frame the whole bent joint (parent + child + neighborhood) from
            # outside the limb, perpendicular to the bend plane.
            if not name.startswith("r_"):
                look = pose_camera_look(name, want, tuple(axis), frame)
                look_v = Vector(look)
                hinge_up = frame["forward"] if abs(look_v.dot(Vector(frame["up"]))) > 0.7 else frame["up"]
                chain_names = {pb.name, child.name}
                # Don't pull pelvis/spine into the crop — that lets the other
                # limb occupy the frame. Upperarm as elbow parent is fine.
                if pb.parent:
                    pn = (pb.parent.name or "").lower()
                    if not any(k in pn for k in ("hip", "pelvis", "spine", "chest", "waist")):
                        chain_names.add(pb.parent.name)
                if child.children:
                    chain_names.add(child.children[0].name)
                hood_pts = []
                for gn, idxs in rest_groups.items():
                    gnl = gn.lower()
                    if any(n.lower() == gnl or n.lower() in gnl or gnl in n.lower() for n in chain_names):
                        hood_pts.extend(posed_pts[i] for i in idxs if i < len(posed_pts))
                hood_pts.append(tuple(origin))
                hood_pts.append(tuple(posed_child))
                if pb.parent:
                    hood_pts.append(tuple(_bone_head_world(arm, pb.parent)))
                if child.children:
                    hood_pts.append(tuple(_bone_head_world(arm, child.children[0])))
                else:
                    hood_pts.append(tuple(_bone_tail_world(arm, child)))
                if len(hood_pts) < 8:
                    hood_pts = [posed_pts[i] for i in vis if i < len(posed_pts)] or posed_pts
                mid = (
                    (origin[0] + posed_child[0]) * 0.5,
                    (origin[1] + posed_child[1]) * 0.5,
                    (origin[2] + posed_child[2]) * 0.5,
                )
                render_view(
                    name, tuple(look), hinge_up, "pose",
                    pts=hood_pts, target=mid, pad=1.28,
                )
                if name in ("l_elbow_90", "l_knee_90"):
                    _set_stretch_colors(meshes, rest_pts, posed_pts, rest_edges, vis)
                    render_view(
                        name + "_heatmap", tuple(look), hinge_up, "vertex",
                        pts=hood_pts, target=mid, pad=1.28,
                    )

            pose_rows.append({
                "pose": name,
                "rotate_bone": pb.name,
                "child_bone": child.name,
                "want": want,
                "applied": ok_rot,
                "moved": moved,
                "p95_edge_stretch": None if p95 is None else round(p95, 4),
                "cross_section_collapse": round(collapse, 4),
                "neighborhood_verts": len(vis),
                "direct_verts": n_direct,
                "child_delta_len": round(delta.length, 5),
            })

        # Region metrics at rest vs a combined ROM (left elbow + left knee).
        grouped = _region_bones(roles, arm)
        _reset_pose(arm)
        bpy.context.view_layer.update()
        rest_pts, rest_edges, rest_groups = _evaluated_mesh_arrays(meshes)
        for spec_name in ("l_elbow_90", "l_knee_90", "l_hip_flex"):
            spec = next((s for s in POSE_SPECS if s[0] == spec_name), None)
            if spec and spec[1] in roles:
                pb = roles[spec[1]]
                child = roles.get(spec[2])
                if child:
                    origin = Vector(_bone_head_world(arm, pb))
                    bone_dir = Vector(_bone_head_world(arm, child)) - origin
                    if spec[3] == "twist":
                        axis = bone_dir.normalized()
                    else:
                        axis = Vector(flex_axis(tuple(bone_dir), tuple(want_vector(frame, spec[3], tuple(bone_dir))), frame["side"]))
                    _apply_world_axis_rotation(arm, pb, tuple(axis), math.radians(spec[4]))
        bpy.context.view_layer.update()
        posed_pts, _, _ = _evaluated_mesh_arrays(meshes)
        regions = {}
        for region, bones in grouped.items():
            vis = []
            for pb in bones:
                vis.extend(rest_groups.get(pb.name, []))
                # fuzzy
                for gn, idxs in rest_groups.items():
                    if gn.lower() == pb.name.lower() or pb.name.lower() in gn.lower():
                        vis.extend(idxs)
            vis = sorted(set(vis))
            if len(vis) < 8:
                regions[region] = {"status": "not_run", "reason": "too few verts", "n_bones": len(bones)}
                continue
            ratios = []
            flag = set(vis)
            for a, b in rest_edges:
                if a not in flag and b not in flag:
                    continue
                if max(a, b) >= min(len(rest_pts), len(posed_pts)):
                    continue
                r0 = (Vector(rest_pts[b]) - Vector(rest_pts[a])).length
                if r0 < 1e-5:
                    continue
                r1 = (Vector(posed_pts[b]) - Vector(posed_pts[a])).length
                ratios.append(max(r1 / r0, r0 / r1) if r1 > 1e-12 else 99.0)
            p95 = _percentile(ratios, 95) if ratios else 1.0
            # cross-section vs first bone axis
            origin = tuple(_bone_head_world(arm, bones[0]))
            axis = frame["up"]
            cs0 = _cross_section(rest_pts, origin, axis, vis)
            cs1 = _cross_section(posed_pts, origin, axis, vis)
            collapse = 0.0
            if cs0 and cs1 and cs0 > 1e-8:
                collapse = max(0.0, 1.0 - cs1 / cs0)
            regions[region] = {
                "n_verts": len(vis),
                "n_bones": len(bones),
                "p95_edge_stretch": round(p95, 4),
                "cross_section_collapse": round(collapse, 4),
            }
        result["regions"] = regions
        _reset_pose(arm)
        bpy.context.view_layer.update()

        ok = worst_stretch < 2.8 and worst_collapse < 0.55
        result["deformation"] = {
            "status": "PASS" if ok else "FAIL",
            "pass_": ok,
            "worst_edge_stretch": round(worst_stretch, 4),
            "worst_cross_section_collapse": round(worst_collapse, 4),
            "stretch_scope": "joint_neighborhood",
            "poses_moved": poses_moved,
            "unskinned_posed_bones": unskinned,
            "low_influence": low_influence,
            "note": (
                "Bones with few direct verts but a neighborhood (e.g. Mixamo LeftArm) "
                "are low_influence, not unskinned. Stretch is joint-neighborhood edge "
                "ratios + cross-section collapse, not AABB volume."
            ),
            "poses": pose_rows,
            "child_dirs": child_dirs,
            "regions": regions,
        }
        result["poses"] = pose_rows

    # Animation sampling — only if the file actually carries tracks.
    # Blender's factory scene is frames 1–250; that is not an animation.
    def _has_real_animation():
        if bpy.data.actions:
            return True
        for obj in bpy.data.objects:
            ad = obj.animation_data
            if not ad:
                continue
            if ad.action:
                return True
            if ad.nla_tracks and any(getattr(t, "strips", None) for t in ad.nla_tracks):
                return True
        return False

    actions = list(bpy.data.actions)
    fs, fe = int(scene.frame_start), int(scene.frame_end)
    n_anim = fe - fs
    if arm and _has_real_animation() and (n_anim >= 4 or actions):
        if actions:
            pick = next((a for a in actions if "walk" in a.name.lower()), actions[0])
            try:
                if arm:
                    if not arm.animation_data:
                        arm.animation_data_create()
                    arm.animation_data.action = pick
                fs = int(pick.frame_range[0])
                fe = int(pick.frame_range[1])
            except Exception:
                try:
                    fs = int(actions[0].frame_range[0])
                    fe = int(actions[0].frame_range[1])
                except Exception:
                    pass
        n_anim = max(0, fe - fs)
        scene_fps = float(scene.render.fps) / max(float(getattr(scene.render, "fps_base", 1.0) or 1.0), 1e-6)
        if scene_fps < 1.0:
            scene_fps = 24.0
        from charpipe.preview import (
            PREVIEW_HEIGHT,
            PREVIEW_STUDIO_EXPOSURE,
            PREVIEW_STUDIO_INTENSITY,
            PREVIEW_STUDIO_WORLD_SPACE,
            camera_plan,
            follow_center,
            metric_sample_frames,
            preview_times,
        )

        sample_frames, frame_step = metric_sample_frames(fs, fe)
        sample_n = len(sample_frames)
        if sample_n >= 4:
            from charpipe.motion_metrics import score_clip

            frames = []
            for f in sample_frames:
                scene.frame_set(int(f))
                bpy.context.view_layer.update()
                frames.append(_evaluated_positions(meshes))
            scene.frame_set(fs)
            bpy.context.view_layer.update()
            dt = frame_step / scene_fps
            scored = score_clip(
                frames,
                height=height,
                dt_sec=dt,
                up=frame["up"],
                side=frame["side"],
                forward=frame["forward"],
                fps=scene_fps,
            )
            scored["frame_start"] = fs
            scored["frame_end"] = fe
            scored["frame_step"] = frame_step
            result["motion"] = scored
            look = rest_view_look(frame, "three_quarter")
            prev = preview_times(
                fs, fe, scene_fps,
                first_pts=frames[0], last_pts=frames[-1], height=height,
            )
            plan = camera_plan(
                frames, look, frame["up"],
                in_place=bool(scored.get("in_place", True)),
            )
            result["motion_fps"] = prev["fps"]
            result["motion_preview"] = {
                "fps": prev["fps"],
                "n": prev["n"],
                "cyclic": prev["cyclic"],
                "size": PREVIEW_HEIGHT,
                "exclusive_end": prev["exclusive_end"],
                "follow": plan["follow"],
                "world_space_lighting": bool(PREVIEW_STUDIO_WORLD_SPACE),
                "studio_intensity": float(PREVIEW_STUDIO_INTENSITY),
                "exposure": float(PREVIEW_STUDIO_EXPOSURE),
            }
            mot_dir = os.path.join(out_dir, "motion_frames")
            os.makedirs(mot_dir, exist_ok=True)
            _setup_workbench(scene, "preview", size=PREVIEW_HEIGHT)
            for i, t in enumerate(prev["times"]):
                _set_frame_float(scene, t)
                bpy.context.view_layer.update()
                if plan["follow"]:
                    pts = _evaluated_positions(meshes)
                    center = follow_center(pts)
                else:
                    center = plan["center"]
                _apply_ortho_camera(
                    scene, cam_obj, look, frame["up"], center, plan["ortho_scale"],
                )
                _render_png(os.path.join(mot_dir, f"frame_{i:04d}.png"))
            result["motion_frames_dir"] = mot_dir
        else:
            result["motion"] = {
                "status": "not_run",
                "reason": f"Animation range too short ({fs}..{fe}).",
                "pass_": None,
            }
    else:
        result["motion"] = {
            "status": "not_run",
            "reason": "No embedded animation tracks to sample.",
            "pass_": None,
        }

    # Turntable of rest — locked camera, same lit preview shading as motion.
    from charpipe.preview import (
        PREVIEW_HEIGHT,
        PREVIEW_TURNTABLE_FPS,
        PREVIEW_TURNTABLE_N,
        camera_plan,
        turntable_angles,
    )

    tt_dir = os.path.join(out_dir, "turntable_frames")
    os.makedirs(tt_dir, exist_ok=True)
    if arm:
        if arm.animation_data:
            arm.animation_data.action = None
        _reset_pose(arm)
    bpy.context.view_layer.update()
    rest_pts = _evaluated_positions(meshes)
    yaw_fwd = Vector(frame["forward"])
    yaw_side = Vector(frame["side"])
    tt_looks = []
    for ang in turntable_angles(PREVIEW_TURNTABLE_N):
        rad = math.radians(ang)
        tt_looks.append((yaw_fwd * math.cos(rad) + yaw_side * math.sin(rad)).normalized())
    # One ortho_scale for every yaw so the figure does not resize as it turns.
    scales = []
    for look in tt_looks:
        plan = camera_plan([rest_pts], tuple(look), frame["up"], in_place=True, pad=1.28)
        scales.append(plan["ortho_scale"])
    tt_scale = max(scales)
    mn, mx = _bbox(rest_pts)
    tt_center = (
        (mn[0] + mx[0]) * 0.5,
        (mn[1] + mx[1]) * 0.5,
        (mn[2] + mx[2]) * 0.5,
    )
    _setup_workbench(scene, "preview", size=PREVIEW_HEIGHT)
    for i, look in enumerate(tt_looks):
        _apply_ortho_camera(scene, cam_obj, tuple(look), frame["up"], tt_center, tt_scale)
        _render_png(os.path.join(tt_dir, f"frame_{i:04d}.png"))
    result["turntable_frames_dir"] = tt_dir
    result["turntable_fps"] = PREVIEW_TURNTABLE_FPS
    result["turntable_n"] = len(tt_looks)
    return result


def main():
    job = json.loads(open(_args_path(), encoding="utf-8").read())
    _ensure_charpipe(job.get("repo_root"))
    out = {"ok": False}
    try:
        _clear_scene()
        op = job.get("op") or "analyze"
        if op == "analyze":
            out = analyze(job)
        elif op == "import_glb":
            _import(job["src"])
            _export_glb(job["dest"])
            out = {"ok": True, "dest": job["dest"]}
        else:
            out = {"ok": False, "error": f"unknown op {op}"}
    except Exception as e:
        import traceback
        out = {"ok": False, "error": str(e), "trace": traceback.format_exc()[-2500:]}
    dest = job.get("out_json")
    if dest:
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=2)


if __name__ == "__main__":
    main()
