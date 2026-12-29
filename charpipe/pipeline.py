"""Generate → retopo → rig-check → rig → animate with crash-safe persistence.

Paid TokenHub calls happen only when an API key is present and the stage is
not already completed. Submit is never retried. Resume uses the saved task id.
"""

from __future__ import annotations

import json
import os
import time

from .client import TokenHubClient, credits_from_query, extract_result_urls
from .payloads import (
    PIPELINE_STAGES,
    build_generate_payload,
    build_postprocess_payload,
    estimate_credits,
    hosting_requirement,
    model_availability_note,
)


class PipelineError(RuntimeError):
    pass


def _stage_path(project_dir, stage):
    return os.path.join(project_dir, "stages", f"{stage}.json")


def load_stage(project_dir, stage):
    p = _stage_path(project_dir, stage)
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {"stage": stage, "status": "idle"}


def save_stage(project_dir, rec):
    os.makedirs(os.path.join(project_dir, "stages"), exist_ok=True)
    rec["updated_ts"] = time.time()
    dest = _stage_path(project_dir, rec["stage"])
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=2)
    os.replace(tmp, dest)
    return rec


def download_url(url, dest, opener=None):
    import urllib.request
    dest = os.path.abspath(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "charpipe-tokenhub/0.1"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)
    return dest


def previous_result(project_dir, before_stage):
    idx = PIPELINE_STAGES.index(before_stage) if before_stage in PIPELINE_STAGES else -1
    for st in reversed(PIPELINE_STAGES[: max(idx, 0)]):
        rec = load_stage(project_dir, st)
        if rec.get("status") == "completed":
            return rec
    # generate is the first stage
    return load_stage(project_dir, "generate") if before_stage != "generate" else None


def chain_input(stage, prev, *, allow_public_upload=False, local_url=None) -> dict:
    """Decide task-id vs result-url vs (opt-in) re-upload."""
    prev = prev or {}
    task_id = prev.get("task_id") or ""
    urls = [f["url"] for f in (prev.get("files") or []) if f.get("url")]
    result_url = ""
    for u in urls:
        if u.lower().split("?", 1)[0].endswith((".glb", ".gltf", ".fbx")):
            result_url = u
            break
    if not result_url and urls:
        result_url = urls[0]
    host = hosting_requirement(stage, has_task_id=bool(task_id), has_result_url=bool(result_url))
    if stage == "animate":
        if not task_id:
            raise PipelineError(host["reason"])
        return {"input": task_id, "hosting": host}
    if result_url:
        return {"input": result_url, "url": result_url, "hosting": host}
    if local_url:
        return {"input": local_url, "url": local_url, "hosting": host}
    if allow_public_upload:
        raise PipelineError(
            "allow_public_upload is set, but this pipeline does not silently upload models. "
            "Pass a still-valid previous result URL, or host the GLB yourself and pass file_url."
        )
    raise PipelineError(host["reason"])


def estimate_pipeline(plan: list) -> dict:
    """plan: [{stage, model}, ...]."""
    items = []
    total = 0
    for step in plan:
        model = step.get("model") or ""
        est = estimate_credits(model)
        note = model_availability_note(model)
        items.append({"stage": step.get("stage"), "model": model, "estimate": est, "note": note})
        total += est
    return {"items": items, "estimate_total": total, "disclaimer": "Estimates only. Live jobs report credits_consumed."}


