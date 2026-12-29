"""TokenHub 3D request payloads, aligned with the international public docs.

Host: https://tokenhub-intl.tencentcloudmaas.com
Submit: POST /v1/api/3d/submit  Query: POST /v1/api/3d/query  Models: GET /v1/models

No paid calls happen here — this module only builds JSON.
"""

from __future__ import annotations

import copy

# International model list (product 1300, "3D Generation") as of the extracted docs.
INTL_3D_GENERATORS = (
    "hy-3d-3.6",
    "hy-3d-3.1",
    "hy-3d-express",
    "tripo-3d-3.1",
    "tripo-3d-p1",
    "hi3d-2.1",
    "hi3d-3.0",
    "rodin-gen-3d-2.5",
)

# Documented on the international Tripo generation page, omitted from the model-list table.
INTL_TRIPO_PAGE_ONLY = ("tripo-3d-p2",)

# Documented only on the China-mainland TokenHub guide (product 1823).
CHINA_MAINLAND_ONLY = ("hy-3d-3.0",)

INTL_POSTPROCESS = (
    "hy-3d-component",
    "hy-3d-format",
    "hy-3d-retopology",
    "hy-3d-rigging",
    "hy-3d-texture",
    "hy-3d-uv",
    "tripo-3d-rigging-check",
    "tripo-3d-rigging",
    "tripo-3d-animation",
    "tripo-3d-format",
    "tripo-3d-retopology",
    "tripo-3d-texture",
)

HY3D_MV_VIEWS = ("back", "left", "right", "top", "bottom", "left_front", "right_front")
TRIPO_MV_VIEWS = ("front", "back", "left", "right")

FACE_COUNT_RANGE = {
    "hy-3d-3.6": (1000, 2_000_000),
    "hy-3d-3.1": (3000, 1_500_000),
    "hy-3d-3.0": (3000, 1_500_000),
}

# USD per credit from TokenHub model pricing (product 1300 / 78937, 2026-12-28).
USD_PER_CREDIT = {
    "tripo": 0.01,
    "hy3d": 0.02,
}

# Conservative *estimates* when options are unknown. Not a bill.
# Live jobs report credits_consumed / result_credit_consumed.
CREDIT_ESTIMATE = {
    "hy-3d-express": 25,
    "hy-3d-3.6": 100,
    "hy-3d-3.1": 60,
    "hy-3d-3.0": 60,
    "tripo-3d-3.1": 30,
    "tripo-3d-p2": 30,
    "tripo-3d-p1": 50,
    "hy-3d-retopology": 50,
    "tripo-3d-retopology": 35,
    "tripo-3d-rigging-check": 0,
    "tripo-3d-rigging": 25,
    "hy-3d-rigging": 10,
    "tripo-3d-animation": 10,
    "hy-3d-component": 30,
    "hy-3d-texture": 30,
    "tripo-3d-texture": 20,
    "hy-3d-uv": 10,
    "hy-3d-format": 5,
    "tripo-3d-format": 10,
}

PIPELINE_STAGES = ("generate", "retopo", "rig_check", "rig", "animate")

# Models that must NOT receive generate_type / face_count / multi_view_images.
EXPRESS_UNSUPPORTED = frozenset(
    ("generate_type", "face_count", "multi_view_images", "tex_res", "tex_fmt", "seam_less", "bake_lighting", "ao_strength", "polygon_type")
)


class PayloadError(ValueError):
    pass


def model_family(model: str) -> str:
    m = (model or "").strip().lower()
    if m.startswith("tripo"):
        return "tripo"
    if m.startswith("hi3d") or m.startswith("rodin"):
        return "other"
    return "hy3d"


def model_availability_note(model: str) -> str:
    m = (model or "").strip().lower()
    if m in CHINA_MAINLAND_ONLY:
        return (
            f"{m} is documented on the China-mainland TokenHub guide only, "
            "not on the international 3D model list. Confirm with GET /v1/models before spending credits."
        )
    if m in INTL_TRIPO_PAGE_ONLY:
        return (
            f"{m} is documented on the international Tripo generation page but omitted from the "
            "international model-list table. Confirm with GET /v1/models before spending credits."
        )
    return ""


def clamp_int(value, lo, hi):
    return max(int(lo), min(int(hi), int(value)))


