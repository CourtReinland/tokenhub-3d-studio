#!/usr/bin/env python3
"""CharPipe CLI — agent-driven local character pipeline.

Examples:
  python3 charpipe_cli.py selfcheck --model ./hero.glb --out-dir ./qa_out
  python3 charpipe_cli.py tools doctor
  python3 charpipe_cli.py tools install-angelo
  python3 charpipe_cli.py recipe run --project ./proj --glb ./hero.glb
  python3 charpipe_cli.py project new --name hero
  python3 charpipe_cli.py puppet ingest --src ./poses --project ./proj
  python3 charpipe_cli.py pipeline estimate --generate-model tripo-3d-3.1
  python3 charpipe_cli.py pipeline run --project ./proj --stage generate
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _print(obj):
    print(json.dumps(obj, indent=2, default=str))


def cmd_selfcheck(args):
    from charpipe.selfcheck import run_selfcheck
    refs = {}
    if args.ref_front:
        refs["front"] = args.ref_front
    if args.ref_back:
        refs["back"] = args.ref_back
    if args.ref_left:
        refs["left"] = args.ref_left
    if args.ref_right:
        refs["right"] = args.ref_right
    bone_map = None
    bone_map_file = None
    if args.bone_map:
        raw = json.loads(open(args.bone_map, encoding="utf-8").read())
        if isinstance(raw, dict) and "roles" in raw:
            bone_map_file = args.bone_map
        else:
            bone_map = raw
            bone_map_file = args.bone_map
    report = run_selfcheck(
        args.model,
        args.out_dir,
        ref_images=refs or None,
        reference_model=args.reference_model or None,
        bone_map=bone_map,
        bone_map_file=bone_map_file,
        max_repair_iters=args.max_repair_iters,
        apply_repair=not args.no_repair,
        reviewer_cmd=args.reviewer or None,
    )
    _print({k: report[k] for k in report if k != "iterations"} | {"iterations": [
        {"iteration": h["iteration"], "score": h["score"], "repair_kept": h.get("repair_kept")}
        for h in report.get("iterations") or []
    ]})
    return 0 if report.get("status") == "PASS" else 1


def cmd_project_new(args):
    from charpipe.projects import new_project
    meta = new_project(args.name, root=args.root)
    _print(meta)
    return 0


def cmd_project_show(args):
    from charpipe.projects import likeness_pairs, load_project
    meta = load_project(args.project)
    meta["likeness"] = likeness_pairs(meta)
    _print(meta)
    return 0


def cmd_project_add(args):
    from charpipe.projects import add_image, load_project, save_project, set_reference_model
    meta = load_project(args.project)
    if args.reference_model:
        set_reference_model(meta, args.reference_model)
    if args.image and args.slot:
        add_image(meta, args.kind, args.slot, args.image)
    _print(load_project(args.project))
    return 0


def cmd_puppet(args):
    from charpipe.projects import load_project, save_project
    from charpipe.puppet import image_to_puppet, ingest_pose_pack
    dest = args.dest
    if args.project:
        meta = load_project(args.project)
        dest = dest or os.path.join(meta["path"], "puppet")
        if args.src:
            man = ingest_pose_pack(args.src, dest)
        elif args.image:
            man = image_to_puppet(args.image, dest)
        else:
            raise SystemExit("Need --src pose pack or --image for built-in 2.5D")
        meta["puppet"] = {
            "manifest": {"path": os.path.join(dest, "manifest.json")},
            "front": {"path": os.path.join(dest, (man.get("poses") or {}).get("front", {}).get("closed") or "")},
        }
        save_project(meta)
        _print(man)
        return 0
    dest = dest or os.path.abspath("./puppet_out")
    if args.src:
        _print(ingest_pose_pack(args.src, dest))
    else:
        _print(image_to_puppet(args.image, dest))
    return 0


def cmd_pipeline_estimate(args):
    from charpipe.pipeline import default_plan, estimate_pipeline
    plan = default_plan(args.generate_model, args.retopo_model, args.rig_model)
    _print(estimate_pipeline(plan))
    return 0


def cmd_pipeline_run(args):
    from charpipe.client import TokenHubClient
    from charpipe.pipeline import chain_input, load_stage, previous_result, run_stage
    from charpipe.projects import load_project

    if not args.project:
        raise SystemExit("--project is required")
    meta = load_project(args.project)
    project_dir = meta["path"]
    cfg_key = os.environ.get("TOKENHUB_API_KEY") or ""
    if not cfg_key:
        try:
            import hy3d_studio as studio
            cfg_key = (studio.load_config().get("api_key") or "")
        except Exception:
            cfg_key = ""
    if not cfg_key:
        raise SystemExit("No API key. Set TOKENHUB_API_KEY or save it in the studio UI.")
    host = args.host or os.environ.get("TOKENHUB_HOST") or "https://tokenhub-intl.tencentcloudmaas.com"
    client = TokenHubClient(host, cfg_key)
    req = json.loads(args.req_json) if args.req_json else {}
    if args.req_file:
        req.update(json.loads(open(args.req_file, encoding="utf-8").read()))
    req.setdefault("model", args.model)
    if args.stage != "generate":
        prev = previous_result(project_dir, args.stage)
        chained = chain_input(
            args.stage, prev,
            allow_public_upload=args.allow_public_upload,
            local_url=args.file_url,
        )
        req.setdefault("input", chained["input"])
        req.setdefault("url", chained.get("url") or chained["input"])
        req["hosting"] = chained["hosting"]
        if args.stage == "animate":
            req["rig_task_id"] = chained["input"]
            req["input"] = chained["input"]
        print(json.dumps({"hosting": chained["hosting"]}, indent=2), file=sys.stderr)
    rec = run_stage(
        project_dir, args.stage, req, client,
        credit_cap=args.credit_cap,
        spent=int((meta.get("pipeline") or {}).get("spent_credits") or 0),
        poll=not args.no_poll,
    )
    cr = rec.get("credits")
    if cr:
        meta.setdefault("pipeline", {})
        meta["pipeline"]["spent_credits"] = int(meta["pipeline"].get("spent_credits") or 0) + int(cr)
        from charpipe.projects import save_project
        save_project(meta)
    _print(rec)
    return 0 if rec.get("status") in ("completed", "queued", "in_progress", "resuming") else 1


def cmd_make_humanoid(args):
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    if args.namespaced:
        from charpipe.ref_fixture import write_namespaced_rig
        write_namespaced_rig(args.out, scale_cm=not args.meters)
        _print({"ok": True, "path": args.out, "fixture": "namespaced_multimesh", "cm": not args.meters})
        return 0
    from charpipe.humanoid import write_humanoid
    write_humanoid(args.out, broken=args.broken)
    _print({"ok": True, "path": args.out, "broken": args.broken})
    return 0


def cmd_tools_doctor(args):
    from charpipe.tools import doctor
    _print(doctor())
    return 0


def cmd_tools_install_angelo(args):
    from charpipe.tools.angelo import install_lite
    rec = install_lite(dest=args.dest or None)
    _print(rec)
    return 0 if rec.get("ok") else 1


def cmd_recipe_show(args):
    from charpipe.recipe import load_recipe, load_run
    rec = load_recipe(args.project or None, path=args.file)
    out = {"recipe": rec}
    if args.project:
        out["run"] = load_run(args.project)
    _print(out)
    return 0


def cmd_recipe_run(args):
    from charpipe.recipe import load_recipe, run_recipe, save_recipe
    project = args.project
    if not project:
        raise SystemExit("--project is required")
    recipe = load_recipe(project, path=args.file)
    if args.save_default:
        save_recipe(project, recipe)
    ctx = {
        "glb": args.glb or "",
        "out_dir": args.out_dir or os.path.join(project, "qa"),
        "allow_tokenhub": bool(args.allow_tokenhub),
        "allow_remote": bool(args.allow_remote),
        "reference_model": args.reference_model or "",
        "bone_map_file": args.bone_map or "",
    }
    if args.allow_remote:
        os.environ.setdefault("CHARPIPE_ALLOW_REMOTE", "1")
    only = [x.strip() for x in (args.only or "").split(",") if x.strip()] or None
    state = run_recipe(project, recipe, ctx=ctx, resume=not args.fresh, only=only)
    _print({
        "status": state.get("status"),
        "steps": {k: {kk: vv for kk, vv in v.items() if kk not in ("report", "json", "stdout")}
                  for k, v in (state.get("steps") or {}).items()},
    })
    return 0 if state.get("status") in ("completed", "running") else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="CharPipe — local TokenHub character pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sc = sub.add_parser("selfcheck", help="Zero-cost local check + bounded repair")
    sc.add_argument("--model", required=True, help="Local GLB/FBX path (never uploaded)")
    sc.add_argument("--out-dir", required=True)
    sc.add_argument("--ref-front")
    sc.add_argument("--ref-back")
    sc.add_argument("--ref-left")
    sc.add_argument("--ref-right")
    sc.add_argument("--reference-model", help="Local known-good GLB/FBX (never uploaded)")
    sc.add_argument("--bone-map", help="JSON map of role → bone name")
    sc.add_argument("--max-repair-iters", type=int, default=2)
    sc.add_argument("--no-repair", action="store_true")
    sc.add_argument("--reviewer", help="Optional external command: reviewer SHEET OUT_DIR")
    sc.set_defaults(func=cmd_selfcheck)

    pn = sub.add_parser("project", help="Character project")
    psub = pn.add_subparsers(dest="pcmd", required=True)
    n = psub.add_parser("new")
    n.add_argument("--name", required=True)
    n.add_argument("--root")
    n.set_defaults(func=cmd_project_new)
    s = psub.add_parser("show")
    s.add_argument("--project", required=True)
    s.set_defaults(func=cmd_project_show)
    a = psub.add_parser("add")
    a.add_argument("--project", required=True)
    a.add_argument("--kind", default="sources", choices=("sources", "turnaround"))
    a.add_argument("--slot", default="front")
    a.add_argument("--image")
    a.add_argument("--reference-model")
    a.set_defaults(func=cmd_project_add)

    pu = sub.add_parser("puppet", help="Ingest pose pack or build modest 2.5D layers")
    pu.add_argument("--src", help="Existing pose-pack folder (manifest.json)")
    pu.add_argument("--image", help="Single image for built-in 2.5D (not Live2D)")
    pu.add_argument("--dest")
    pu.add_argument("--project")
    pu.set_defaults(func=cmd_puppet)

    pe = sub.add_parser("pipeline")
    p2 = pe.add_subparsers(dest="pcmd", required=True)
    e = p2.add_parser("estimate")
    e.add_argument("--generate-model", default="tripo-3d-3.1")
    e.add_argument("--retopo-model", default="tripo-3d-retopology")
    e.add_argument("--rig-model", default="tripo-3d-rigging")
    e.set_defaults(func=cmd_pipeline_estimate)
    r = p2.add_parser("run")
    r.add_argument("--project", required=True)
    r.add_argument("--stage", required=True, choices=("generate", "retopo", "rig_check", "rig", "animate"))
    r.add_argument("--model", default="")
    r.add_argument("--host")
    r.add_argument("--req-json", default="")
    r.add_argument("--req-file")
    r.add_argument("--file-url", help="Public URL for post-process input if no prior result URL")
    r.add_argument("--allow-public-upload", action="store_true", help="Opt-in flag; still requires a URL you host")
    r.add_argument("--credit-cap", type=int, default=0)
    r.add_argument("--no-poll", action="store_true")
    r.set_defaults(func=cmd_pipeline_run)

    h = sub.add_parser("make-humanoid", help="Write a license-clean procedural GLB")
    h.add_argument("--out", required=True)
    h.add_argument("--broken", action="store_true")
    h.add_argument("--namespaced", action="store_true", help="Multi-mesh cm-scale namespaced fixture (not a real reference rig)")
    h.add_argument("--meters", action="store_true", help="With --namespaced, keep meter scale")
    h.set_defaults(func=cmd_make_humanoid)

    tl = sub.add_parser("tools", help="Workbench: doctor, install Angelo Lite")
    tsub = tl.add_subparsers(dest="tcmd", required=True)
    d = tsub.add_parser("doctor", help="List every tool and whether it is installed")
    d.set_defaults(func=cmd_tools_doctor)
    inst = tsub.add_parser("install-angelo", help="Download official Angelo Lite outside this repo (opt-in)")
    inst.add_argument("--dest", help="Install dir (default ~/.local/opt/angelo-lite)")
    inst.set_defaults(func=cmd_tools_install_angelo)

    rp = sub.add_parser("recipe", help="Editable persisted recipe (tool order)")
    rsub = rp.add_subparsers(dest="rcmd", required=True)
    rs = rsub.add_parser("show")
    rs.add_argument("--project")
    rs.add_argument("--file")
    rs.set_defaults(func=cmd_recipe_show)
    rr = rsub.add_parser("run")
    rr.add_argument("--project", required=True)
    rr.add_argument("--file", help="Recipe JSON/YAML-as-JSON path")
    rr.add_argument("--glb", help="Starting local GLB (skips generate if TokenHub is unavailable)")
    rr.add_argument("--out-dir")
    rr.add_argument("--bone-map")
    rr.add_argument("--reference-model", help="Local yardstick; never uploaded")
    rr.add_argument("--only", help="Comma-separated step ids")
    rr.add_argument("--fresh", action="store_true")
    rr.add_argument("--save-default", action="store_true")
    rr.add_argument("--allow-tokenhub", action="store_true")
    rr.add_argument("--allow-remote", action="store_true", help="Also set CHARPIPE_ALLOW_REMOTE=1; still never sends the reference rig")
    rr.set_defaults(func=cmd_recipe_run)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
