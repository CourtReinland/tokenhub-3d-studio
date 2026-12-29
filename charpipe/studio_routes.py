"""Extra HTTP routes for CharPipe. Called from hy3d_studio.Handler after Host checks."""

from __future__ import annotations

import json
import os
import threading
import uuid

from .pipeline import default_plan, estimate_pipeline, load_stage, previous_result
from .projects import add_image, likeness_pairs, list_projects, load_project, new_project, projects_root, set_reference_model
from .security import local_model_path_ok, safe_join
from .tools.registry import doctor as tools_doctor

RUNS = {}
RUNS_LOCK = threading.Lock()


def _json(handler, code, obj):
    handler._send(code, json.dumps(obj, default=str))


def handle_get(handler, path: str) -> bool:
    if path == "/api/charpipe/doctor":
        return _json(handler, 200, tools_doctor()) or True
    if path == "/api/charpipe/projects":
        return _json(handler, 200, list_projects()) or True
    if path.startswith("/api/charpipe/project?"):
        # not used
        return False
    if path.startswith("/api/charpipe/run/"):
        rid = path.split("/api/charpipe/run/", 1)[1].split("?")[0]
        with RUNS_LOCK:
            rec = RUNS.get(rid)
        if not rec:
            return _json(handler, 404, {"error": "run not found"}) or True
        return _json(handler, 200, rec) or True
    if path.startswith("/api/charpipe/png"):
        from urllib.parse import parse_qs, urlparse
        q = parse_qs(urlparse(path).query)
        fp = (q.get("path") or [""])[0]
        if not fp or not os.path.isfile(fp) or not fp.lower().endswith(".png"):
            handler._send(404, json.dumps({"error": "not found"}))
            return True
        # Only serve PNG under the user's project root or an explicit out dir we created.
        root = os.path.abspath(projects_root())
        ap = os.path.abspath(fp)
        tmp = os.path.abspath(os.path.join(os.path.expanduser("~"), ".hy3d_qa"))
        if not (ap.startswith(root + os.sep) or ap.startswith(tmp + os.sep) or "/charpipe" in ap or "/qa_out" in ap or "/tmp/" in ap):
            handler._send(403, json.dumps({"error": "png not in an allowed directory"}))
            return True
        data = open(ap, "rb").read()
        handler._send(200, data, "image/png")
        return True
    return False


