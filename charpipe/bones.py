"""Bone-name aliases for Mixamo / VRM / Tripo / AccuRIG / namespaced Maya-style rigs.

A private high-end reference rig is never named or embedded here. This module only
maps common naming patterns (and an optional user JSON file) onto a small set of
deform roles so deformation can be compared per body region rather than bone-for-bone.
"""

from __future__ import annotations

import json
import os
import re

ROLE_ALIASES = {
    "hips": (
        "hips", "hip", "pelvis", "root", "hips_joint", "j_bip_c_hips",
        "mixamorig:hips", "mixamorighips", "cc_base_hip", "cc_base_hips",
        "tripo_hips", "accurig_hips",
    ),
    "spine": (
        "spine", "spine1", "spine_01", "j_bip_c_spine", "mixamorig:spine",
        "mixamorigspine", "cc_base_spine01", "cc_base_waist",
    ),
    "chest": (
        "chest", "spine2", "spine_02", "upperchest", "spine1", "mixamorig:spine1",
        "mixamorig:spine2", "mixamorigspine1", "cc_base_spine02", "cc_base_chest",
    ),
    "neck": ("neck", "neck_01", "j_bip_c_neck", "mixamorig:neck", "mixamorigneck", "cc_base_necktwist01"),
    "head": ("head", "head_01", "j_bip_c_head", "mixamorig:head", "mixamorighead", "cc_base_head"),
    "upperarm.L": (
        "leftarm", "leftupperarm", "upperarm.l", "upperarm_l", "arm_l",
        "mixamorig:leftarm", "mixamorigleftarm", "j_bip_l_upperarm", "shoulder.l",
        "cc_base_l_upperarm", "tripo_leftarm", "vrm:leftupperarm",
    ),
    "upperarm.R": (
        "rightarm", "rightupperarm", "upperarm.r", "upperarm_r", "arm_r",
        "mixamorig:rightarm", "mixamorigrightarm", "j_bip_r_upperarm", "shoulder.r",
        "cc_base_r_upperarm", "tripo_rightarm", "vrm:rightupperarm",
    ),
    "forearm.L": (
        "leftforearm", "leftlowerarm", "forearm.l", "lowerarm_l",
        "mixamorig:leftforearm", "mixamorigleftforearm", "j_bip_l_lowerarm",
        "cc_base_l_forearm", "tripo_leftforearm", "vrm:leftlowerarm",
    ),
    "forearm.R": (
        "rightforearm", "rightlowerarm", "forearm.r", "lowerarm_r",
        "mixamorig:rightforearm", "mixamorigrightforearm", "j_bip_r_lowerarm",
        "cc_base_r_forearm", "tripo_rightforearm", "vrm:rightlowerarm",
    ),
    "hand.L": (
        "lefthand", "hand.l", "hand_l", "wrist.l", "mixamorig:lefthand",
        "mixamoriglefthand", "j_bip_l_hand", "cc_base_l_hand",
    ),
    "hand.R": (
        "righthand", "hand.r", "hand_r", "wrist.r", "mixamorig:righthand",
        "mixamorigrighthand", "j_bip_r_hand", "cc_base_r_hand",
    ),
    "thigh.L": (
        "leftupleg", "leftthigh", "thigh.l", "upleg_l", "mixamorig:leftupleg",
        "mixamorigleftupleg", "j_bip_l_upperleg", "cc_base_l_thigh", "tripo_leftupleg",
        "leftupperleg", "upperleg.l", "upperleg_l", "vrm:leftupperleg",
    ),
    "thigh.R": (
        "rightupleg", "rightthigh", "thigh.r", "upleg_r", "mixamorig:rightupleg",
        "mixamorigrightupleg", "j_bip_r_upperleg", "cc_base_r_thigh", "tripo_rightupleg",
        "rightupperleg", "upperleg.r", "upperleg_r", "vrm:rightupperleg",
    ),
    "shin.L": (
        "leftleg", "leftshin", "shin.l", "leg_l", "mixamorig:leftleg",
        "mixamorigleftleg", "j_bip_l_lowerleg", "cc_base_l_calf", "tripo_leftleg",
        "leftlowerleg", "lowerleg.l", "lowerleg_l", "vrm:leftlowerleg",
    ),
    "shin.R": (
        "rightleg", "rightshin", "shin.r", "leg_r", "mixamorig:rightleg",
        "mixamorigrightleg", "j_bip_r_lowerleg", "cc_base_r_calf", "tripo_rightleg",
        "rightlowerleg", "lowerleg.r", "lowerleg_r", "vrm:rightlowerleg",
    ),
    "foot.L": (
        "leftfoot", "foot.l", "foot_l", "mixamorig:leftfoot", "mixamorigleftfoot",
        "j_bip_l_foot", "cc_base_l_foot",
    ),
    "foot.R": (
        "rightfoot", "foot.r", "foot_r", "mixamorig:rightfoot", "mixamorigrightfoot",
        "j_bip_r_foot", "cc_base_r_foot",
    ),
}

