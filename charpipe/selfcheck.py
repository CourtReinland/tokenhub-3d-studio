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
from .glb import posed_positions, skin_positions, write_glb
from .mesh_parts import detect_length_unit
from .metrics import (
    deformation_rom,
    likeness_vs_images,
    mesh_defects,
    overall_score,
    limb_thickness,
    skeleton_quality,
    weight_quality,
    not_run,
)
from .repair import NOT_AUTO_REPAIRED
from .paths import blender_bin, blender_note, ffmpeg_bin
from .repair import apply_repairs
from .sheet import build_sheet, build_sheet_from_blender
from .video import encode_frame_dirs, turntable_and_motion


def _load_model(path, cache_dir=None) -> dict:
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
        from .config import cache_dir as qa_cache
        dest_dir = cache_dir or qa_cache("import")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.splitext(os.path.basename(path))[0] + ".charpipe.glb")
        glb_path = import_to_glb(path, dest_path=dest)
        mesh = glbmod.read_glb(glb_path)
        return {"mesh": mesh, "path": path, "loader": "blender", "converted": glb_path}
    raise RuntimeError(f"Unsupported model type {ext}. Use GLB (or FBX with Blender).")


def evaluate(mesh, *, ref_images=None, reference_mesh=None, bone_map=None, held_out=None,
             skip_rom=False, skip_pose_frames=False, overlay_path=None):
    held_out = held_out or ("back", "three_quarter")
    loop_views = None
    if ref_images:
        loop_views = [v for v in ref_images if v not in held_out]
    rest = posed_positions(mesh, None)
    checks = [
        mesh_defects(mesh),
        skeleton_quality(mesh, bone_map),
        limb_thickness(mesh, bone_map),
        weight_quality(mesh),
        likeness_vs_images(
            rest, mesh.indices, ref_images or {}, loop_views=loop_views,
            overlay_path=overlay_path,
        ),
        deformation_rom(mesh, bone_map, reference_mesh, skip_candidate=skip_rom),
    ]
    from .metrics import _pose_overrides_for_rom
    poses = _pose_overrides_for_rom(mesh, bone_map)
    frames = None
    poses_ran = []
    n_anim = int((mesh.extras or {}).get("animation_count") or 0)
    if n_anim:
        checks.append(not_run(
            "motion_loop",
            f"{n_anim} animation track(s) present — sampled in Blender when CHARPIPE_BLENDER is set.",
        ))
    else:
        checks.append(not_run(
            "motion_loop",
            "No animation tracks. ROM poses are scored under deformation_rom, not as a fake loop.",
        ))
    # ROM frames for the diagnostic sheet / optional video. Skip when Blender
    # will measure and render — stdlib LBS on UV-split meshes is misleading.
    if not skip_pose_frames and len(poses) > 1:
        frames = [posed_positions(mesh, ov) for _, ov in poses]
        rest_f = frames[0]
        for name, pos in zip((n for n, _ in poses), frames):
            if name == "rest":
                continue
            if pos and rest_f and len(pos) == len(rest_f):
                jump = max(
                    ((pos[i][0] - rest_f[i][0]) ** 2 + (pos[i][1] - rest_f[i][1]) ** 2 + (pos[i][2] - rest_f[i][2]) ** 2) ** 0.5
                    for i in range(0, len(pos), 11)
                )
                if jump > 1e-5:
                    poses_ran.append(name)
        if len(frames) > 1:
            frames = frames + list(reversed(frames[1:-1])) + [frames[0]]
    score = overall_score(checks)
    return {"checks": checks, "score": score, "frames": frames, "poses_ran": poses_ran}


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
    overlay_path = os.path.join(out_dir, "likeness_overlay.png") if ref_images else None
    loaded = _load_model(model_path, cache_dir=os.path.join(out_dir, "cache"))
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
    current = mesh
    best = None
    accepted_repair = False
    before_rasters = None
    write_info = None

    from .metrics import _pose_overrides_for_rom

    use_blender = bool(blender_bin())

    def _posed_map(m, ev, rest_only=False):
        posed = {"rest": posed_positions(m, None)}
        if rest_only:
            return posed
        for name, ov in _pose_overrides_for_rom(m, bone_map):
            posed[name] = posed_positions(m, ov)
        return posed

    for it in range(max_repair_iters + 1):
        ev = evaluate(
            current, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map,
            skip_rom=use_blender, skip_pose_frames=use_blender,
            overlay_path=overlay_path,
        )
        posed = _posed_map(current, ev, rest_only=use_blender)
        sheet_path = os.path.join(out_dir, f"sheet_iter{it}.png")
        sheet = build_sheet(current, posed, checks=ev["checks"], out_path=sheet_path)
        if before_rasters is None:
            before_rasters = sheet.get("rest_rasters")
        rec = {
            "iteration": it,
            "score": ev["score"],
            "checks": ev["checks"],
            "sheet": sheet_path,
        }
        history.append(rec)
        score_val = ev["score"].get("score")
        if best is None or (score_val is not None and score_val > (best["score"]["score"] or -1)):
            best = {"mesh": current, "eval": ev, "iteration": it, "score": ev["score"]}

        if it >= max_repair_iters or not apply_repair:
            break
        candidate = current.clone()
        repair_log = apply_repairs(candidate)
        if not repair_log.get("mutated"):
            history[-1]["repair_applied"] = repair_log
            history[-1]["repair_kept"] = False
            history[-1]["repair_rejected_reason"] = "nothing changed"
            break
        ev2 = evaluate(
            candidate, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map,
            skip_rom=use_blender, skip_pose_frames=use_blender,
            overlay_path=overlay_path,
        )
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
    reuse_best = best["iteration"] == (history[-1]["iteration"] if history else 0) and not accepted_repair
    final_eval = best["eval"] if reuse_best else evaluate(
        final_mesh, ref_images=ref_images, reference_mesh=ref_mesh, bone_map=bone_map,
        skip_rom=use_blender, skip_pose_frames=use_blender,
        overlay_path=overlay_path,
    )
    posed = _posed_map(final_mesh, final_eval, rest_only=use_blender)
    frames = final_eval.get("frames") or [posed["rest"]]

    repaired_path = os.path.join(out_dir, "repaired.glb")
    write_info = write_glb(repaired_path, final_mesh)
    orig_copy = os.path.join(out_dir, "input.glb")
    src_glb = loaded.get("converted") or loaded["path"]
    try:
        if os.path.abspath(src_glb) != os.path.abspath(orig_copy):
            shutil.copy2(src_glb, orig_copy)
    except Exception:
        write_glb(orig_copy, mesh)

    sheet_path = os.path.join(out_dir, "diagnostic_sheet.png")
    blend = None
    renderer = "software_raster"
    b = blender_bin()
    if b:
        from .blender_backend import analyze_character
        blend_dir = os.path.join(out_dir, "blender")
        # When the GLB is a byte copy, import the original FBX/Blend so a
        # 60 fps clip is not resampled to the factory 24 fps scene.
        blend_src = repaired_path
        orig = loaded.get("path")
        if (
            write_info.get("mode") == "copy"
            and orig
            and os.path.splitext(orig)[1].lower() in (".fbx", ".blend")
            and os.path.isfile(orig)
        ):
            blend_src = orig
        blend = analyze_character(blend_src, blend_dir, timeout=1200)
        if blend.get("ok"):
            renderer = "blender_workbench"
            final_eval["checks"] = _merge_blender_checks(
                final_eval["checks"], blend,
                ref_images=ref_images, posed=posed, mesh=final_mesh,
                reference_mesh=ref_mesh, bone_map=bone_map,
                overlay_path=overlay_path,
            )
            final_eval["score"] = overall_score(final_eval["checks"])
            build_sheet_from_blender(blend, final_eval["checks"], sheet_path)
            video = encode_frame_dirs(
                blend.get("turntable_frames_dir"),
                blend.get("motion_frames_dir"),
                out_dir,
                fps_turntable=blend.get("turntable_fps") or 8,
                fps_motion=blend.get("motion_fps") or 24,
            )
        else:
            # Blender failed: fill in stdlib ROM so we still have a real score.
            posed = _posed_map(final_mesh, final_eval, rest_only=False)
            std_eval = evaluate(
                final_mesh, ref_images=ref_images, reference_mesh=ref_mesh,
                bone_map=bone_map, skip_rom=False, skip_pose_frames=False,
                overlay_path=overlay_path,
            )
            final_eval = std_eval
            frames = final_eval.get("frames") or [posed["rest"]]
            build_sheet(
                final_mesh, posed,
                before_rasters=before_rasters if accepted_repair else None,
                checks=final_eval["checks"],
                out_path=sheet_path,
            )
            video = turntable_and_motion(final_mesh, frames, out_dir)
            final_eval["checks"] = list(final_eval["checks"]) + [not_run(
                "blender_analyze",
                blend.get("error") or "Blender analyze failed.",
            )]
            final_eval["score"] = overall_score(final_eval["checks"])
    else:
        build_sheet(
            final_mesh, posed,
            before_rasters=before_rasters if accepted_repair else None,
            checks=final_eval["checks"],
            out_path=sheet_path,
        )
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
        "write_glb": write_info,
        "not_auto_repaired": list(NOT_AUTO_REPAIRED),
        "iterations": history,
        "checks": final_eval["checks"],
        "pose_directions": (blend or {}).get("deformation", {}).get("child_dirs") if blend else None,
        "artifacts": {
            "report": os.path.join(out_dir, "qa_report.json"),
            "sheet": sheet_path,
            "repaired_glb": repaired_path,
            "turntable": (video.get("turntable") or {}).get("path"),
            "motion": (video.get("motion") or {}).get("path"),
            "combined_video": (video.get("combined") or {}).get("path"),
            "likeness_overlay": overlay_path if overlay_path and os.path.isfile(overlay_path) else None,
            "blender_panels": (blend or {}).get("panels") if blend and blend.get("ok") else None,
        },
        "video": video,
        "motion_preview": (blend or {}).get("motion_preview") if blend else None,
        "reviewer": reviewer,
        "honesty": {
            "paid_api": False,
            "renderer": renderer,
            "likeness": "silhouette+color" if ref_images else "not_run",
            "glb_write": (write_info or {}).get("mode"),
            "blender_ok": bool(blend and blend.get("ok")),
            "note": (
                "Workbench renders, anatomical ROM, and animation sampling run in Blender 5.x when present. "
                "Untextured silhouettes are not a textured likeness score. "
                "Repaired GLB is a copy of the input unless a weight patch was applied."
                if b else
                blender_note()
            ),
        },
    }
    report_path = os.path.join(out_dir, "qa_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(_jsonable(report), f, indent=2)
    return report


def _merge_blender_checks(checks, blend, *, ref_images=None, posed=None, mesh=None,
                          reference_mesh=None, bone_map=None, overlay_path=None):
    """Replace ROM / motion / likeness with Blender-evaluated results when present.

    The stdlib `reference` block (known-good per-region stretch) is kept even
    though Blender replaces the rest of `deformation_rom`.
    """
    by = {c["name"]: c for c in checks}
    deform = blend.get("deformation")
    if deform:
        prev = by.get("deformation_rom") or {}
        merged = {"name": "deformation_rom", **deform}
        if reference_mesh is not None and mesh is not None:
            from .metrics import _reference_row
            merged["reference"] = _reference_row(
                mesh, bone_map, reference_mesh, deform.get("regions"),
            )
        elif prev.get("reference") and not merged.get("reference"):
            merged["reference"] = prev["reference"]
        by["deformation_rom"] = merged
    motion = blend.get("motion")
    if motion:
        by["motion_loop"] = {"name": "motion_loop", **motion}
    panels = blend.get("panels") or {}
    render_pngs = {}
    for view, key in (("front", "rest_front_tex"), ("left", "rest_left"), ("back", "rest_back"),
                      ("right", "rest_right"),
                      ("three_quarter", "rest_three_quarter")):
        if key in panels:
            render_pngs[view] = panels[key]
    if ref_images:
        rest = posed.get("rest") if posed else (mesh.positions if mesh else None)
        if rest is not None and mesh is not None:
            by["likeness"] = likeness_vs_images(
                rest, mesh.indices, ref_images,
                render_pngs=render_pngs,
                textured=True,
                overlay_path=overlay_path,
            )
    return [by[n] for n in ("mesh_topology", "skeleton_quality", "tube_limbs", "skin_weights",
                            "likeness", "deformation_rom", "motion_loop") if n in by]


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
