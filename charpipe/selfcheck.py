"""Local zero-cost self-check + bounded repair loop.

Works on any GLB (FBX via Blender when present). No TokenHub calls.
"""

from __future__ import annotations

import json
import os
import shutil
import time

from . import glb as glbmod
from .bones import load_bone_map_file, map_bones
from .glb import skin_positions, write_glb
from .mesh_parts import detect_length_unit
from .metrics import (
    deformation_rom,
    likeness_vs_images,
    mesh_defects,
    motion_loop_quality,
    overall_score,
    limb_thickness,
    weight_quality,
)
from .paths import blender_bin, blender_note, ffmpeg_bin
from .repair import apply_repairs
from .sheet import build_sheet
from .video import turntable_and_motion


def _load_model(path) -> dict:
    path = os.path.abspath(os.path.expanduser(path))
    ext = os.path.splitext(path)[1].lower()
    if ext == ".glb":
        mesh = glbmod.read_glb(path)
        return {"mesh": mesh, "path": path, "loader": "glb"}
    if ext in (".fbx", ".blend", ".obj", ".gltf"):
        b = blender_bin()
        if not b:
            raise RuntimeError(
                f"{ext} needs Blender to import. {blender_note()} "
                "Or convert to GLB first. Self-check of GLB works without Blender."
            )
        from .blender_backend import import_to_glb
        glb_path = import_to_glb(path)
        mesh = glbmod.read_glb(glb_path)
        return {"mesh": mesh, "path": path, "loader": "blender", "converted": glb_path}
    raise RuntimeError(f"Unsupported model type {ext}. Use GLB (or FBX with Blender).")


def evaluate(mesh, *, ref_images=None, reference_mesh=None, bone_map=None, held_out=None):
    held_out = held_out or ("back", "three_quarter")
    loop_views = None
    if ref_images:
        loop_views = [v for v in ref_images if v not in held_out]
    checks = [
        mesh_defects(mesh),
        limb_thickness(mesh, bone_map),
        weight_quality(mesh),
        likeness_vs_images(mesh.positions if not mesh.has_skin else skin_positions(mesh, None), mesh.indices, ref_images or {}, loop_views=loop_views),
        deformation_rom(mesh, bone_map, reference_mesh),
    ]
    # Local ROM frames as a stand-in motion clip when the file has no animation track.
    frames = None
    if mesh.has_skin:
        from .metrics import _pose_overrides_for_rom
        poses = _pose_overrides_for_rom(mesh, bone_map)
        frames = [skin_positions(mesh, ov) for _, ov in poses]
        # ping-pong so the last frame approaches the first (in-place loop continuity)
        if len(frames) > 1:
            frames = frames + list(reversed(frames[1:-1])) + [frames[0]]
        checks.append(motion_loop_quality(frames))
    else:
        checks.append(motion_loop_quality(None))
    score = overall_score(checks)
    return {"checks": checks, "score": score, "frames": frames}


def _check_dict(report):
    return {c["name"]: c for c in report["checks"]}


# ROM on a candy-wrapped mesh can false-PASS (posed bone moves nothing, stretch=1).
# After a useful rebind, stretch becomes real. Only likeness + topology gate a keep.
_REGRESSION_GATES = ("likeness", "mesh_topology")


def held_out_regressed(before, after) -> bool:
    """Refuse a repair if held-out likeness dropped or topology got worse."""
    b = _check_dict(before)
    a = _check_dict(after)
    lik_b, lik_a = b.get("likeness"), a.get("likeness")
    if lik_b and lik_a and lik_b.get("held_out_mean_iou") is not None and lik_a.get("held_out_mean_iou") is not None:
        if lik_a["held_out_mean_iou"] + 0.02 < lik_b["held_out_mean_iou"]:
            return True
    for name in _REGRESSION_GATES:
        bc, ac = b.get(name), a.get(name)
        if bc and ac and bc.get("status") == "PASS" and ac.get("status") == "FAIL":
            return True
    return False