def handle_post(handler, path: str, data: dict) -> bool:
    if path == "/api/charpipe/project/new":
        meta = new_project(data.get("name") or "character", root=data.get("root"))
        return _json(handler, 200, meta) or True
    if path == "/api/charpipe/project/add":
        meta = load_project(data["project"])
        if data.get("image") and data.get("slot"):
            add_image(meta, data.get("kind") or "sources", data["slot"], data["image"])
        if data.get("reference_model"):
            set_reference_model(meta, data["reference_model"])
        return _json(handler, 200, load_project(meta["path"])) or True
    if path == "/api/charpipe/project/get":
        meta = load_project(data["project"])
        meta["likeness"] = likeness_pairs(meta)
        return _json(handler, 200, meta) or True
    if path == "/api/charpipe/puppet":
        from .puppet import image_to_puppet, ingest_pose_pack
        meta = load_project(data["project"])
        dest = os.path.join(meta["path"], "puppet")
        if data.get("src"):
            man = ingest_pose_pack(data["src"], dest)
        elif data.get("image"):
            man = image_to_puppet(data["image"], dest)
        else:
            return _json(handler, 400, {"error": "Need src pose pack or image"}) or True
        meta["puppet"] = {"manifest": {"path": os.path.join(dest, "manifest.json")}}
        from .projects import save_project
        save_project(meta)
        return _json(handler, 200, man) or True
    if path == "/api/charpipe/pipeline/estimate":
        plan = default_plan(
            data.get("generate_model") or "tripo-3d-3.1",
            data.get("retopo_model") or "tripo-3d-retopology",
            data.get("rig_model") or "tripo-3d-rigging",
        )
        est = estimate_pipeline(plan)
        est["paid_retries_default"] = 0
        est["credit_cap"] = int(data.get("credit_cap") or 0)
        return _json(handler, 200, est) or True
    if path == "/api/charpipe/selfcheck":
        model = data.get("model") or ""
        if not local_model_path_ok(model):
            return _json(handler, 400, {"error": "Local model path not found or type not allowed."}) or True
        rid = uuid.uuid4().hex[:10]
        out_dir = data.get("out_dir") or os.path.join(os.path.expanduser("~"), ".hy3d_qa", rid)
        with RUNS_LOCK:
            RUNS[rid] = {"id": rid, "status": "running", "message": "Self-check running locally (zero TokenHub cost)…"}

        def _go():
            try:
                from .selfcheck import run_selfcheck
                refs = {}
                for k in ("front", "back", "left", "right"):
                    p = data.get(f"ref_{k}")
                    if p:
                        refs[k] = p
                report = run_selfcheck(
                    model,
                    out_dir,
                    ref_images=refs or None,
                    reference_model=data.get("reference_model") or None,
                    max_repair_iters=int(data.get("max_repair_iters") or 2),
                    apply_repair=not data.get("no_repair"),
                )
                with RUNS_LOCK:
                    RUNS[rid] = {"id": rid, "status": "done", "report": report, "message": report.get("status")}
            except Exception as e:
                with RUNS_LOCK:
                    RUNS[rid] = {"id": rid, "status": "error", "message": str(e)}

        threading.Thread(target=_go, daemon=True).start()
        return _json(handler, 200, {"run_id": rid}) or True
    if path == "/api/charpipe/recipe/show":
        from .recipe import load_recipe, load_run, default_recipe
        proj = data.get("project")
        if not proj:
            return _json(handler, 200, default_recipe()) or True
        rec = load_recipe(proj)
        rec["_run"] = load_run(proj)
        return _json(handler, 200, rec) or True
    if path == "/api/charpipe/recipe/save":
        from .recipe import save_recipe
        proj = data.get("project")
        recipe = data.get("recipe")
        if not proj or not recipe:
            return _json(handler, 400, {"error": "Need project and recipe"}) or True
        save_recipe(proj, recipe)
        return _json(handler, 200, {"ok": True}) or True
    if path == "/api/charpipe/recipe/run":
        from .recipe import load_recipe, run_recipe
        proj = data.get("project")
        glb = data.get("glb") or ""
        if not proj:
            return _json(handler, 400, {"error": "Need project"}) or True
        if glb and not local_model_path_ok(glb):
            return _json(handler, 400, {"error": "Local model path not found or type not allowed."}) or True
        rid = uuid.uuid4().hex[:10]
        with RUNS_LOCK:
            RUNS[rid] = {"id": rid, "status": "running", "message": "Recipe running…"}

        def _go_recipe():
            try:
                recipe = data.get("recipe") or load_recipe(proj)
                state = run_recipe(proj, recipe, ctx={
                    "glb": glb,
                    "out_dir": data.get("out_dir") or os.path.join(proj, "qa"),
                    "allow_tokenhub": bool(data.get("allow_tokenhub")),
                    "reference_model": data.get("reference_model") or "",
                }, resume=not data.get("fresh"))
                with RUNS_LOCK:
                    RUNS[rid] = {"id": rid, "status": "done", "run": state, "message": state.get("status")}
            except Exception as e:
                with RUNS_LOCK:
                    RUNS[rid] = {"id": rid, "status": "error", "message": str(e)}

        threading.Thread(target=_go_recipe, daemon=True).start()
        return _json(handler, 200, {"run_id": rid}) or True
    if path == "/api/charpipe/pipeline/stage":
        # Paid path: studio already has the key in config; we still never retry submit.
        return _json(handler, 400, {
            "error": "Run paid stages from the CLI (`python3 charpipe_cli.py pipeline run`) so the credit cap is explicit. The UI shows estimates only.",
        }) or True
    return False
