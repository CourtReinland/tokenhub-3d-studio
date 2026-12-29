"""Editable, persisted, resumable recipe: ordered tools on the workbench.

A recipe is JSON (also accepted as a list of steps). Third-party tools are
called through their public interface; they are never vendored.
"""

from __future__ import annotations

import json
import os
import time
import uuid

from .tools.registry import get_tool

DEFAULT_RECIPE_NAME = "character-v1"

DEFAULT_STEPS = [
    {"id": "generate", "tool": "tokenhub.generate", "enabled": True, "label": "TokenHub generate", "skip_if_unavailable": True},
    {"id": "retopo", "tool": "tokenhub.retopo", "enabled": True, "needs": ["generate"], "skip_if_unavailable": True},
    {
        "id": "angelo_check",
        "tool": "angelo.lite.check",
        "enabled": True,
        "needs": ["retopo", "generate"],
        "skip_if_unavailable": True,
        "opts": {"profile": "unreal"},
    },
    {
        "id": "angelo_fix",
        "tool": "angelo.lite.fix",
        "enabled": True,
        "needs": ["retopo", "generate"],
        "skip_if_unavailable": True,
        "keep_if": "score_improves",
    },
    {
        "id": "selfcheck",
        "tool": "local.selfcheck",
        "enabled": True,
        "needs": ["angelo_fix", "retopo", "generate"],
        "keep_if": "score_improves",
    },
    {"id": "rig_check", "tool": "tokenhub.rig_check", "enabled": True, "needs": ["selfcheck", "retopo"], "skip_if_unavailable": True},
    {"id": "rig", "tool": "tokenhub.rig", "enabled": True, "needs": ["rig_check"], "skip_if_unavailable": True},
    {"id": "animate", "tool": "tokenhub.animate", "enabled": True, "needs": ["rig"], "skip_if_unavailable": True},
]


def default_recipe() -> dict:
    return {
        "version": 1,
        "name": DEFAULT_RECIPE_NAME,
        "notes": (
            "Harness: each step is a tool from a different maker. "
            "Remote/paid steps need opt-in. Angelo Lite is local and free. "
            "Reference models never leave this machine."
        ),
        "steps": [dict(s) for s in DEFAULT_STEPS],
    }


def recipe_path(project_dir) -> str:
    return os.path.join(project_dir, "recipe.json")


def run_path(project_dir) -> str:
    return os.path.join(project_dir, "recipe_runs", "latest.json")


def load_recipe(project_dir=None, path=None) -> dict:
    if path:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    if project_dir:
        p = recipe_path(project_dir)
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    return default_recipe()


def save_recipe(project_dir, recipe) -> str:
    os.makedirs(project_dir, exist_ok=True)
    dest = recipe_path(project_dir)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(recipe, f, indent=2)
    os.replace(tmp, dest)
    return dest


def load_run(project_dir) -> dict:
    p = run_path(project_dir)
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_run(project_dir, rec) -> str:
    dest = run_path(project_dir)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".tmp"
    rec["updated_ts"] = time.time()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2, default=str)
    os.replace(tmp, dest)
    return dest


def _pick_glb(step_results, needs) -> str:
    for sid in needs or []:
        rec = (step_results.get(sid) or {})
        glb = rec.get("glb") or (rec.get("outputs") or {}).get("glb")
        if glb and os.path.isfile(glb):
            return glb
    for rec in reversed(list(step_results.values())):
        glb = rec.get("glb")
        if glb and os.path.isfile(glb):
            return glb
    return ""


def run_recipe(project_dir, recipe=None, *, ctx=None, resume=True, only=None) -> dict:
    """Run enabled steps in order. Completed steps are skipped when resume=True.

    Angelo / local repairs are scored; `keep_if: score_improves` keeps the new
    GLB only when local.selfcheck score rises.
    """
    recipe = recipe or load_recipe(project_dir)
    ctx = dict(ctx or {})
    ctx.setdefault("project_dir", project_dir)
    ctx.setdefault("out_dir", os.path.join(project_dir, "qa"))
    os.makedirs(ctx["out_dir"], exist_ok=True)
    state = load_run(project_dir) if resume else {}
    if not state or not resume:
        state = {
            "id": uuid.uuid4().hex[:10],
            "recipe": recipe.get("name"),
            "status": "running",
            "steps": {},
            "started_ts": time.time(),
        }
    save_recipe(project_dir, recipe)
    results = state.setdefault("steps", {})
    only_set = set(only) if only else None

    for step in recipe.get("steps") or []:
        sid = step.get("id") or step.get("tool")
        if only_set and sid not in only_set:
            continue
        if not step.get("enabled", True):
            results[sid] = {"status": "skipped", "reason": "disabled"}
            save_run(project_dir, state)
            continue
        prev = results.get(sid) or {}
        if resume and prev.get("status") in ("PASS", "completed", "skipped"):
            continue
        tool = get_tool(step.get("tool") or "")
        if not tool:
            results[sid] = {"status": "not_run", "reason": f"unknown tool {step.get('tool')}"}
            save_run(project_dir, state)
            continue
        avail = tool.available()
        if not avail.get("available"):
            if step.get("skip_if_unavailable"):
                results[sid] = {"status": "not_run", "reason": avail.get("reason") or "unavailable"}
                save_run(project_dir, state)
                continue
            results[sid] = {"status": "not_run", "reason": avail.get("reason") or "unavailable"}
            state["status"] = "blocked"
            save_run(project_dir, state)
            return state
        glb = _pick_glb(results, step.get("needs")) or ctx.get("glb") or ""
        inputs = dict(step.get("opts") or {})
        if glb:
            inputs.setdefault("glb", glb)
        inputs.setdefault("out_dir", ctx["out_dir"])
        try:
            rec = tool.run(inputs, ctx)
        except Exception as e:
            rec = {"ok": False, "status": "not_run", "reason": str(e)}
        rec = dict(rec)
        rec["tool"] = tool.spec.id
        rec["step"] = sid
        if step.get("keep_if") == "score_improves" and rec.get("glb") and rec.get("glb") != glb:
            rec = _keep_if_improves(rec, glb, ctx)
        results[sid] = rec
        save_run(project_dir, state)

    state["status"] = "completed"
    save_run(project_dir, state)
    return state


def _keep_if_improves(rec, previous_glb, ctx) -> dict:
    """Score Angelo (or other) output with the local checker; revert if worse."""
    new_glb = rec.get("glb")
    if not new_glb or not previous_glb or not os.path.isfile(new_glb):
        return rec
    from .selfcheck import evaluate
    from .glb import read_glb
    try:
        before = evaluate(read_glb(previous_glb), ref_images=ctx.get("ref_images"),
                          reference_mesh=None, bone_map=ctx.get("bone_map"))
        after = evaluate(read_glb(new_glb), ref_images=ctx.get("ref_images"),
                         reference_mesh=None, bone_map=ctx.get("bone_map"))
    except Exception as e:
        rec["keep"] = False
        rec["keep_reason"] = f"could not score: {e}"
        rec["glb"] = previous_glb
        return rec
    b = (before.get("score") or {}).get("score")
    a = (after.get("score") or {}).get("score")
    if a is not None and b is not None and a > b + 1e-4:
        rec["keep"] = True
        rec["score_before"] = before["score"]
        rec["score_after"] = after["score"]
        return rec
    rec["keep"] = False
    rec["keep_reason"] = "score did not improve"
    rec["score_before"] = before.get("score")
    rec["score_after"] = after.get("score")
    rec["glb"] = previous_glb
    rec["discarded_glb"] = new_glb
    return rec