def run_stage(
    project_dir,
    stage,
    req,
    client: TokenHubClient,
    *,
    credit_cap=0,
    spent=0,
    poll=True,
    sleep=5,
    timeout=1500,
    downloader=None,
):
    rec = load_stage(project_dir, stage)
    if rec.get("status") == "completed" and rec.get("files"):
        rec["message"] = "Already completed — not submitting again (no extra credits)."
        return rec
    if rec.get("task_id") and rec.get("status") in ("queued", "in_progress", "submitting", "resuming"):
        # Resume poll only.
        return poll_stage(project_dir, stage, client, rec, timeout=timeout, sleep=sleep, downloader=downloader)

    model = (req.get("model") or "").strip()
    est = estimate_credits(model)
    if credit_cap and spent + est > credit_cap:
        raise PipelineError(
            f"Stage {stage} estimate {est} cr would exceed credit_cap {credit_cap} (spent {spent}). "
            "Raise the cap or run stages one at a time."
        )
    note = model_availability_note(model)
    if stage == "generate":
        payload = build_generate_payload(req)
    else:
        payload = build_postprocess_payload(stage, req)

    rec = {
        "stage": stage,
        "status": "submitting",
        "model": payload.get("model"),
        "payload_keys": sorted(payload.keys()),
        "estimate_credits": est,
        "availability_note": note,
        "message": f"Submitting {payload.get('model')} (no automatic retry)…",
    }
    save_stage(project_dir, rec)
    try:
        sub = client.submit(payload)
    except Exception as e:
        rec["status"] = "error"
        rec["message"] = str(e)
        rec["billed_unknown"] = bool(getattr(e, "billed_unknown", False))
        save_stage(project_dir, rec)
        raise
    task_id = sub.get("id")
    if not task_id:
        rec["status"] = "error"
        rec["message"] = f"Submit returned no task id: {sub}"
        save_stage(project_dir, rec)
        raise PipelineError(rec["message"])
    rec.update({
        "task_id": task_id,
        "request_id": sub.get("request_id", ""),
        "status": sub.get("status") or "queued",
        "message": f"Task {task_id} queued. Resume uses this id — will not submit again.",
    })
    save_stage(project_dir, rec)
    if not poll:
        return rec
    return poll_stage(project_dir, stage, client, rec, timeout=timeout, sleep=sleep, downloader=downloader)


def poll_stage(project_dir, stage, client, rec=None, *, timeout=1500, sleep=5, downloader=None):
    rec = rec or load_stage(project_dir, stage)
    task_id = rec.get("task_id")
    model = rec.get("model")
    if not task_id:
        raise PipelineError("No task_id to resume; not submitting a new paid job.")
    rec["status"] = "resuming"
    rec["message"] = f"Polling {task_id}…"
    save_stage(project_dir, rec)
    start = time.time()
    while True:
        q = client.query(model, task_id)
        st = q.get("status") or "unknown"
        rec["status"] = st
        rec["credits"] = credits_from_query(q)
        rec["raw_output_keys"] = sorted(k for k in q.keys() if k != "data")
        rec["message"] = f"{model} {task_id}: {st} ({int(time.time() - start)}s)"
        save_stage(project_dir, rec)
        if st == "completed":
            files = []
            out_dir = os.path.join(project_dir, "outputs", stage)
            os.makedirs(out_dir, exist_ok=True)
            dl = downloader or download_url
            for i, item in enumerate(extract_result_urls(q)):
                if item.get("type") == "rig_check":
                    rec["riggable"] = item.get("riggable")
                    rec["rig_type"] = item.get("rig_type")
                    files.append(item)
                    continue
                if not item.get("url"):
                    files.append(item)
                    continue
                ext = item.get("type") or "bin"
                if ext == "obj":
                    ext = "zip"
                dest = os.path.join(out_dir, f"{stage}-{task_id[-6:]}-{i}.{ext}")
                dl(item["url"], dest)
                files.append({**item, "path": dest})
            rec["files"] = files
            rec["status"] = "completed"
            rec["message"] = f"Completed {stage}; {len(files)} file(s)."
            save_stage(project_dir, rec)
            return rec
        if st == "failed":
            rec["status"] = "failed"
            rec["message"] = json.dumps(q)[:1500]
            save_stage(project_dir, rec)
            raise PipelineError(rec["message"])
        if time.time() - start > timeout:
            rec["status"] = "in_progress"
            rec["message"] = f"Timed out polling {task_id}; click Resume / run the same stage again to continue without a new submit."
            save_stage(project_dir, rec)
            return rec
        time.sleep(sleep)


def default_plan(generate_model="tripo-3d-3.1", retopo="tripo-3d-retopology", rig="tripo-3d-rigging"):
    return [
        {"stage": "generate", "model": generate_model},
        {"stage": "retopo", "model": retopo},
        {"stage": "rig_check", "model": "tripo-3d-rigging-check"},
        {"stage": "rig", "model": rig},
        {"stage": "animate", "model": "tripo-3d-animation"},
    ]