def clamp_face_count(model: str, face_count: int) -> int:
    lo, hi = FACE_COUNT_RANGE.get(model, (1000, 2_000_000))
    return clamp_int(face_count, lo, hi)


def tripo_face_limit(model: str, face_limit: int, *, quad: bool = False, smart_low_poly: bool = False, geometry_quality: str = "standard") -> int:
    """Clamp Tripo face_limit per documented ranges. 0 means omit (adaptive)."""
    fl = int(face_limit or 0)
    if fl <= 0:
        return 0
    if smart_low_poly and model == "tripo-3d-3.1":
        return clamp_int(fl, 500, 10_000 if quad else 20_000)
    if model == "tripo-3d-p1":
        return clamp_int(fl, 50, 20_000)
    if model == "tripo-3d-p2":
        return clamp_int(fl, 48, 25_000 if quad else 50_000)
    # tripo-3d-3.1 (and unknown tripo generators): quad max 150k, detailed/ultra 2M, else 1.5M
    if quad:
        return clamp_int(fl, 500, 150_000)
    hi = 2_000_000 if (geometry_quality or "").lower() in ("detailed", "ultra", "extreme") else 1_500_000
    return clamp_int(fl, 500, hi)


def extra_result_format(value) -> str:
    extra = (value or "").strip().upper()
    if extra in ("", "DEFAULT"):
        return ""
    return extra


def build_generate_payload(req: dict) -> dict:
    """Build a TokenHub *generation* submit body. Does not perform I/O.

    `req` uses the studio field names (model, views with url/data, generate_type, …).
    Image URLs must already be resolved — this function never uploads.
    """
    model = (req.get("model") or "hy-3d-3.6").strip()
    views = req.get("views") or {}
    front = views.get("front") or {}
    extra_view_keys = [k for k in HY3D_MV_VIEWS if views.get(k)]
    is_multiview = bool(extra_view_keys)
    is_tripo = model_family(model) == "tripo"

    if is_tripo:
        return _tripo_generate(model, req, views, front, is_multiview)
    if model == "hy-3d-express":
        return _express_generate(req, front, is_multiview)
    return _hunyuan_generate(model, req, views, front, extra_view_keys, is_multiview)


def _front_url_or_b64(front: dict, payload: dict) -> None:
    if front.get("url"):
        payload["image_url"] = str(front["url"]).strip()
        return
    b64 = front.get("data_b64") or front.get("image_base64") or ""
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    if not b64:
        raise PayloadError("Front image URL or base64 is required.")
    payload["image_base64"] = b64


def _express_generate(req: dict, front: dict, is_multiview: bool) -> dict:
    if is_multiview:
        raise PayloadError(
            "hy-3d-express does not document multi_view_images. Drop only a Front view, "
            "or pick hy-3d-3.6 / hy-3d-3.1 / Tripo for multi-view."
        )
    payload = {"model": "hy-3d-express"}
    prompt = (req.get("prompt") or "").strip()
    if prompt and (front.get("url") or front.get("data_b64") or front.get("image_base64")):
        raise PayloadError("hy-3d-express: prompt cannot coexist with an image.")
    if prompt:
        payload["prompt"] = prompt
    elif front:
        _front_url_or_b64(front, payload)
    else:
        raise PayloadError("hy-3d-express needs a prompt or a Front image.")

    extra_fmt = extra_result_format(req.get("result_format"))
    if extra_fmt:
        payload["result_format"] = extra_fmt

    gen = (req.get("generate_type") or "Normal").strip()
    enable_geometry = bool(req.get("enable_geometry")) or gen == "Geometry"
    if enable_geometry:
        payload["enable_geometry"] = True
    else:
        if "enable_pbr" in req:
            payload["enable_pbr"] = bool(req.get("enable_pbr"))
    return payload