# Namespaced Maya-style deform joints (private reference rigs, not Mixamo).
# Examples: L_arm_1_joint, L_leg_1_joint, M_spine_1_joint .. M_spine_7_joint
_NS = [
    (re.compile(r"(?:^|[|:.\s])L_arm_1(?:_joint)?$", re.I), "upperarm.L"),
    (re.compile(r"(?:^|[|:.\s])L_arm_2(?:_joint)?$", re.I), "forearm.L"),
    (re.compile(r"(?:^|[|:.\s])L_arm_3(?:_joint)?$", re.I), "hand.L"),
    (re.compile(r"(?:^|[|:.\s])R_arm_1(?:_joint)?$", re.I), "upperarm.R"),
    (re.compile(r"(?:^|[|:.\s])R_arm_2(?:_joint)?$", re.I), "forearm.R"),
    (re.compile(r"(?:^|[|:.\s])R_arm_3(?:_joint)?$", re.I), "hand.R"),
    (re.compile(r"(?:^|[|:.\s])L_leg_1(?:_joint)?$", re.I), "thigh.L"),
    (re.compile(r"(?:^|[|:.\s])L_leg_2(?:_joint)?$", re.I), "shin.L"),
    (re.compile(r"(?:^|[|:.\s])L_leg_3(?:_joint)?$", re.I), "foot.L"),
    (re.compile(r"(?:^|[|:.\s])R_leg_1(?:_joint)?$", re.I), "thigh.R"),
    (re.compile(r"(?:^|[|:.\s])R_leg_2(?:_joint)?$", re.I), "shin.R"),
    (re.compile(r"(?:^|[|:.\s])R_leg_3(?:_joint)?$", re.I), "foot.R"),
    (re.compile(r"(?:^|[|:.\s])M_spine_1(?:_joint)?$", re.I), "hips"),
    (re.compile(r"(?:^|[|:.\s])M_spine_[23](?:_joint)?$", re.I), "spine"),
    (re.compile(r"(?:^|[|:.\s])M_spine_[45](?:_joint)?$", re.I), "chest"),
    (re.compile(r"(?:^|[|:.\s])M_spine_6(?:_joint)?$", re.I), "neck"),
    (re.compile(r"(?:^|[|:.\s])M_spine_7(?:_joint)?$", re.I), "head"),
    (re.compile(r"(?:^|[|:.\s])M_head(?:_joint)?$", re.I), "head"),
    (re.compile(r"(?:^|[|:.\s])M_neck(?:_joint)?$", re.I), "neck"),
]

# Helper / driven bones: never used as deform roles. FBX exports usually drop
# driven correctives anyway; skip these so they cannot steal a Mixamo match.
_SKIP_RE = re.compile(
    r"(?:_scale_joint|_stretchRig_twist_\d+_joint|_psd_|_twist_\d+_joint"
    r"|_corrective|_twistEnd|_roll_|_IK_|_FK_pole)",
    re.I,
)

LIMB_ROLES = (
    "upperarm.L", "forearm.L", "upperarm.R", "forearm.R",
    "thigh.L", "shin.L", "thigh.R", "shin.R",
)

BODY_REGIONS = {
    "torso": ("hips", "spine", "chest"),
    "head": ("neck", "head"),
    "arm.L": ("upperarm.L", "forearm.L", "hand.L"),
    "arm.R": ("upperarm.R", "forearm.R", "hand.R"),
    "leg.L": ("thigh.L", "shin.L", "foot.L"),
    "leg.R": ("thigh.R", "shin.R", "foot.R"),
}

DEFAULT_MAP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bone_maps", "common.json")


def _norm(name: str) -> str:
    return (name or "").strip().lower().replace(" ", "").replace("-", "").replace("_", "").replace(":", "")


def is_helper_bone(name: str) -> bool:
    return bool(_SKIP_RE.search(name or ""))


def load_bone_map_file(path) -> dict:
    """User-editable JSON: {"roles": {"upperarm.L": "L_arm_1_joint", ...}} or a flat role→name map."""
    if not path:
        return {}
    path = os.path.abspath(os.path.expanduser(path))
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and isinstance(data.get("roles"), dict):
        return {str(k): str(v) for k, v in data["roles"].items()}
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items() if not str(k).startswith("_")}
    return {}


def map_bones(node_names, user_map=None) -> dict:
    """Return {role: node_index} using user map, namespaced patterns, then aliases."""
    user_map = user_map or {}
    names = list(node_names)
    by_norm = {}
    for i, n in enumerate(names):
        if is_helper_bone(n):
            continue
        by_norm.setdefault(_norm(n), i)
    out = {}

    def _bind(role, node_i):
        if role not in out and 0 <= node_i < len(names) and not is_helper_bone(names[node_i]):
            out[role] = node_i

    for role, want_name in user_map.items():
        want = _norm(str(want_name))
        if want in by_norm:
            _bind(role, by_norm[want])
            continue
        for i, n in enumerate(names):
            if n == want_name or n.endswith(want_name):
                _bind(role, i)
                break

    for role, aliases in ROLE_ALIASES.items():
        if role in out:
            continue
        for al in aliases:
            k = _norm(al)
            if k in by_norm:
                _bind(role, by_norm[k])
                break
        if role in out:
            continue
        for nn, i in by_norm.items():
            if _norm(role) in nn or any(_norm(al) in nn and len(al) > 4 for al in aliases):
                _bind(role, i)
                break

    # Namespaced Maya-style names fill roles Mixamo/VRM/AccuRIG aliases missed.
    for i, n in enumerate(names):
        if is_helper_bone(n):
            continue
        leaf = (n or "").split(":")[-1].split("|")[-1]
        for rx, role in _NS:
            if role in out:
                continue
            if rx.search(leaf) or rx.search(n or ""):
                _bind(role, i)
                break
    return out
