"""Anatomical ROM in character/world space.

Rotations are built from the skeleton's forward/up/side frame so bone roll
and +90° rest orientations do not send knees sideways or elbows into the floor.
"""

from __future__ import annotations

import math

from .bones import map_bones
from .math3d import (
    invert_trs,
    mat_mul,
    rotation_axis_angle,
    transform_dir,
    transform_point,
    vec_add,
    vec_cross,
    vec_dot,
    vec_len,
    vec_norm,
    vec_scale,
    vec_sub,
)


# rotate_role is the joint we spin; child_role is the marker whose world
# motion we assert. want is a character-space direction (or "twist").
POSE_SPECS = (
    ("l_knee_90", "shin.L", "foot.L", "back", 90.0),
    ("r_knee_90", "shin.R", "foot.R", "back", 90.0),
    ("l_elbow_90", "forearm.L", "hand.L", "forward", 90.0),
    ("r_elbow_90", "forearm.R", "hand.R", "forward", 90.0),
    ("l_hip_flex", "thigh.L", "shin.L", "forward", 70.0),
    ("r_hip_flex", "thigh.R", "shin.R", "forward", 70.0),
    ("l_shoulder_up", "upperarm.L", "forearm.L", "up", 90.0),
    ("r_shoulder_up", "upperarm.R", "forearm.R", "up", 90.0),
    ("l_forearm_twist", "forearm.L", "hand.L", "twist", 90.0),
    ("r_forearm_twist", "forearm.R", "hand.R", "twist", 90.0),
)

# Side cameras for a 90° flex: look along the hinge so the bend reads as an L.
POSE_SHEET_VIEWS = {
    "l_elbow_90": "hinge",
    "r_elbow_90": "hinge",
    "l_knee_90": "hinge",
    "r_knee_90": "hinge",
    "l_hip_flex": "hinge",
    "l_shoulder_up": "hinge",
    "l_forearm_twist": "front",
}


def character_frame(heads: dict) -> dict:
    """heads: {role: (x,y,z)}. Returns orthonormal forward/up/side (side = character right)."""
    side = None
    for right, left in (
        ("upperarm.R", "upperarm.L"),
        ("thigh.R", "thigh.L"),
        ("hand.R", "hand.L"),
        ("foot.R", "foot.L"),
    ):
        if right in heads and left in heads:
            side = vec_sub(heads[right], heads[left])
            if vec_len(side) > 1e-6:
                side = vec_norm(side)
                break
            side = None
    up = (0.0, 1.0, 0.0)
    if "head" in heads and "hips" in heads:
        cand = vec_sub(heads["head"], heads["hips"])
        if vec_len(cand) > 1e-4:
            up = vec_norm(cand)
    elif "neck" in heads and "hips" in heads:
        cand = vec_sub(heads["neck"], heads["hips"])
        if vec_len(cand) > 1e-4:
            up = vec_norm(cand)
    if side is None:
        # Y-up Z-forward: character right is -X in Mixamo, +X in some DCC.
        # Prefer a right that is horizontal.
        side = vec_norm(vec_cross(up, (0.0, 0.0, 1.0)))
        if vec_len(side) < 0.2:
            side = vec_norm(vec_cross(up, (1.0, 0.0, 0.0)))
    forward = vec_cross(up, side)
    if vec_len(forward) < 0.2:
        forward = (0.0, 0.0, 1.0)
    else:
        forward = vec_norm(forward)
    side = vec_norm(vec_cross(forward, up))
    up = vec_norm(vec_cross(side, forward))
    return {"forward": forward, "up": up, "side": side, "back": vec_scale(forward, -1.0)}


def want_vector(frame: dict, want: str, bone_dir=None):
    if want == "twist":
        return vec_norm(bone_dir) if bone_dir else frame["forward"]
    if want == "back":
        return frame["back"]
    if want == "forward":
        return frame["forward"]
    if want == "up":
        return frame["up"]
    if want == "down":
        return vec_scale(frame["up"], -1.0)
    return frame["forward"]


def flex_axis(bone_dir, want_dir, fallback):
    """Right-hand axis that rotates bone_dir toward want_dir."""
    axis = vec_cross(vec_norm(bone_dir), vec_norm(want_dir))
    n = vec_len(axis)
    if n < 0.12:
        return vec_norm(fallback)
    return vec_scale(axis, 1.0 / n)


def rotate_around(origin, point, axis, degrees):
    rel = vec_sub(point, origin)
    r = rotation_axis_angle(axis, math.radians(degrees))
    return vec_add(origin, transform_dir(r, rel))