def _hunyuan_generate(model, req, views, front, extra_view_keys, is_multiview) -> dict:
    gen = (req.get("generate_type") or "Normal").strip()
    if model == "hy-3d-3.1" and gen == "LowPoly":
        raise PayloadError("LowPoly is a hy-3d-3.0-only mode; hy-3d-3.1 documents Normal | Geometry | Sketch.")
    payload = {"model": model, "generate_type": gen}

    if "face_count" in req and req["face_count"] is not None:
        payload["face_count"] = clamp_face_count(model, int(req.get("face_count") or 500000))

    if gen == "Normal":
        if "enable_pbr" in req:
            payload["enable_pbr"] = bool(req.get("enable_pbr"))
        if model == "hy-3d-3.6":
            payload["tex_res"] = req.get("tex_res") or "4k"
            payload["tex_fmt"] = req.get("tex_fmt") or "jpeg"
            payload["seam_less"] = bool(req.get("seam_less", False))
            payload["bake_lighting"] = bool(req.get("bake_lighting", False))
            if is_multiview:
                ao = float(req.get("ao_strength") or 0.0)
                if ao > 0:
                    payload["ao_strength"] = ao
        if model == "hy-3d-3.0" and req.get("polygon_type"):
            payload["polygon_type"] = req["polygon_type"]
    elif gen == "LowPoly" and model == "hy-3d-3.0":
        payload.pop("face_count", None)
        if req.get("polygon_type"):
            payload["polygon_type"] = req["polygon_type"]

    extra_fmt = extra_result_format(req.get("result_format"))
    if extra_fmt:
        payload["result_format"] = extra_fmt

    prompt = (req.get("prompt") or "").strip()
    if not is_multiview:
        if prompt and not (front.get("url") or front.get("data_b64") or front.get("image_base64")):
            payload["prompt"] = prompt
        elif front:
            if prompt and model == "hy-3d-3.1" and gen == "Sketch":
                payload["prompt"] = prompt
                _front_url_or_b64(front, payload)
            else:
                _front_url_or_b64(front, payload)
        elif prompt:
            payload["prompt"] = prompt
        else:
            raise PayloadError("Front image or prompt is required.")
    else:
        f_url = (front.get("url") or "").strip()
        if not f_url:
            raise PayloadError("Hunyuan multi-view requires a hosted Front image_url (front goes in image_url, extras in multi_view_images).")
        payload["image_url"] = f_url
        mv = []
        for vk in extra_view_keys:
            item = views[vk]
            vurl = (item.get("url") or "").strip()
            if not vurl:
                raise PayloadError(f"Hunyuan multi-view '{vk}' is missing a hosted URL.")
            mv.append({"view_type": vk, "view_image_url": vurl})
        payload["multi_view_images"] = mv
    return payload


def _tripo_generate(model, req, views, front, is_multiview) -> dict:
    payload = {"model": model}
    prompt = (req.get("prompt") or "").strip()
    if prompt and not (front.get("url") or is_multiview):
        payload["prompt"] = prompt[:1024]
        _tripo_flags(payload, model, req)
        return payload

    f_url = (front.get("url") or "").strip()
    if not f_url and not prompt:
        raise PayloadError("Tripo generation needs a Front image URL, multi-view URLs, or a prompt.")
    if not is_multiview:
        payload["input"] = f_url
    else:
        if not f_url:
            raise PayloadError("Tripo multi-view requires a Front image URL.")
        mv_obj = {"front": f_url}
        n = 1
        for vk in ("back", "left", "right"):
            item = views.get(vk)
            if not item:
                continue
            u = (item.get("url") or "").strip()
            if u:
                mv_obj[vk] = u
                n += 1
        if n < 2:
            raise PayloadError("Tripo multi-view needs Front plus at least one of back/left/right.")
        # Documented shape: array of one object with front/back/left/right keys.
        payload["inputs"] = [mv_obj]

    _tripo_flags(payload, model, req)
    return payload


def _req_flag(req: dict, official, studio, default):
    """Prefer official TokenHub field names; studio UI still uses tripo_* keys."""
    if official in req and req[official] is not None:
        return req[official]
    if studio in req and req[studio] is not None:
        return req[studio]
    return default