def run_selfcheck(
    model_path,
    out_dir,
    *,
    ref_images=None,
    reference_model=None,
    bone_map=None,
    bone_map_file=None,
    max_repair_iters=2,
    apply_repair=True,
    reviewer_cmd=None,
):
    t0 = time.time()
    out_dir = os.path.abspath(os.path.expanduser(out_dir))
    os.makedirs(out_dir, exist_ok=True)
    loaded = _load_model(model_path)
    mesh = loaded["mesh"]
    if bone_map_file:
        file_map = load_bone_map_file(bone_map_file)
        bone_map = {**(file_map or {}), **(bone_map or {})}
    if bone_map and any(isinstance(v, str) for v in bone_map.values()):
        names = [n.get("name") for n in mesh.nodes]
        bone_map = map_bones(names, bone_map)
    ref_mesh = None
    if reference_model:
        ref_loaded = _load_model(reference_model)
        ref_mesh = ref_loaded["mesh"]

    history = []
    current = mesh.clone()
    best = None
    accepted_repair = False

    for it in range(max_repair_iters + 1):
        ev = evaluate(current, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map)
        posed = {"rest": skin_positions(current, None) if current.has_skin else current.positions}
        if ev["frames"]:
            from .metrics import _pose_overrides_for_rom
            poses = _pose_overrides_for_rom(current, bone_map)
            for name, ov in poses:
                posed[name] = skin_positions(current, ov)
        sheet_path = os.path.join(out_dir, f"sheet_iter{it}.png")
        sheet = build_sheet(current, posed, out_path=sheet_path)
        rec = {
            "iteration": it,
            "score": ev["score"],
            "checks": ev["checks"],
            "sheet": sheet_path,
        }
        history.append(rec)
        score_val = ev["score"].get("score")
        if best is None or (score_val is not None and score_val > (best["score"]["score"] or -1)):
            best = {"mesh": current.clone(), "eval": ev, "iteration": it, "score": ev["score"]}

        if it >= max_repair_iters or not apply_repair:
            break
        candidate = current.clone()
        repair_log = apply_repairs(candidate)
        ev2 = evaluate(candidate, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map)
        improved = (ev2["score"].get("score") or -1) > (ev["score"].get("score") or -1) + 1e-4
        if improved and not held_out_regressed(ev, ev2):
            current = candidate
            accepted_repair = True
            history[-1]["repair_applied"] = repair_log
            history[-1]["repair_kept"] = True
        else:
            history[-1]["repair_applied"] = repair_log
            history[-1]["repair_kept"] = False
            history[-1]["repair_rejected_reason"] = (
                "held-out regression" if improved else "score did not improve"
            )
            break

    final_mesh = best["mesh"]
    final_eval = evaluate(final_mesh, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map)
    posed = {"rest": skin_positions(final_mesh, None) if final_mesh.has_skin else final_mesh.positions}
    frames = final_eval.get("frames") or [posed["rest"]]
    from .metrics import _pose_overrides_for_rom
    if final_mesh.has_skin:
        for name, ov in _pose_overrides_for_rom(final_mesh, bone_map):
            posed[name] = skin_positions(final_mesh, ov)

    sheet_path = os.path.join(out_dir, "diagnostic_sheet.png")
    build_sheet(final_mesh, posed, out_path=sheet_path)
    repaired_path = os.path.join(out_dir, "repaired.glb")
    write_glb(repaired_path, final_mesh)
    orig_copy = os.path.join(out_dir, "input.glb")
    try:
        shutil.copy2(loaded.get("converted") or loaded["path"], orig_copy)
    except Exception:
        write_glb(orig_copy, mesh)

    video = turntable_and_motion(final_mesh, frames, out_dir)

    reviewer = {"status": "not_run", "reason": "No CHARPIPE_REVIEWER command configured."}
    cmd = reviewer_cmd or os.environ.get("CHARPIPE_REVIEWER")
    if cmd:
        reviewer = _run_reviewer(cmd, sheet_path, out_dir)

    report = {
        "status": final_eval["score"].get("status"),
        "score": final_eval["score"],
        "elapsed_sec": round(time.time() - t0, 3),
        "input": os.path.abspath(model_path),
        "loader": loaded.get("loader"),
        "blender": blender_note(),
        "ffmpeg": ffmpeg_bin() or "not found",
        "reference_model": os.path.abspath(reference_model) if reference_model else None,
        "ref_images": ref_images or {},
        "length_unit": detect_length_unit(final_mesh),
        "primitives": getattr(final_mesh, "primitives", None) or [],
        "fbx_note": "FBX exports usually lose driven correctives; compare deformation per body region, not bone-for-bone.",
        "repair_kept": accepted_repair,
        "iterations": history,
        "checks": final_eval["checks"],
        "artifacts": {
            "report": os.path.join(out_dir, "qa_report.json"),
            "sheet": sheet_path,
            "repaired_glb": repaired_path,
            "turntable": (video.get("turntable") or {}).get("path"),
            "motion": (video.get("motion") or {}).get("path"),
            "combined_video": (video.get("combined") or {}).get("path"),
        },
        "video": video,
        "reviewer": reviewer,
        "honesty": {
            "paid_api": False,
            "renderer": "software_raster",
            "note": "EEVEE/Cycles renders are not_run unless CHARPIPE_BLENDER is used by the optional blender backend.",
        },
    }
    report_path = os.path.join(out_dir, "qa_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(_jsonable(report), f, indent=2)
    return report


def _run_reviewer(cmd, sheet_path, out_dir):
    import subprocess
    # Never pass an API key. Only the sheet path and out dir.
    env = {k: v for k, v in os.environ.items() if "TOKENHUB" not in k.upper() and "API_KEY" not in k.upper()}
    try:
        r = subprocess.run(
            [cmd, sheet_path, out_dir],
            capture_output=True, text=True, timeout=120, env=env,
        )
        return {
            "status": "PASS" if r.returncode == 0 else "FAIL",
            "returncode": r.returncode,
            "stdout": (r.stdout or "")[-2000:],
            "stderr": (r.stderr or "")[-1000:],
        }
    except Exception as e:
        return {"status": "not_run", "reason": str(e)}


def _jsonable(obj):
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items() if k != "frames"}
    if isinstance(obj, (list, tuple)):
        if obj and isinstance(obj[0], tuple) and len(obj[0]) == 3 and isinstance(obj[0][0], float):
            return f"<{len(obj)} vec3>"
        return [_jsonable(x) for x in obj]
    return str(obj)