def world_rotation_as_local_override(rest_world, axis_world, radians):
    """4x4 extra such that loc' = loc * extra rotates about the node origin in world space.

    node_world_matrices applies extras on the right (local). A pure local rotation
    spins children around the bone head. Convert the world axis into that space:
    R_local = R_bind^T * R_world * R_bind.
    """
    r_world = rotation_axis_angle(axis_world, radians)
    # bind rotation 3x3 from rest_world
    rb = [
        rest_world[0], rest_world[1], rest_world[2], 0.0,
        rest_world[4], rest_world[5], rest_world[6], 0.0,
        rest_world[8], rest_world[9], rest_world[10], 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    inv_rb = invert_trs(rb)
    return mat_mul(inv_rb, mat_mul(r_world, rb))


def joint_heads_from_mesh(mesh, bone_map=None) -> dict:
    from .glb import bind_world_matrices

    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    worlds = bind_world_matrices(mesh)
    heads = {}
    for role, i in roles.items():
        if 0 <= i < len(worlds):
            heads[role] = transform_point(worlds[i], (0.0, 0.0, 0.0))
    return heads


def anatomical_pose_overrides(mesh, bone_map=None) -> list:
    """[(name, {node_index: extra_4x4}), ...] including rest."""
    from .glb import bind_world_matrices

    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    worlds = bind_world_matrices(mesh)
    heads = {}
    for role, i in roles.items():
        if 0 <= i < len(worlds):
            heads[role] = transform_point(worlds[i], (0.0, 0.0, 0.0))
    frame = character_frame(heads)
    poses = [("rest", {})]
    for name, rotate_role, child_role, want, deg in POSE_SPECS:
        if rotate_role not in roles or child_role not in roles:
            continue
        ri = roles[rotate_role]
        ci = roles[child_role]
        origin = heads[rotate_role]
        child = heads[child_role]
        bone_dir = vec_sub(child, origin)
        if vec_len(bone_dir) < 1e-6:
            continue
        if want == "twist":
            axis = vec_norm(bone_dir)
        else:
            axis = flex_axis(bone_dir, want_vector(frame, want, bone_dir), frame["side"])
        extra = world_rotation_as_local_override(worlds[ri], axis, math.radians(deg))
        poses.append((name, {ri: extra}))
    return poses


def describe_pose_motion(mesh, pose_name, bone_map=None) -> dict:
    """Where the child joint moved, in character space. Used by tests and reports."""
    from .glb import bind_world_matrices, node_world_matrices

    names = [n.get("name") for n in mesh.nodes]
    roles = bone_map or map_bones(names)
    spec = next((s for s in POSE_SPECS if s[0] == pose_name), None)
    if not spec:
        return {"ok": False, "reason": "unknown pose"}
    _n, rotate_role, child_role, want, deg = spec
    if rotate_role not in roles or child_role not in roles:
        return {"ok": False, "reason": f"missing {rotate_role}/{child_role}"}
    poses = anatomical_pose_overrides(mesh, roles)
    ov = next((o for n, o in poses if n == pose_name), None)
    if ov is None:
        return {"ok": False, "reason": "pose not built"}
    rest_w = bind_world_matrices(mesh)
    posed_w = node_world_matrices(mesh, ov)
    ci = roles[child_role]
    rest_c = transform_point(rest_w[ci], (0.0, 0.0, 0.0))
    posed_c = transform_point(posed_w[ci], (0.0, 0.0, 0.0))
    delta = vec_sub(posed_c, rest_c)
    heads = {r: transform_point(rest_w[i], (0.0, 0.0, 0.0)) for r, i in roles.items()}
    frame = character_frame(heads)
    return {
        "ok": True,
        "pose": pose_name,
        "rotate_role": rotate_role,
        "child_role": child_role,
        "want": want,
        "degrees": deg,
        "delta": delta,
        "delta_len": vec_len(delta),
        "dot_forward": vec_dot(vec_norm(delta) if vec_len(delta) > 1e-8 else (0, 0, 0), frame["forward"]),
        "dot_back": vec_dot(vec_norm(delta) if vec_len(delta) > 1e-8 else (0, 0, 0), frame["back"]),
        "dot_up": vec_dot(vec_norm(delta) if vec_len(delta) > 1e-8 else (0, 0, 0), frame["up"]),
        "dot_side": vec_dot(vec_norm(delta) if vec_len(delta) > 1e-8 else (0, 0, 0), frame["side"]),
        "frame": frame,
    }


def rest_view_look(frame, view):
    """Camera look vector for `_frame_ortho_camera`: camera at center-look.

    Named sides are the *character's* left/right (not the viewer's). A LEFT
    view sits on the character's left and looks toward their right, so a
    left-profile drawing matches the render.
    """
    side = frame["side"]  # character right
    if view in ("front",):
        return frame["back"]
    if view in ("back",):
        return frame["forward"]
    if view in ("left", "l"):
        return side
    if view in ("right", "r"):
        return vec_scale(side, -1.0)
    if view in ("three_quarter", "3/4", "tq"):
        return vec_norm(vec_add(frame["back"], vec_scale(side, 0.55)))
    return frame["back"]


def pose_camera_look(name, want, axis, frame):
    """Look dir so the bent joint reads as an L, from the outside of the limb.

    Twist is viewed from the front (not down the forearm). Flex uses the hinge
    axis, signed so the camera sits outside the body (other limb does not occlude).
    """
    if want == "twist":
        return frame["back"]
    hinge = vec_norm(axis)
    if name.startswith("l_"):
        outside = vec_scale(frame["side"], -1.0)
    elif name.startswith("r_"):
        outside = frame["side"]
    else:
        outside = frame["side"]
    if vec_dot(hinge, outside) < 0:
        hinge = vec_scale(hinge, -1.0)
    # loc = center - look * dist → look = -outside_hinge puts the camera outside.
    return vec_scale(hinge, -1.0)


def hinge_camera(origin, axis, up, distance):
    """Camera looking at origin along the flex hinge so a 90° bend reads in profile."""
    look = vec_norm(axis)
    if abs(vec_dot(look, up)) > 0.9:
        up = (1.0, 0.0, 0.0)
    loc = vec_add(origin, vec_scale(look, distance))
    return {"location": loc, "target": origin, "up": up, "look": look}