def _tripo_flags(payload: dict, model: str, req: dict) -> None:
    t_tex = bool(_req_flag(req, "texture", "tripo_texture", True))
    t_pbr = bool(_req_flag(req, "pbr", "tripo_pbr", True))
    t_quad = bool(_req_flag(req, "quad", "tripo_quad", False))
    t_tq = str(_req_flag(req, "texture_quality", "tripo_tex_quality", "standard") or "standard").strip()
    t_gq = str(_req_flag(req, "geometry_quality", "tripo_geo_quality", "standard") or "standard").strip()
    t_align = str(_req_flag(req, "texture_alignment", "tripo_tex_align", "original_image") or "original_image").strip()
    t_low = bool(_req_flag(req, "smart_low_poly", "tripo_smart_low_poly", False))
    t_delight = bool(_req_flag(req, "delight", "tripo_delight", True))

    payload["texture"] = t_tex
    payload["pbr"] = t_pbr
    if t_tex or t_pbr:
        payload["texture_quality"] = t_tq
        payload["texture_alignment"] = t_align
        if t_tq == "fast" or not t_delight:
            payload["texture_version"] = "v3.5-20260815"
            payload["delight"] = t_delight
    if model == "tripo-3d-3.1":
        payload["geometry_quality"] = t_gq
        if t_low:
            payload["smart_low_poly"] = True
    if model in ("tripo-3d-3.1", "tripo-3d-p2") and t_quad:
        payload["quad"] = True
    fl = int(_req_flag(req, "face_limit", "tripo_face_limit", 0) or 0)
    fl = tripo_face_limit(model, fl, quad=t_quad, smart_low_poly=t_low, geometry_quality=t_gq)
    if fl > 0:
        payload["face_limit"] = fl
    # Never set export_orientation when the model may be rigged / retopo'd later.
    if req.get("export_orientation") and req.get("allow_export_orientation"):
        payload["export_orientation"] = req["export_orientation"]


def build_postprocess_payload(stage: str, req: dict) -> dict:
    """Build retopo / rig-check / rig / animate / format / component submit bodies."""
    stage = (stage or "").strip().lower()
    model = (req.get("model") or "").strip()
    if stage == "generate":
        return build_generate_payload(req)
    if stage == "retopo":
        return _retopo(model, req)
    if stage == "rig_check":
        return _rig_check(req)
    if stage == "rig":
        return _rig(model, req)
    if stage == "animate":
        return _animate(req)
    if stage in ("format", "convert"):
        return _format(model, req)
    if stage == "component":
        return {"model": "hy-3d-component", "file": _file_url(req), "enable_post_process": bool(req.get("enable_post_process", False))}
    if stage == "texture":
        return _texture(model, req)
    raise PayloadError(f"Unknown pipeline stage: {stage}")


def _url(req: dict) -> str:
    u = (req.get("input") or req.get("url") or req.get("file_url") or "").strip()
    if not u:
        raise PayloadError("Post-process stages need a public model URL (or, for animation, a rigged task id).")
    return u


def _file_url(req: dict) -> dict:
    entry = {"url": _url(req)}
    t = (req.get("file_type") or req.get("type") or "").strip()
    if t:
        entry["type"] = t
    return entry


def _retopo(model: str, req: dict) -> dict:
    model = model or "tripo-3d-retopology"
    if model.startswith("hy"):
        payload = {
            "model": "hy-3d-retopology",
            "file_3d": _file_url(req),
            "polygon_type": req.get("polygon_type") or "quadrilateral",
            "face_level": req.get("face_level") or "medium",
        }
        return payload
    payload = {"model": "tripo-3d-retopology", "input": _url(req)}
    ver = req.get("model_version") or "v3.0"
    payload["model_version"] = ver
    if req.get("quad"):
        payload["quad"] = True
    fl = int(req.get("face_limit") or req.get("tripo_face_limit") or 0)
    if ver in ("v3.0", "v2.0"):
        if fl:
            payload["face_limit"] = clamp_int(fl, 500, 10_000 if payload.get("quad") else 20_000)
        # bake defaults true on the API; send it so textures are preserved on the GLB.
        payload["bake"] = True if req.get("bake") is None else bool(req.get("bake"))
        if ver == "v3.0" and req.get("smart_uv", True):
            payload["smart_uv"] = True
    else:
        if not fl:
            raise PayloadError("tripo-3d-retopology v1.0 requires face_limit.")
        payload["face_limit"] = clamp_int(fl, 1, 150_000 if req.get("quad") else 2_000_000)
    return payload


def _rig_check(req: dict) -> dict:
    u = _url(req)
    if not u.lower().split("?", 1)[0].endswith(".glb"):
        raise PayloadError("tripo-3d-rigging-check documents GLB-only input.")
    return {"model": "tripo-3d-rigging-check", "input": u}


