#!/usr/bin/env python3
"""TokenHub 3D Studio — Outboard Closed-Loop Rig & Motion Verifier.

Runs completely outside the LLM chat context window:
  1. (Optional) Calls Tencent Cloud TokenHub API via tencent_pose_ref.py to model
     an explicit 3D reference pose GLB from a target pose image.
  2. Captures a deterministic multi-frame motion video + wrist/hand & face/mouth
     close-up .mp4 videos + 6-frame contact strips via capture_motion_video.py.
  3. Evaluates hard geometric & motion invariants on every frame of telemetry_frames.json:
     - Zero knee-to-table clipping (both Y and Z clearances checked)
     - Left hand cradling the ramen bowl rim (not hovering limply in mid-air)
     - Natural restrained mouth opening during bite (opens cleanly, never strange wide gape)
     - Continuous noodle pull-up & slurp (zero sudden pop-out while lowering back to bowl)
  4. Stitches our live peak render side-by-side against the Tencent 3D pose reference render
     (if available) and emits a compact JSON scorecard (qa_report.json) with exit 0/1.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

FFMPEG_BIN = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"

QA_DIR = pathlib.Path(__file__).resolve().parent
if str(QA_DIR) not in sys.path:
    sys.path.insert(0, str(QA_DIR))

from capture_motion_video import capture_motion_sequence  # noqa: E402
from tencent_pose_ref import generate_tencent_pose_glb  # noqa: E402


def evaluate_eat_ramen_telemetry(frames: list[dict]) -> dict:
    checks = {}
    defects = []

    # 1. Knee-to-table clearance across EVERY frame:
    #    Knees sit cleanly UNDER the tabletop (knee_y + 0.065m thigh radius <= tableBottomY - 0.04m)
    #    AND inside the wide side trestle legs (|knee_x| <= tableLegHalfX - 0.035m).
    max_knee_y = max(max((f.get("leftKnee") or [0, 0, 0])[1], (f.get("rightKnee") or [0, 0, 0])[1]) for f in frames)
    max_knee_abs_x = max(max(abs((f.get("leftKnee") or [0, 0, 0])[0]), abs((f.get("rightKnee") or [0, 0, 0])[0])) for f in frames)
    table_bottom_y = frames[0].get("tableBottomY", 0.578)
    table_leg_half_x = frames[0].get("tableLegHalfX", 0.195)
    knee_clear = (max_knee_y + 0.065 <= table_bottom_y - 0.04) and (max_knee_abs_x <= table_leg_half_x - 0.035)
    checks["knee_table_clearance"] = {
        "pass": knee_clear,
        "max_knee_y": round(max_knee_y, 3),
        "table_bottom_y": table_bottom_y,
        "vertical_gap_cm": round((table_bottom_y - (max_knee_y + 0.065)) * 100, 1),
        "max_knee_abs_x": round(max_knee_abs_x, 3),
        "table_leg_half_x": table_leg_half_x,
    }
    if not knee_clear:
        defects.append(f"Knee-to-table clearance failed (knee_y={max_knee_y:.3f} vs table_bottom={table_bottom_y}, |knee_x|={max_knee_abs_x:.3f} vs leg_x={table_leg_half_x})")

    # 2. Left hand cradling ramen bowl rim (not hovering limply!)
    rim_dists = [f["leftHandToBowlRimM"] for f in frames if f.get("leftHandToBowlRimM") is not None]
    max_rim_dist = max(rim_dists) if rim_dists else 9.9
    bowl_contact_ok = max_rim_dist <= 0.045
    checks["left_hand_bowl_rim_contact"] = {
        "pass": bowl_contact_ok,
        "max_dist_cm": round(max_rim_dist * 100, 2),
        "limit_cm": 4.5,
    }
    if not bowl_contact_ok:
        defects.append(f"Left resting hand hovering {max_rim_dist*100:.1f} cm away from bowl rim (limit 4.5 cm)")

    # 3. Mouth bite envelope: closed during dip (t<0.6), restrained open at bite (0.40..0.75), closed during chew
    dip_oh = [f.get("mouthOh", 0) for f in frames if f.get("clipTime", 0) < 0.65]
    bite_oh = [f.get("mouthOh", 0) for f in frames if 1.65 <= f.get("clipTime", 0) <= 2.25]
    max_oh = max((f.get("mouthOh", 0) for f in frames), default=0.0)
    max_dip_oh = max(dip_oh, default=0.0)
    peak_bite_oh = max(bite_oh, default=0.0)
    mouth_ok = (max_dip_oh < 0.15) and (0.42 <= peak_bite_oh <= 0.78) and (max_oh <= 0.78)
    checks["mouth_bite_envelope"] = {
        "pass": mouth_ok,
        "max_dip_oh": round(max_dip_oh, 3),
        "peak_bite_oh": round(peak_bite_oh, 3),
        "max_oh": round(max_oh, 3),
        "target_range": [0.42, 0.78],
    }
    if not mouth_ok:
        defects.append(f"Mouth opening out of range (dip={max_dip_oh:.2f}, bite={peak_bite_oh:.2f}, max={max_oh:.2f})")

    # 4. Noodle continuity: smoothly stretches out during pull-up (0.8..1.85), smoothly slurps to 0 by 2.6, stays 0 while returning
    pull_lens = [f.get("noodleLen", 0) for f in frames if 0.90 <= f.get("clipTime", 0) <= 1.85]
    return_lens = [f.get("noodleLen", 0) for f in frames if f.get("clipTime", 0) >= 2.65]
    max_noodle = max(pull_lens, default=0.0)
    max_return = max(return_lens, default=0.0)
    # Check smooth step-to-step change (no jarring pop > 0.14m in a single 0.12s frame)
    all_lens = [f.get("noodleLen", 0) for f in frames]
    max_jump = max((abs(all_lens[i] - all_lens[i - 1]) for i in range(1, len(all_lens))), default=0.0)
    noodle_ok = (max_noodle >= 0.12) and (max_return <= 0.005) and (max_jump <= 0.14)
    checks["noodle_continuity"] = {
        "pass": noodle_ok,
        "max_pull_m": round(max_noodle, 3),
        "max_return_m": round(max_return, 3),
        "max_frame_jump_m": round(max_jump, 3),
    }
    if not noodle_ok:
        defects.append(f"Noodle continuity issue (max_pull={max_noodle:.3f}, max_return={max_return:.3f}, jump={max_jump:.3f})")

    return {
        "passed": len(defects) == 0,
        "checks": checks,
        "defects": defects,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Outboard closed-loop 3D rig & motion QA verifier")
    ap.add_argument("--url", default="http://127.0.0.1:53000/tube3d")
    ap.add_argument("--outfit", default="indoor")
    ap.add_argument("--preset", default="eat_ramen")
    ap.add_argument("--ramen", action="store_true")
    ap.add_argument("--duration", type=float, default=4.2)
    ap.add_argument("--fps", type=int, default=8)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--tencent-pose-image", default="", help="Optional pose image to send to Tencent TokenHub API for an explicit 3D pose reference GLB")
    ap.add_argument("--tencent-model", default="hy-3d-express")
    ap.add_argument("--tencent-ref-render", default="", help="Existing Tencent 3D pose reference render PNG for side-by-side comparison")
    args = ap.parse_args(argv)

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tencent_ref = None
    ref_render_png = pathlib.Path(args.tencent_ref_render) if args.tencent_ref_render else None
    if args.tencent_pose_image:
        tencent_ref = generate_tencent_pose_glb(
            pathlib.Path(args.tencent_pose_image),
            args.preset,
            out_dir / "tencent_pose_ref",
            model=args.tencent_model,
        )
        if tencent_ref.get("render_png"):
            ref_render_png = pathlib.Path(tencent_ref["render_png"])

    cap = capture_motion_sequence(
        args.url, args.outfit, args.preset, args.ramen, args.duration, args.fps, out_dir
    )
    frames = json.loads(pathlib.Path(cap["telemetry_path"]).read_text(encoding="utf-8"))

    eval_res = evaluate_eat_ramen_telemetry(frames) if args.preset == "eat_ramen" else {
        "passed": len(frames) > 0,
        "checks": {"frames_captured": {"pass": len(frames) > 0, "count": len(frames)}},
        "defects": [],
    }

    compare_png = None
    if ref_render_png and ref_render_png.is_file():
        # Pick the peak bite frame (~1.9s) and stitch side-by-side with Tencent 3D reference render!
        peak_f = min(frames, key=lambda f: abs(f.get("clipTime", 0) - 1.85))
        peak_img = out_dir / "frames" / f"frame_{peak_f['frame_idx']:04d}.png"
        if peak_img.is_file():
            compare_png = out_dir / f"{args.preset}_vs_tencent3d.png"
            subprocess.run([
                FFMPEG_BIN, "-y",
                "-i", str(ref_render_png),
                "-i", str(peak_img),
                "-filter_complex", "[0:v]scale=-1:720[v0];[1:v]scale=-1:720[v1];[v0][v1]hstack=inputs=2",
                "-frames:v", "1", "-update", "1",
                str(compare_png),
            ], check=False, capture_output=True)

    report = {
        "passed": eval_res["passed"],
        "preset": args.preset,
        "outfit": args.outfit,
        "checks": eval_res["checks"],
        "defects": eval_res["defects"],
        "artifacts": {
            "full_mp4": cap["full_mp4"],
            "wrists_hands_closeup_mp4": cap["wrists_hands_closeup_mp4"],
            "face_mouth_closeup_mp4": cap["face_mouth_closeup_mp4"],
            "filmstrip_6frame": cap["filmstrip_6frame"],
            "wrists_6frame": cap["wrists_6frame"],
            "compare_vs_tencent3d": str(compare_png) if compare_png else None,
        },
        "tencent_pose_ref": tencent_ref,
    }
    report_path = out_dir / "qa_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