def _rig(model: str, req: dict) -> dict:
    model = model or "tripo-3d-rigging"
    if model.startswith("hy"):
        payload = {"model": "hy-3d-rigging", "file_3d": _file_url(req)}
        mt = req.get("motion_type")
        if mt is not None and mt != "" and int(mt) != 0:
            payload["motion_type"] = int(mt)
        return payload
    payload = {
        "model": "tripo-3d-rigging",
        "input": _url(req),
        "rig_type": req.get("rig_type") or "biped",
        "spec": req.get("spec") or "mixamo",
        "out_format": req.get("out_format") or "glb",
    }
    return payload


def _animate(req: dict) -> dict:
    # Docs: input is the *id of the rigged (bound) model task*, not a URL.
    task_id = (req.get("input") or req.get("rig_task_id") or req.get("task_id") or "").strip()
    if not task_id:
        raise PayloadError(
            "tripo-3d-animation.input must be the rigged model *task id* (not a file URL). "
            "Run rig first and pass that task's id."
        )
    if task_id.lower().startswith("http"):
        raise PayloadError("tripo-3d-animation.input is a task id, not a URL.")
    payload = {
        "model": "tripo-3d-animation",
        "input": task_id,
        "out_format": req.get("out_format") or "glb",
        "export_with_geometry": bool(req.get("export_with_geometry", True)),
        "animate_in_place": bool(req.get("animate_in_place", True)),
    }
    animations = req.get("animations")
    animation = (req.get("animation") or "").strip()
    if animations:
        if len(animations) > 5:
            raise PayloadError("tripo-3d-animation allows at most 5 presets in `animations`.")
        payload["animations"] = list(animations)
    elif animation:
        payload["animation"] = animation
    else:
        payload["animation"] = "preset:walk"
    return payload


def _format(model: str, req: dict) -> dict:
    model = model or "tripo-3d-format"
    if model.startswith("hy"):
        return {
            "model": "hy-3d-format",
            "file": _file_url(req),
            "format": (req.get("format") or "GLB").upper(),
        }
    payload = {"model": "tripo-3d-format", "input": _url(req), "format": (req.get("format") or "GLB").upper()}
    if req.get("with_animation") is not None:
        payload["with_animation"] = bool(req.get("with_animation"))
    if req.get("animate_in_place") is not None:
        payload["animate_in_place"] = bool(req.get("animate_in_place"))
    return payload


def _texture(model: str, req: dict) -> dict:
    model = model or "tripo-3d-texture"
    if model.startswith("hy"):
        payload = {"model": "hy-3d-texture", "file_3d": _file_url(req)}
        if req.get("image_url"):
            payload["image"] = {"url": req["image_url"]}
        elif req.get("image_base64"):
            payload["image"] = {"base64": req["image_base64"]}
        if "enable_pbr" in req:
            payload["enable_pbr"] = bool(req["enable_pbr"])
        return payload
    payload = {"model": "tripo-3d-texture", "input": _url(req)}
    if req.get("texture_prompt"):
        payload["texture_prompt"] = req["texture_prompt"]
    return payload


def hosting_requirement(stage: str, *, has_task_id: bool, has_result_url: bool) -> dict:
    """Explain when a public URL is required. Animation can use a task id."""
    stage = (stage or "").strip().lower()
    if stage in ("generate",):
        return {"required": False, "reason": "Generation uploads view images only when they are not already HTTPS URLs."}
    if stage == "animate":
        if has_task_id:
            return {"required": False, "reason": "tripo-3d-animation takes the rigged task id; no file hosting."}
        return {
            "required": True,
            "reason": "tripo-3d-animation documents input as the bound-model task id. Re-run rig if the id expired (24h).",
        }
    if has_result_url:
        return {
            "required": False,
            "reason": "Reusing the previous stage's TokenHub result URL (valid ~24h). No extra public upload.",
        }
    return {
        "required": True,
        "reason": (
            "Retopo/rig/format need a publicly reachable model URL. Prefer the previous job's result URL. "
            "Uploading a local GLB to an anonymous public host is opt-in only (allow_public_upload)."
        ),
    }


def strip_unsupported_express(payload: dict) -> dict:
    """Safety net if a caller merged Hunyuan fields onto Express."""
    out = copy.deepcopy(payload)
    if out.get("model") != "hy-3d-express":
        return out
    for k in EXPRESS_UNSUPPORTED:
        out.pop(k, None)
    return out


def usd_for_credits(model: str, credits) -> float:
    fam = model_family(model)
    rate = USD_PER_CREDIT.get(fam, 0.01)
    try:
        n = float(credits or 0)
    except (TypeError, ValueError):
        n = 0.0
    return round(n * rate, 4)


def _n_views(req: dict) -> int:
    views = req.get("views") or {}
    n = 0
    for k in ("front", "back", "left", "right"):
        slot = views.get(k) or {}
        if slot.get("url") or slot.get("image_base64"):
            n += 1
    if req.get("inputs"):
        return max(n, 2)
    extras = req.get("multi_view_images") or []
    if extras:
        return max(n, 1 + len(extras))
    return n


def _has_image(req: dict) -> bool:
    views = req.get("views") or {}
    front = views.get("front") or {}
    return bool(
        req.get("input")
        or req.get("url")
        or req.get("image_url")
        or front.get("url")
        or front.get("image_base64")
    )


def _tripo_generate_credits(model: str, req: dict) -> int:
    texture = _req_flag(req, "texture", "tripo_texture", True)
    nv = _n_views(req)
    has_img = _has_image(req)
    p1 = model == "tripo-3d-p1"
    if not req:
        return 50 if p1 else 30
    if nv >= 2 or has_img:
        if p1:
            base = 50 if texture else 40
        else:
            base = 30 if texture else 20
    elif req.get("prompt"):
        if p1:
            base = 40 if texture else 30
        else:
            base = 20 if texture else 10
    else:
        base = 50 if p1 else 30
    if p1:
        return int(base)
    tq = str(_req_flag(req, "texture_quality", "tripo_tex_quality", "standard") or "standard").lower()
    if tq in ("detailed", "hd"):
        base += 10
    elif tq in ("extreme", "8k"):
        base += 20
    gq = str(_req_flag(req, "geometry_quality", "tripo_geo_quality", "standard") or "standard").lower()
    if gq in ("detailed", "ultra"):
        base += 20
    if _req_flag(req, "quad", "tripo_quad", False):
        base += 5
    if _req_flag(req, "smart_low_poly", "tripo_smart_low_poly", False):
        base += 10
    if req.get("generate_parts"):
        base += 20
    return int(base)


def estimate_credits(model: str, req: dict | None = None) -> int:
    """Option-aware credit estimate from official TokenHub pricing (78937)."""
    req = req or {}
    m = (model or "").strip()
    if m == "tripo-3d-rigging-check":
        return 0
    if m == "tripo-3d-rigging":
        return 25
    if m == "tripo-3d-animation":
        anims = req.get("animations")
        if anims:
            return 10 * max(1, len(anims))
        return 10
    if m == "tripo-3d-retopology":
        ver = (req.get("model_version") or "v3.0").strip()
        if ver == "v1.0":
            return 10
        if ver == "v2.0":
            return 30
        return 40 if req.get("quad") else 35
    if m == "hy-3d-retopology":
        return 50
    if m == "hy-3d-rigging":
        return 10
    if m == "hy-3d-express":
        pbr = req.get("enable_pbr")
        if pbr is False:
            return 15
        return 25
    if m == "hy-3d-3.6":
        nv = _n_views(req)
        gtype = (req.get("generate_type") or "Normal").lower()
        textured = gtype not in ("geometry",)
        if not req:
            return 100
        if nv >= 2:
            return 100 if textured else 40
        return 70 if textured else 30
    if m in ("hy-3d-3.1", "hy-3d-3.0"):
        if not req:
            return 60
        gtype = (req.get("generate_type") or "Normal").lower()
        base = {"normal": 20, "geometry": 15, "sketch": 25}.get(gtype, 20)
        if _n_views(req) >= 2:
            base += 10
        if req.get("enable_pbr"):
            base += 10
        if req.get("face_count"):
            base += 10
        if req.get("result_format") or req.get("file_type"):
            base += 5
        return base
    if m in ("tripo-3d-3.1", "tripo-3d-p1", "tripo-3d-p2"):
        return _tripo_generate_credits(m, req)
    return int(CREDIT_ESTIMATE.get(m, 20))
