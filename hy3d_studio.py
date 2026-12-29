#!/usr/bin/env python3
"""
Hunyuan 3D 3.6 Local Studio (Hardened) — Zero-dependency local web UI for Tencent Cloud TokenHub.
Features:
- Drop 1-4 views (Front, Back, Left, Right); auto-converts WebP to PNG in-browser.
- Persistent job history (~/.hy3d_jobs.json) so restarts never lose a task ID.
- One-click Resume / Re-download for any job (or paste any TokenHub Task ID).
- Automatic retry on transient network errors during polling and downloading.
- In-app Restart Server button (re-execs cleanly with SO_REUSEADDR).

Run:
    python3 ~/hy3d_studio.py
"""

import base64
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from charpipe.client import TokenHubClient
from charpipe.payloads import FACE_COUNT_RANGE, build_generate_payload, model_availability_note
from charpipe.security import host_allowed, origin_allowed

PORT = int(os.environ.get("HY3D_PORT", "8765"))
CONFIG_PATH = pathlib.Path.home() / ".hy3d_studio.json"
JOBS_PATH = pathlib.Path.home() / ".hy3d_jobs.json"
DRAFT_DIR = pathlib.Path.home() / ".hy3d_draft"
DRAFT_META = DRAFT_DIR / "manifest.json"
DRAFT_LOCK = threading.Lock()
DEFAULT_OUT_DIR = str(pathlib.Path.home() / "Downloads" / "hy3d-models")

JOBS = {}
JOBS_LOCK = threading.Lock()
SERVER_REF = None


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


DEFAULT_SETTINGS = {
    "model": "hy-3d-3.6",
    "job_name": "character",
    "generate_type": "Normal",
    "face_count": 500000,
    "tex_res": "4k",
    "tex_fmt": "jpeg",
    "result_format": "DEFAULT",
    "ao_strength": 0.0,
    "enable_pbr": True,
    "seam_less": False,
    "bake_lighting": False,
    "tripo_face_limit": 100000,
    "tripo_tex_quality": "standard",
    "tripo_geo_quality": "standard",
    "tripo_tex_align": "original_image",
    "tripo_texture": True,
    "tripo_pbr": True,
    "tripo_quad": False,
    "tripo_smart_low_poly": False,
    "tripo_delight": True,
}

BUILTIN_3D_MODELS = [
    {"id": "hy-3d-3.6", "label": "Hunyuan 3D 3.6 (hy-3d-3.6)", "family": "hy3d"},
    {"id": "hy-3d-3.1", "label": "Hunyuan 3D 3.1 (hy-3d-3.1)", "family": "hy3d"},
    {"id": "hy-3d-3.0", "label": "Hunyuan 3D 3.0 (China-mainland docs only)", "family": "hy3d", "warning": "china_only"},
    {"id": "hy-3d-express", "label": "Hunyuan 3D Express (hy-3d-express)", "family": "hy3d"},
    {"id": "tripo-3d-3.1", "label": "Tripo 3D 3.1 (tripo-3d-3.1)", "family": "tripo"},
    {"id": "tripo-3d-p2", "label": "Tripo 3D P2 (confirm via GET /v1/models)", "family": "tripo", "warning": "not_on_intl_list"},
    {"id": "tripo-3d-p1", "label": "Tripo 3D P1 (tripo-3d-p1)", "family": "tripo"},
]

POST_PROC_KEYWORDS = ("rigging", "animation", "format", "component", "retopolog", "polygen", "smartsegment", "texture", "uv")


def load_config():
    cfg = {
        "api_key": os.environ.get("TOKENHUB_API_KEY", ""),
        "host": "https://tokenhub-intl.tencentcloudmaas.com",
        "out_dir": DEFAULT_OUT_DIR,
        "settings": dict(DEFAULT_SETTINGS),
    }
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            for k in ("api_key", "host", "out_dir"):
                if saved.get(k) is not None:
                    cfg[k] = saved[k]
            if isinstance(saved.get("settings"), dict):
                merged = dict(DEFAULT_SETTINGS)
                merged.update({k: v for k, v in saved["settings"].items() if v is not None})
                cfg["settings"] = merged
        except Exception:
            pass
    return cfg


def save_config(updates):
    cfg = load_config()
    for k in ("api_key", "host", "out_dir"):
        if k in updates and updates[k] is not None:
            cfg[k] = updates[k]
    if isinstance(updates.get("settings"), dict):
        merged = dict(cfg.get("settings") or DEFAULT_SETTINGS)
        merged.update({k: v for k, v in updates["settings"].items() if v is not None})
        cfg["settings"] = merged
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass
    return cfg


def reset_saved_settings():
    cfg = load_config()
    cfg["settings"] = dict(DEFAULT_SETTINGS)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass
    return cfg


def fetch_tokenhub_3d_models(host, api_key):
    models = [dict(m, active=None) for m in BUILTIN_3D_MODELS]
    by_id = {m["id"]: m for m in models}
    if not api_key:
        return {"models": models, "live": False, "note": "Add API key to check live activated models."}
    try:
        req = urllib.request.Request(
            f"{host.rstrip('/')}/v1/models",
            method="GET",
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "hy3d-local-studio/3.0",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        live_items = data.get("data") if isinstance(data, dict) else []
        live_3d_ids = set()
        for item in live_items or []:
            mid = (item.get("id") or "").strip()
            low = mid.lower()
            if not mid or "3d" not in low:
                continue
            if any(kw in low for kw in POST_PROC_KEYWORDS):
                continue
            st = (item.get("status") or "online").lower()
            if st not in ("online", "active", ""):
                continue
            live_3d_ids.add(mid)
            if mid in by_id:
                by_id[mid]["active"] = True
            else:
                fam = "tripo" if low.startswith("tripo") else "hy3d"
                entry = {"id": mid, "label": f"{mid} (activated)", "family": fam, "active": True}
                models.append(entry)
                by_id[mid] = entry
        for m in models:
            if m["active"] is None:
                m["active"] = m["id"] in live_3d_ids if live_3d_ids else None
        note = f"Synced {len(live_3d_ids)} live 3D model(s) from TokenHub." if live_3d_ids else "Loaded built-in 3D models (endpoint returned no 3D filter matches)."
        return {"models": models, "live": bool(live_3d_ids), "note": note}
    except Exception as e:
        return {"models": models, "live": False, "note": f"Using built-in model list ({e})"}


def load_jobs():
    global JOBS
    if JOBS_PATH.exists():
        try:
            data = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                JOBS = data
        except Exception:
            pass


def persist_jobs():
    try:
        # Keep the 40 most recent jobs
        items = sorted(JOBS.items(), key=lambda kv: kv[1].get("created_ts", 0), reverse=True)[:40]
        JOBS_PATH.write_text(json.dumps(dict(items), indent=2), encoding="utf-8")
    except Exception:
        pass


def update_job(local_id, **kw):
    with JOBS_LOCK:
        if local_id not in JOBS:
            JOBS[local_id] = {"local_id": local_id, "created_ts": time.time()}
        JOBS[local_id].update(kw)
        JOBS[local_id]["updated_ts"] = time.time()
        persist_jobs()


def _read_draft_manifest():
    if DRAFT_META.exists():
        try:
            data = json.loads(DRAFT_META.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _write_draft_manifest(meta):
    DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    DRAFT_META.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def save_draft_slot(slot_key, name, data_b64, url=""):
    if not slot_key or not data_b64:
        return
    with DRAFT_LOCK:
        DRAFT_DIR.mkdir(parents=True, exist_ok=True)
        mime = "image/png"
        b64_part = data_b64
        if "," in data_b64:
            header, b64_part = data_b64.split(",", 1)
            if "image/jpeg" in header or "image/jpg" in header:
                mime = "image/jpeg"
        ext = ".jpg" if mime == "image/jpeg" else ".png"
        fname = f"{slot_key}{ext}"
        fpath = DRAFT_DIR / fname
        # Remove any stale file for this slot with a different extension
        for old in DRAFT_DIR.glob(f"{slot_key}.*"):
            if old.name != fname:
                try:
                    old.unlink()
                except Exception:
                    pass
        fpath.write_bytes(base64.b64decode(b64_part))
        meta = _read_draft_manifest()
        meta[slot_key] = {
            "name": name or f"{slot_key}{ext}",
            "file": fname,
            "mime": mime,
            "url": url or "",
        }
        _write_draft_manifest(meta)


def save_draft_urls(uploaded_urls):
    if not uploaded_urls:
        return
    with DRAFT_LOCK:
        meta = _read_draft_manifest()
        changed = False
        for k, u in uploaded_urls.items():
            if k in meta and u:
                meta[k]["url"] = u
                changed = True
        if changed:
            _write_draft_manifest(meta)


def delete_draft_slot(slot_key):
    with DRAFT_LOCK:
        meta = _read_draft_manifest()
        entry = meta.pop(slot_key, None)
        if entry and entry.get("file"):
            try:
                (DRAFT_DIR / entry["file"]).unlink()
            except Exception:
                pass
        _write_draft_manifest(meta)


def load_draft():
    out = {}
    with DRAFT_LOCK:
        meta = _read_draft_manifest()
        for k, entry in meta.items():
            fpath = DRAFT_DIR / (entry.get("file") or "")
            if not fpath.is_file():
                continue
            try:
                b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
                mime = entry.get("mime") or "image/png"
                item = {
                    "name": entry.get("name") or fpath.name,
                    "data_b64": f"data:{mime};base64,{b64}",
                }
                if entry.get("url"):
                    item["url"] = entry["url"]
                out[k] = item
            except Exception:
                pass
    return out


def clear_draft():
    with DRAFT_LOCK:
        if DRAFT_DIR.exists():
            for child in DRAFT_DIR.iterdir():
                try:
                    child.unlink()
                except Exception:
                    pass


def http_json(url, payload, api_key, timeout=60, retries=3, idempotent=None):
    """POST JSON. Query/download may retry; submit must not (a 5xx may already have billed).

    idempotent defaults to True when retries>0 was the historical query path. Callers
    that submit paid jobs must pass retries=0.
    """
    if retries and retries > 0 and "/submit" in (url or ""):
        retries = 0
    data = json.dumps(payload).encode("utf-8")
    last_err = None
    attempts = max(1, retries if retries > 0 else 1)
    # retries=0 means a single attempt
    if retries == 0:
        attempts = 1
    for attempt in range(attempts):
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "hy3d-local-studio/3.1",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            last_err = RuntimeError(f"HTTP {e.code}: {body}")
            if e.code >= 500 and attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise last_err from e
        except Exception as e:
            last_err = e
            if attempt < attempts - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise last_err from e


def _build_multipart(fields, file_field, safe_name, raw_bytes, ctype):
    boundary = f"----hy3d{uuid.uuid4().hex}"
    parts = []
    for k, v in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{safe_name}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n".encode()
        + raw_bytes
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _verify_image_url(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "curl/8.7.1"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if resp.status != 200 or not ctype.startswith("image/"):
            raise RuntimeError(f"Non-image response ({resp.status}, {ctype})")


def upload_temp_image(raw_bytes, filename):
    """Upload a local image with automatic multi-host fallback and HEAD verification."""
    ext = pathlib.Path(filename or "view.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        ext = ".png"
    safe_name = f"view_{uuid.uuid4().hex[:8]}{ext}"
    ctype = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"

    def parse_pomf(txt):
        data = json.loads(txt)
        files = data.get("files") or []
        if not files or not files[0].get("url"):
            raise RuntimeError(f"Unexpected JSON: {txt[:160]}")
        return files[0]["url"].replace("\\/", "/")

    def parse_plain(txt):
        u = txt.strip()
        if not u.startswith("http"):
            raise RuntimeError(f"Unexpected response: {u[:160]}")
        return u

    hosts = [
        ("pomf.lain.la", "https://pomf.lain.la/upload.php", {}, "files[]", parse_pomf),
        ("uguu.se", "https://uguu.se/upload", {}, "files[]", parse_pomf),
        ("litterbox", "https://litterbox.catbox.moe/resources/internals/api.php", {"reqtype": "fileupload", "time": "1h"}, "fileToUpload", parse_plain),
        ("catbox", "https://catbox.moe/user/api.php", {"reqtype": "fileupload"}, "fileToUpload", parse_plain),
    ]

    errors = []
    for host_name, endpoint, fields, file_field, parser in hosts:
        body, mp_ct = _build_multipart(fields, file_field, safe_name, raw_bytes, ctype)
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    endpoint,
                    data=body,
                    method="POST",
                    headers={"Content-Type": mp_ct, "User-Agent": "curl/8.7.1"},
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    txt = resp.read().decode("utf-8", "replace")
                url = parser(txt)
                _verify_image_url(url)
                return url
            except Exception as e:
                errors.append(f"{host_name}#{attempt + 1}: {e}")
                if attempt == 0:
                    time.sleep(1.5)
    raise RuntimeError("All image hosts failed: " + " | ".join(errors[-4:]))


def download_file(url, dest_path, retries=4):
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hy3d-local-studio/2.0"})
            tmp_path = str(dest_path) + ".part"
            with urllib.request.urlopen(req, timeout=300) as resp, open(tmp_path, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    f.write(chunk)
            os.replace(tmp_path, dest_path)
            return os.path.getsize(dest_path)
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Download failed after {retries} tries: {last_err}")


def poll_and_download(local_id, task_id, api_key, host, out_dir, job_name, model="hy-3d-3.6"):
    out_path = pathlib.Path(os.path.expanduser(out_dir or DEFAULT_OUT_DIR))
    out_path.mkdir(parents=True, exist_ok=True)
    start = time.time()
    consecutive_errors = 0

    while True:
        try:
            q = http_json(f"{host}/v1/api/3d/query", {"model": model, "id": task_id}, api_key, retries=2)
            consecutive_errors = 0
        except Exception as e:
            consecutive_errors += 1
            elapsed = int(time.time() - start)
            update_job(local_id, status="retrying", elapsed=elapsed, message=f"Poll blip ({consecutive_errors}/5): {e}")
            if consecutive_errors >= 5:
                raise RuntimeError(f"Lost connection while polling task {task_id} (you can click Resume anytime): {e}")
            time.sleep(6)
            continue

        st = q.get("status", "unknown")
        elapsed = int(time.time() - start)
        credits = q.get("result_credit_consumed")
        if credits is None:
            credits = q.get("credits_consumed")
        update_job(
            local_id,
            model=model,
            status=st,
            elapsed=elapsed,
            credits=credits,
            message=f"[{model}] Task {task_id}: {st} ({elapsed}s)...",
        )
        if st == "completed":
            break
        if st == "failed":
            raise RuntimeError(f"Generation failed on TokenHub: {json.dumps(q)}")
        if elapsed > 1500:
            raise RuntimeError(f"Timed out waiting (25m). Task {task_id} may still finish—click Resume to re-check.")
        time.sleep(5)

    update_job(local_id, status="downloading", message=f"[{model}] Task {task_id} completed! Downloading files...")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = (job_name or "model").strip().replace(" ", "_")
    slug = "".join(c for c in slug if c.isalnum() or c in "-_") or "model"

    download_items = []
    preview_url = ""
    # Hy3D format: q["data"] = [{type, url, preview_image_url}, ...]
    for item in (q.get("data") or []):
        ftype = (item.get("type") or "bin").lower()
        furl = item.get("url")
        if not preview_url and item.get("preview_image_url"):
            preview_url = item["preview_image_url"]
        if furl:
            download_items.append((ftype, furl))

    # Tripo format: q["output"] = {model_url, rendered_image_url, generated_image_url}
    out_obj = q.get("output") if isinstance(q.get("output"), dict) else {}
    if out_obj:
        if out_obj.get("model_url"):
            murl = out_obj["model_url"]
            ext = pathlib.Path(murl.split("?", 1)[0]).suffix.lstrip(".").lower() or "glb"
            download_items.append((ext, murl))
        if not preview_url:
            preview_url = out_obj.get("rendered_image_url") or out_obj.get("generated_image_url") or ""

    saved_files = []
    for idx, (ftype, furl) in enumerate(download_items):
        ext = "zip" if ftype == "obj" else ftype
        fname = f"{slug}-{model}-{stamp}-{task_id[-6:]}.{ext}" if idx < 2 else f"{slug}-{model}-{stamp}-{task_id[-6:]}-{idx}.{ext}"
        dest = out_path / fname
        nbytes = download_file(furl, dest)
        saved_files.append({
            "type": ftype,
            "filename": fname,
            "path": str(dest),
            "size_mb": round(nbytes / (1024 * 1024), 2),
            "url": furl,
        })

    update_job(
        local_id,
        model=model,
        status="done",
        files=saved_files,
        preview_url=preview_url,
        out_dir=str(out_path),
        message=f"Saved {len(saved_files)} file(s) to {out_path}",
    )
    clear_draft()


def _extract_settings_from_req(req_data):
    out = {}
    for k in DEFAULT_SETTINGS:
        if k in req_data and req_data[k] is not None:
            out[k] = req_data[k]
    return out


def run_submit_job(local_id, req_data):
    try:
        api_key = (req_data.get("api_key") or "").strip()
        host = (req_data.get("host") or "https://tokenhub-intl.tencentcloudmaas.com").rstrip("/")
        out_dir = os.path.expanduser(req_data.get("out_dir") or DEFAULT_OUT_DIR)
        model = (req_data.get("model") or "hy-3d-3.6").strip()
        job_name = (req_data.get("job_name") or "character").strip()
        is_tripo = model.lower().startswith("tripo")

        if not req_data.get("_ephemeral"):
            save_config({
                "api_key": api_key,
                "host": host,
                "out_dir": out_dir,
                "settings": _extract_settings_from_req(req_data),
            })

        if not api_key:
            raise RuntimeError("Missing TokenHub API key.")

        views = req_data.get("views") or {}
        front = views.get("front")
        if not front:
            raise RuntimeError("Front image is required.")

        extra_view_keys = [k for k in ("back", "left", "right", "top", "bottom", "left_front", "right_front") if views.get(k)]
        is_multiview = len(extra_view_keys) > 0
        uploaded_urls = {}

        def ensure_url(slot_key, item):
            if item.get("url"):
                u = item["url"].strip()
            else:
                raw = base64.b64decode(item["data_b64"].split(",", 1)[-1])
                u = upload_temp_image(raw, item.get("name") or f"{slot_key}.png")
            uploaded_urls[slot_key] = u
            item["url"] = u
            return u

        note = model_availability_note(model)
        if note:
            update_job(local_id, model=model, status="starting", message=note)

        needs_hosted_views = is_tripo or (is_multiview and model != "hy-3d-express")
        if needs_hosted_views:
            update_job(local_id, model=model, status="uploading", message=f"Uploading view(s) for {model}...")
            ensure_url("front", front)
            for vk in extra_view_keys:
                ensure_url(vk, views[vk])
            update_job(local_id, uploaded_urls=uploaded_urls)
            save_draft_urls(uploaded_urls)

        payload = build_generate_payload(req_data)

        update_job(local_id, model=model, status="submitting", host=host, out_dir=out_dir, job_name=job_name, message=f"Submitting {model} job to {host} (no retry — a 5xx may already have billed)...")
        # Never retry submit. Do not change the payload and submit again (that is a second paid job).
        sub = TokenHubClient(host, api_key).submit(payload)

        task_id = sub.get("id")
        if not task_id:
            raise RuntimeError(f"Submit returned no task id: {sub}")

        update_job(
            local_id,
            model=model,
            status=sub.get("status", "queued"),
            task_id=task_id,
            request_id=sub.get("request_id", ""),
            message=f"[{model}] Job {task_id} queued—polling every 5s...",
        )
        poll_and_download(local_id, task_id, api_key, host, out_dir, job_name, model=model)
    except Exception as exc:
        update_job(local_id, status="error", message=str(exc))


def run_resume_job(local_id, task_id, api_key, host, out_dir, job_name, model="hy-3d-3.6"):
    try:
        if not api_key:
            raise RuntimeError("Missing TokenHub API key.")
        if not task_id:
            raise RuntimeError("Missing Task ID to resume.")
        update_job(
            local_id,
            model=model,
            task_id=task_id,
            host=host,
            out_dir=out_dir,
            job_name=job_name,
            status="resuming",
            message=f"[{model}] Resuming task {task_id}...",
        )
        poll_and_download(local_id, task_id, api_key, host, out_dir, job_name, model=model)
    except Exception as exc:
        update_job(local_id, status="error", message=str(exc))


HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>TokenHub 3D Local Studio</title>
<style>
  :root { --bg:#0d1017; --card:#151a24; --line:#263043; --fg:#e8edf5; --muted:#8f9bb3; --acc:#4f8cff; --ok:#2ecc71; --err:#ff5c6c; --warn:#f39c12; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif; background:var(--bg); color:var(--fg); padding:24px; }
  .wrap { max-width:980px; margin:0 auto; }
  .topbar { display:flex; align-items:flex-start; justify-content:space-between; gap:12px; margin-bottom:16px; }
  h1 { margin:0 0 4px; font-size:22px; }
  .sub { color:var(--muted); font-size:13px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px 18px; margin-bottom:16px; }
  .card h2 { margin:0 0 12px; font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
  .row { display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:12px; margin-bottom:10px; }
  label { display:block; font-size:12px; color:var(--muted); margin-bottom:4px; }
  input[type=text], input[type=password], input[type=number], select {
    width:100%; background:#0c1018; color:var(--fg); border:1px solid var(--line); border-radius:8px; padding:8px 10px; font-size:13px;
  }
  .checks { display:flex; flex-wrap:wrap; gap:16px; margin-top:8px; }
  .checks label { display:flex; align-items:center; gap:6px; color:var(--fg); font-size:13px; cursor:pointer; }
  .grid4 { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }
  @media (max-width:720px){ .grid4{ grid-template-columns:repeat(2,1fr); } }
  .drop {
    position:relative; border:1.5px dashed var(--line); border-radius:10px; height:170px;
    display:flex; flex-direction:column; align-items:center; justify-content:center;
    text-align:center; cursor:pointer; overflow:hidden; background:#0c1018; transition:border-color .15s;
  }
  .drop.over { border-color:var(--acc); background:#111b2e; }
  .drop img { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; background:#090c12; }
  .drop .tag { position:absolute; top:6px; left:6px; background:rgba(13,16,23,.85); padding:2px 7px; border-radius:6px; font-size:11px; font-weight:600; z-index:2; }
  .drop .clr { position:absolute; top:6px; right:6px; background:rgba(255,92,108,.9); color:#fff; border:0; border-radius:6px; padding:2px 7px; font-size:11px; cursor:pointer; z-index:3; display:none; }
  .drop.has .clr { display:block; }
  .drop .hint { font-size:12px; color:var(--muted); padding:0 10px; }
  .btn { background:var(--acc); color:#fff; border:0; border-radius:9px; padding:10px 16px; font-size:13px; font-weight:600; cursor:pointer; text-decoration:none; display:inline-block; }
  .btn:disabled { opacity:.5; cursor:not-allowed; }
  .btn.sec { background:#232c3d; font-size:12px; padding:7px 12px; }
  .btn.warn { background:#3b2d14; color:#ffd480; border:1px solid #6b4e19; font-size:12px; padding:7px 12px; }
  .status { margin-top:12px; font-size:13px; padding:10px 12px; border-radius:8px; background:#0c1018; border:1px solid var(--line); word-break:break-word; }
  .status.ok { border-color:var(--ok); color:#b9f6ca; }
  .status.err { border-color:var(--err); color:#ffb3ba; }
  .files, .history { margin-top:10px; display:flex; flex-direction:column; gap:8px; }
  .fitem { display:flex; align-items:center; justify-content:space-between; gap:10px; flex-wrap:wrap; background:#0c1018; border:1px solid var(--line); border-radius:8px; padding:9px 12px; font-size:12.5px; }
  .badge { padding:2px 7px; border-radius:6px; font-size:11px; font-weight:600; background:#232c3d; }
  .badge.done { background:#163826; color:#8ef5b3; }
  .badge.error { background:#3d1920; color:#ffb3ba; }
  .note { font-size:11.5px; color:var(--muted); margin-top:8px; line-height:1.45; }
  .inline { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  .tabs { display:flex; gap:6px; flex-wrap:wrap; margin-bottom:16px; }
  .tab { background:#1c2433; color:var(--muted); border:1px solid var(--line); border-radius:8px; padding:7px 12px; font-size:12px; font-weight:600; cursor:pointer; }
  .tab.on { background:var(--acc); color:#fff; border-color:var(--acc); }
  .pane { display:none; }
  .pane.on { display:block; }
  .sheetimg { max-width:100%; border-radius:10px; border:1px solid var(--line); background:#090c12; }
  .warnnote { font-size:12px; color:#ffd480; background:#3b2d14; border:1px solid #6b4e19; border-radius:8px; padding:8px 10px; margin-top:8px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <div>
      <h1>TokenHub 3D Local Studio</h1>
      <div class="sub">Generate with TokenHub, keep character projects, and run a <strong>zero-cost local</strong> self-check/repair loop on any GLB.</div>
    </div>
    <div class="inline">
      <button class="btn sec" id="open_dir" type="button">Open Save Folder</button>
      <button class="btn warn" id="restart_btn" type="button">Restart Server</button>
    </div>
  </div>

  <div class="tabs" id="tabs">
    <button class="tab on" type="button" data-tab="generate">Generate</button>
    <button class="tab" type="button" data-tab="project">Character project</button>
    <button class="tab" type="button" data-tab="pipeline">Pipeline (paid)</button>
    <button class="tab" type="button" data-tab="workbench">Workbench</button>
    <button class="tab" type="button" data-tab="selfcheck">Self-check (free)</button>
  </div>

  <div class="pane on" id="pane-generate">
  <div class="card">
    <h2>1. TokenHub Connection</h2>
    <div class="row">
      <div>
        <label>TokenHub API Key</label>
        <input id="api_key" type="password" placeholder="Paste your TokenHub API key" />
      </div>
      <div>
        <label>Endpoint Region</label>
        <select id="host">
          <option value="https://tokenhub-intl.tencentcloudmaas.com">International / Singapore (tokenhub-intl.tencentcloudmaas.com)</option>
          <option value="https://tokenhub.tencentmaas.com">China Mainland / Guangzhou (tokenhub.tencentmaas.com)</option>
        </select>
      </div>
      <div>
        <label>Save Folder</label>
        <input id="out_dir" type="text" />
      </div>
    </div>
  </div>

  <div class="card">
    <div class="inline" style="justify-content:space-between;margin-bottom:10px;">
      <h2 style="margin:0;">2. Drop Images (Front required; Back / Left / Right optional)</h2>
      <button class="btn sec" id="clear_images" type="button">Clear Images</button>
    </div>
    <div class="grid4" id="slots"></div>
    <div class="note">
      Images are cached locally in <code>~/.hy3d_draft/</code> across errors and restarts, and auto-clear once a model downloads. WebP converts to PNG automatically; multi-view uses a 4-host verified fallback chain.
    </div>
  </div>

  <div class="card">
    <div class="inline" style="justify-content:space-between;margin-bottom:10px;">
      <h2 style="margin:0;">3. Model &amp; Settings (auto-cached until Reset)</h2>
      <div class="inline">
        <button class="btn sec" id="refresh_models" type="button">Refresh Active Models</button>
        <button class="btn sec" id="reset_settings" type="button">Reset Settings</button>
      </div>
    </div>
    <div class="row">
      <div>
        <label>3D Model (TokenHub API)</label>
        <select id="model">
          <option value="hy-3d-3.6">Hunyuan 3D 3.6 (hy-3d-3.6)</option>
          <option value="hy-3d-3.1">Hunyuan 3D 3.1 (hy-3d-3.1)</option>
          <option value="hy-3d-3.0">Hunyuan 3D 3.0 (China-mainland docs only)</option>
          <option value="hy-3d-express">Hunyuan 3D Express (hy-3d-express)</option>
          <option value="tripo-3d-3.1">Tripo 3D 3.1 (tripo-3d-3.1)</option>
          <option value="tripo-3d-p2">Tripo 3D P2 (confirm via GET /v1/models)</option>
          <option value="tripo-3d-p1">Tripo 3D P1 (tripo-3d-p1)</option>
        </select>
        <div class="note" id="models_note" style="margin-top:4px;"></div>
      </div>
      <div>
        <label>Model Filename Prefix</label>
        <input id="job_name" type="text" value="character" />
      </div>
    </div>

    <div id="hy3d_panel">
      <div class="row">
        <div>
          <label>Mode (generate_type)</label>
          <select id="generate_type">
            <option value="Normal">Normal (Textured Mesh)</option>
            <option value="Geometry">Geometry (Untextured Clay)</option>
          </select>
        </div>
        <div>
          <label id="face_count_label">Target Face Count (depends on model)</label>
          <input id="face_count" type="number" min="1000" max="2000000" step="10000" value="500000" />
        </div>
        <div>
          <label>Texture Resolution (3.6)</label>
          <select id="tex_res">
            <option value="2k">2K</option>
            <option value="4k" selected>4K (default)</option>
            <option value="8k">8K</option>
          </select>
        </div>
        <div>
          <label>Texture Format (3.6)</label>
          <select id="tex_fmt">
            <option value="jpeg" selected>JPEG (default)</option>
            <option value="png">PNG</option>
            <option value="webp">WebP</option>
          </select>
        </div>
        <div>
          <label>Extra Export Format (GLB + OBJ always returned)</label>
          <select id="result_format">
            <option value="DEFAULT" selected>Default (GLB + OBJ zip)</option>
            <option value="FBX">+ FBX</option>
            <option value="STL">+ STL</option>
            <option value="USDZ">+ USDZ</option>
          </select>
        </div>
        <div>
          <label>AO Strength (multi-view only, 0–1)</label>
          <input id="ao_strength" type="number" min="0" max="1" step="0.1" value="0" />
        </div>
      </div>
      <div class="checks">
        <label><input id="enable_pbr" type="checkbox" checked /> Enable PBR (Normal / Roughness / Metallic)</label>
        <label><input id="seam_less" type="checkbox" /> Seamless UVs (prefer fewer seams)</label>
        <label><input id="bake_lighting" type="checkbox" /> Bake Input Lighting</label>
      </div>
    </div>

    <div id="tripo_panel" style="display:none;">
      <div class="row">
        <div>
          <label>Face Limit (0 = auto; P1 ≤20k, P2 ≤50k, 3.1 ≤1.5M)</label>
          <input id="tripo_face_limit" type="number" min="0" max="2000000" step="5000" value="100000" />
        </div>
        <div>
          <label>Texture Quality</label>
          <select id="tripo_tex_quality">
            <option value="fast">Fast (v3.5)</option>
            <option value="standard" selected>Standard</option>
            <option value="detailed">Detailed</option>
            <option value="extreme">Extreme (8K)</option>
          </select>
        </div>
        <div>
          <label>Geometry Quality (Tripo 3.1)</label>
          <select id="tripo_geo_quality">
            <option value="standard" selected>Standard</option>
            <option value="detailed">Detailed (Ultra)</option>
          </select>
        </div>
        <div>
          <label>Texture Alignment</label>
          <select id="tripo_tex_align">
            <option value="original_image" selected>Original Image</option>
            <option value="geometry">Geometry</option>
          </select>
        </div>
      </div>
      <div class="checks">
        <label><input id="tripo_texture" type="checkbox" checked /> Generate Texture</label>
        <label><input id="tripo_pbr" type="checkbox" checked /> Enable PBR</label>
        <label><input id="tripo_quad" type="checkbox" /> Quad Mesh (3.1 ≤150k; P2 ≤25k)</label>
        <label><input id="tripo_smart_low_poly" type="checkbox" /> Smart Low-Poly (3.1)</label>
        <label><input id="tripo_delight" type="checkbox" checked /> Delight (remove source shading)</label>
      </div>
    </div>
  </div>

  <div class="inline">
    <button class="btn" id="go">Generate &amp; Download 3D Model</button>
    <input id="resume_id" type="text" placeholder="Or paste an existing Task ID to resume/download..." style="max-width:320px;" />
    <button class="btn sec" id="resume_manual" type="button">Resume Task ID</button>
  </div>

  <div id="status" class="status" style="display:none;"></div>
  <div id="files" class="files"></div>

  <div class="card" style="margin-top:18px;">
    <h2>Recent Jobs (saved across restarts — click Resume to re-poll or re-download without paying again)</h2>
    <div id="history" class="history"><div class="note">No jobs yet.</div></div>
  </div>
  </div><!-- /pane-generate -->

  <div class="pane" id="pane-project">
    <div class="card">
      <h2>Character project</h2>
      <p class="note">One folder holds source stills, turnaround views, 2.5D puppet inputs, and 3D outputs. Reference rigs are local paths only — never uploaded. Projects live in <code>~/.hy3d_projects/</code> (gitignored on your machine).</p>
      <div class="row">
        <div><label>New project name</label><input id="proj_name" type="text" value="character" /></div>
        <div><label>Existing project folder</label><input id="proj_path" type="text" placeholder="/Users/…/.hy3d_projects/character" /></div>
      </div>
      <div class="inline">
        <button class="btn" id="proj_new" type="button">Create project</button>
        <button class="btn sec" id="proj_load" type="button">Load folder</button>
      </div>
      <div id="proj_status" class="status" style="display:none;"></div>
      <div class="row" style="margin-top:12px;">
        <div><label>Add image (absolute local path)</label><input id="proj_img" type="text" placeholder="/path/to/front.png" /></div>
        <div>
          <label>Slot</label>
          <select id="proj_slot"><option>front</option><option>back</option><option>left</option><option>right</option></select>
        </div>
        <div>
          <label>Kind</label>
          <select id="proj_kind"><option value="sources">sources</option><option value="turnaround">turnaround</option></select>
        </div>
      </div>
      <div class="inline">
        <button class="btn sec" id="proj_addimg" type="button">Copy image into project</button>
      </div>
      <div class="row" style="margin-top:12px;">
        <div><label>Known-good reference GLB/FBX (local path, never uploaded)</label><input id="proj_ref" type="text" /></div>
        <div><label>2.5D pose pack folder (manifest.json)</label><input id="proj_puppet_src" type="text" /></div>
        <div><label>Or single image → modest 2.5D layers (not Live2D)</label><input id="proj_puppet_img" type="text" /></div>
      </div>
      <div class="inline">
        <button class="btn sec" id="proj_ref_btn" type="button">Set reference path</button>
        <button class="btn sec" id="proj_puppet_btn" type="button">Ingest / build puppet</button>
      </div>
      <div id="proj_likeness" class="note" style="margin-top:12px;"></div>
    </div>
  </div>

  <div class="pane" id="pane-pipeline">
    <div class="card">
      <h2>Paid TokenHub stages</h2>
      <div class="warnnote">Every submit spends credits. Automatic paid retries are <strong>off</strong>. Resume polls an existing task id. Animation chains by <em>rig task id</em>; retopo/rig need the previous result URL (valid ~24h). Uploading a local GLB to an anonymous public host is opt-in only and is not done from this UI.</div>
      <div class="row" style="margin-top:12px;">
        <div>
          <label>Generate model</label>
          <select id="pipe_gen">
            <option value="tripo-3d-3.1">tripo-3d-3.1</option>
            <option value="hy-3d-3.6">hy-3d-3.6</option>
            <option value="hy-3d-express">hy-3d-express</option>
            <option value="hy-3d-3.1">hy-3d-3.1</option>
            <option value="tripo-3d-p1">tripo-3d-p1</option>
          </select>
        </div>
        <div>
          <label>Retopo</label>
          <select id="pipe_retopo">
            <option value="tripo-3d-retopology">tripo-3d-retopology</option>
            <option value="hy-3d-retopology">hy-3d-retopology</option>
          </select>
        </div>
        <div>
          <label>Rig</label>
          <select id="pipe_rig">
            <option value="tripo-3d-rigging">tripo-3d-rigging (spec mixamo)</option>
            <option value="hy-3d-rigging">hy-3d-rigging</option>
          </select>
        </div>
        <div><label>Hard credit cap (0 = unset)</label><input id="pipe_cap" type="number" min="0" value="0" /></div>
      </div>
      <div class="inline">
        <button class="btn" id="pipe_est" type="button">Estimate credits</button>
      </div>
      <pre id="pipe_est_out" class="status" style="display:none;white-space:pre-wrap;"></pre>
      <div class="note">Run stages from the CLI so a crash can resume without a second submit:<br/>
        <code>python3 charpipe_cli.py pipeline run --project ~/.hy3d_projects/character --stage generate --model tripo-3d-3.1 --credit-cap 80</code>
      </div>
    </div>
  </div>

  <div class="pane" id="pane-workbench">
    <div class="card">
      <h2>Tool workbench</h2>
      <p class="note">The pipeline is a harness: a recipe lists tools from different makers. TokenHub, local Blender check/repair, and Angelo are adapters behind one interface. Third-party tools are installed separately — never vendored into this repo. Reference rigs never leave this machine. Remote/third-party sends need explicit opt-in.</p>
      <div class="inline">
        <button class="btn" id="wb_doctor" type="button">Doctor (what's on the bench)</button>
        <button class="btn sec" id="wb_recipe" type="button">Load default recipe</button>
      </div>
      <pre id="wb_doctor_out" class="status" style="display:none;white-space:pre-wrap;max-height:280px;overflow:auto;"></pre>
      <label style="margin-top:12px;display:block;">Recipe JSON (editable, persisted on the project)</label>
      <textarea id="wb_recipe_json" style="width:100%;min-height:180px;font-family:ui-monospace,monospace;font-size:12px;background:#0f141c;color:#e7ecf3;border:1px solid var(--line);border-radius:8px;padding:8px;"></textarea>
      <div class="row" style="margin-top:12px;">
        <div><label>Project folder</label><input id="wb_project" type="text" placeholder="~/.hy3d_projects/character" /></div>
        <div><label>Starting local GLB</label><input id="wb_glb" type="text" /></div>
      </div>
      <div class="inline">
        <button class="btn sec" id="wb_save" type="button">Save recipe to project</button>
        <button class="btn" id="wb_run" type="button">Run recipe (local tools; TokenHub skipped unless key+opt-in)</button>
      </div>
      <pre id="wb_run_out" class="status" style="display:none;white-space:pre-wrap;"></pre>
      <p class="note">Angelo Lite: <code>python3 charpipe_cli.py tools install-angelo</code> downloads the official 4.0.1 binary to <code>~/.local/opt/angelo-lite</code> (outside git). Agent/chat features need <em>your</em> LLM key — this studio will not spend it. Full Desktop <code>angelo --file</code> is documented but untested on Linux CI.</p>
    </div>
  </div>

  <div class="pane" id="pane-selfcheck">
    <div class="card">
      <h2>Local self-check &amp; repair (zero TokenHub cost)</h2>
      <p class="note">With Blender 5.x, Workbench renders real base-color textures (JPEG/PNG/WebP), anatomical ROM, and embedded animation samples. Without Blender, topology and weights still run in stdlib Python and the report says rendering was skipped. Bounded repairs are kept only when the score improves and held-out views do not regress. A check that could not run is <code>not_run</code>, never PASS. Rigid models get <code>not_applicable</code> for deformation. Overall PASS with most checks unrun is <code>incomplete</code>.</p>
      <div class="row">
        <div><label>Local GLB/FBX path</label><input id="sc_model" type="text" placeholder="/path/to/model.glb" /></div>
        <div><label>Output folder</label><input id="sc_out" type="text" placeholder="~/.hy3d_qa/run" /></div>
        <div><label>Reference images: front PNG</label><input id="sc_ref_front" type="text" /></div>
        <div><label>Known-good rig (local, optional)</label><input id="sc_ref_model" type="text" /></div>
      </div>
      <div class="inline">
        <button class="btn" id="sc_go" type="button">Run self-check</button>
      </div>
      <div id="sc_status" class="status" style="display:none;"></div>
      <img id="sc_sheet" class="sheetimg" style="display:none;margin-top:12px;" alt="diagnostic sheet" />
    </div>
  </div>
</div>

<script>
const VIEWS = [
  { key: 'front', label: 'Front (Required)' },
  { key: 'back',  label: 'Back' },
  { key: 'left',  label: 'Left' },
  { key: 'right', label: 'Right' },
];
const state = {};
const slotUI = {};
let activePoll = null;

function fileToCleanPngOrJpg(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = reject;
    reader.onload = () => {
      const lower = (file.name || '').toLowerCase();
      if (lower.endsWith('.png') || lower.endsWith('.jpg') || lower.endsWith('.jpeg')) {
        return resolve({ name: file.name, data_b64: reader.result });
      }
      // Convert WebP or other browser-supported formats to PNG via canvas
      const img = new Image();
      img.onload = () => {
        const c = document.createElement('canvas');
        c.width = img.naturalWidth; c.height = img.naturalHeight;
        c.getContext('2d').drawImage(img, 0, 0);
        resolve({ name: (file.name || 'view').replace(/\.[^.]+$/, '') + '.png', data_b64: c.toDataURL('image/png') });
      };
      img.onerror = () => resolve({ name: file.name, data_b64: reader.result });
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  });
}

function makeSlot(v) {
  const box = document.createElement('div');
  box.className = 'drop';
  box.innerHTML = `<span class="tag">${v.label}</span><button class="clr" type="button">×</button><div class="hint">Drop PNG/JPG/WebP<br/>or click</div><input type="file" accept="image/*" hidden />`;
  const inp = box.querySelector('input');
  const clr = box.querySelector('.clr');
  function renderSlot(item) {
    if (!item) {
      delete state[v.key];
      const img = box.querySelector('img'); if (img) img.remove();
      inp.value = '';
      box.classList.remove('has');
      return;
    }
    state[v.key] = item;
    let img = box.querySelector('img');
    if (!img) { img = document.createElement('img'); box.appendChild(img); }
    img.src = item.data_b64;
    box.classList.add('has');
  }
  slotUI[v.key] = renderSlot;
  async function loadFile(file) {
    if (!file) return;
    const clean = await fileToCleanPngOrJpg(file);
    renderSlot(clean);
    fetch('/api/draft/slot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot: v.key, name: clean.name, data_b64: clean.data_b64 }),
    }).catch(() => {});
  }
  box.addEventListener('click', e => { if (e.target !== clr) inp.click(); });
  inp.addEventListener('change', () => loadFile(inp.files[0]));
  clr.addEventListener('click', e => {
    e.stopPropagation();
    renderSlot(null);
    fetch('/api/draft/slot', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot: v.key, clear: true }),
    }).catch(() => {});
  });
  box.addEventListener('dragover', e => { e.preventDefault(); box.classList.add('over'); });
  box.addEventListener('dragleave', () => box.classList.remove('over'));
  box.addEventListener('drop', e => { e.preventDefault(); box.classList.remove('over'); loadFile(e.dataTransfer.files[0]); });
  return box;
}

const slotsEl = document.getElementById('slots');
VIEWS.forEach(v => slotsEl.appendChild(makeSlot(v)));

async function refreshHistory() {
  try {
    const jobs = await fetch('/api/jobs').then(r => r.json());
    const el = document.getElementById('history');
    if (!jobs.length) { el.innerHTML = '<div class="note">No jobs yet.</div>'; return; }
    el.innerHTML = '';
    jobs.forEach(j => {
      const row = document.createElement('div');
      row.className = 'fitem';
      const cls = j.status === 'done' ? 'done' : (j.status === 'error' ? 'error' : '');
      const tid = j.task_id ? `<code>${j.task_id}</code>` : '<em>no task id</em>';
      const mtag = j.model ? `<span class="badge">${j.model}</span> ` : '';
      const info = `<div><span class="badge ${cls}">${j.status}</span> ${mtag}<strong>${j.job_name || 'hy3d'}</strong> · ${tid}${j.credits != null ? ` · ${j.credits} cr` : ''}<div class="note" style="margin-top:3px;">${j.message || ''}</div></div>`;
      const actions = document.createElement('div');
      actions.className = 'inline';
      if (j.task_id) {
        const rb = document.createElement('button');
        rb.className = 'btn sec';
        rb.textContent = j.status === 'done' ? 'Re-download' : 'Resume';
        rb.onclick = () => startResume(j.task_id, j.job_name || 'character', j.local_id, j.model || '');
        actions.appendChild(rb);
      }
      row.innerHTML = info;
      row.appendChild(actions);
      el.appendChild(row);
    });
  } catch (_) {}
}

function watchJob(localId) {
  const st = document.getElementById('status');
  const filesEl = document.getElementById('files');
  const btn = document.getElementById('go');
  if (activePoll) clearInterval(activePoll);
  st.style.display = 'block';
  st.className = 'status';
  btn.disabled = true;

  activePoll = setInterval(async () => {
    try {
      const j = await fetch(`/api/job/${localId}`).then(r => r.json());
      st.textContent = j.message || j.status;
      if (j.uploaded_urls) {
        // Cache temp URLs on state so a quick retry skips re-uploading
        Object.entries(j.uploaded_urls).forEach(([k, u]) => { if (state[k]) state[k].url = u; });
      }
      if (j.status === 'done') {
        clearInterval(activePoll); activePoll = null;
        btn.disabled = false;
        st.className = 'status ok';
        st.textContent = j.message + (j.credits != null ? ` (Credits used: ${j.credits})` : '');
        filesEl.innerHTML = '';
        (j.files || []).forEach(f => {
          const d = document.createElement('div');
          d.className = 'fitem';
          d.innerHTML = `<span><strong>${f.filename}</strong> (${f.size_mb} MB) — <code>${f.path}</code></span><a class="btn sec" href="${f.url}" target="_blank">Direct Link</a>`;
          filesEl.appendChild(d);
        });
        Object.values(slotUI).forEach(fn => fn(null));
        refreshHistory();
      } else if (j.status === 'error') {
        clearInterval(activePoll); activePoll = null;
        btn.disabled = false;
        st.className = 'status err';
        refreshHistory();
      }
    } catch (_) {}
  }, 2000);
}

function collectSettings() {
  return {
    model: document.getElementById('model').value,
    job_name: document.getElementById('job_name').value,
    generate_type: document.getElementById('generate_type').value,
    face_count: Number(document.getElementById('face_count').value || 500000),
    tex_res: document.getElementById('tex_res').value,
    tex_fmt: document.getElementById('tex_fmt').value,
    result_format: document.getElementById('result_format').value,
    ao_strength: Number(document.getElementById('ao_strength').value || 0),
    enable_pbr: document.getElementById('enable_pbr').checked,
    seam_less: document.getElementById('seam_less').checked,
    bake_lighting: document.getElementById('bake_lighting').checked,
    tripo_face_limit: Number(document.getElementById('tripo_face_limit').value || 0),
    tripo_tex_quality: document.getElementById('tripo_tex_quality').value,
    tripo_geo_quality: document.getElementById('tripo_geo_quality').value,
    tripo_tex_align: document.getElementById('tripo_tex_align').value,
    tripo_texture: document.getElementById('tripo_texture').checked,
    tripo_pbr: document.getElementById('tripo_pbr').checked,
    tripo_quad: document.getElementById('tripo_quad').checked,
    tripo_smart_low_poly: document.getElementById('tripo_smart_low_poly').checked,
    tripo_delight: document.getElementById('tripo_delight').checked,
  };
}

function updateModelPanels() {
  const m = (document.getElementById('model').value || '').toLowerCase();
  const isTripo = m.startsWith('tripo');
  const isExpress = m === 'hy-3d-express';
  document.getElementById('hy3d_panel').style.display = isTripo ? 'none' : 'block';
  document.getElementById('tripo_panel').style.display = isTripo ? 'block' : 'none';
  const fc = document.getElementById('face_count');
  const fcl = document.getElementById('face_count_label');
  const gtWrap = document.getElementById('generate_type');
  if (isExpress) {
    fcl.textContent = 'Face count is not a documented Express field (ignored)';
    fc.disabled = true;
  } else {
    fc.disabled = false;
    if (m === 'hy-3d-3.6') { fcl.textContent = 'Target Face Count [1000, 2000000]'; fc.min = 1000; fc.max = 2000000; }
    else { fcl.textContent = 'Target Face Count [3000, 1500000]'; fc.min = 3000; fc.max = 1500000; }
  }
}

function applySettings(s) {
  if (!s) return;
  const setVal = (id, v) => { if (v !== undefined && v !== null) document.getElementById(id).value = String(v); };
  const setChk = (id, v) => { if (v !== undefined && v !== null) document.getElementById(id).checked = Boolean(v); };
  const sel = document.getElementById('model');
  if (s.model && !Array.from(sel.options).some(o => o.value === s.model)) {
    const opt = document.createElement('option');
    opt.value = s.model; opt.textContent = s.model;
    sel.appendChild(opt);
  }
  setVal('model', s.model);
  setVal('job_name', s.job_name);
  setVal('generate_type', s.generate_type);
  setVal('face_count', s.face_count);
  setVal('tex_res', s.tex_res);
  setVal('tex_fmt', s.tex_fmt);
  setVal('result_format', s.result_format);
  setVal('ao_strength', s.ao_strength);
  setChk('enable_pbr', s.enable_pbr);
  setChk('seam_less', s.seam_less);
  setChk('bake_lighting', s.bake_lighting);
  setVal('tripo_face_limit', s.tripo_face_limit);
  setVal('tripo_tex_quality', s.tripo_tex_quality);
  setVal('tripo_geo_quality', s.tripo_geo_quality);
  setVal('tripo_tex_align', s.tripo_tex_align);
  setChk('tripo_texture', s.tripo_texture);
  setChk('tripo_pbr', s.tripo_pbr);
  setChk('tripo_quad', s.tripo_quad);
  setChk('tripo_smart_low_poly', s.tripo_smart_low_poly);
  setChk('tripo_delight', s.tripo_delight);
  updateModelPanels();
}

let saveTimer = null;
function scheduleSaveSettings() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key: document.getElementById('api_key').value,
        host: document.getElementById('host').value,
        out_dir: document.getElementById('out_dir').value,
        settings: collectSettings(),
      }),
    }).catch(() => {});
  }, 250);
}

async function refreshModels() {
  const noteEl = document.getElementById('models_note');
  noteEl.textContent = 'Checking active 3D models on TokenHub...';
  try {
    const res = await fetch('/api/models', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key: document.getElementById('api_key').value,
        host: document.getElementById('host').value,
      }),
    }).then(r => r.json());
    const sel = document.getElementById('model');
    const prev = sel.value;
    sel.innerHTML = '';
    (res.models || []).forEach(m => {
      const opt = document.createElement('option');
      opt.value = m.id;
      const tag = m.active === true ? ' ✓' : (m.active === false ? ' (not active)' : '');
      opt.textContent = `${m.label}${tag}`;
      sel.appendChild(opt);
    });
    if (prev && Array.from(sel.options).some(o => o.value === prev)) sel.value = prev;
    updateModelPanels();
    noteEl.textContent = res.note || '';
  } catch (e) {
    noteEl.textContent = 'Could not sync live models (built-in list ready).';
  }
}

async function startResume(taskId, jobName, existingLocalId, jobModel) {
  const st = document.getElementById('status');
  st.style.display = 'block';
  st.className = 'status';
  st.textContent = `Resuming ${taskId}...`;
  const res = await fetch('/api/resume', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      task_id: taskId.trim(),
      local_id: existingLocalId || '',
      model: jobModel || document.getElementById('model').value,
      job_name: jobName || document.getElementById('job_name').value,
      api_key: document.getElementById('api_key').value,
      host: document.getElementById('host').value,
      out_dir: document.getElementById('out_dir').value,
    }),
  }).then(r => r.json());
  if (res.error) { st.className = 'status err'; st.textContent = res.error; return; }
  watchJob(res.local_id);
}

const SETTINGS_IDS = [
  'api_key','host','out_dir','model','job_name','generate_type','face_count','tex_res','tex_fmt',
  'result_format','ao_strength','enable_pbr','seam_less','bake_lighting',
  'tripo_face_limit','tripo_tex_quality','tripo_geo_quality','tripo_tex_align',
  'tripo_texture','tripo_pbr','tripo_quad','tripo_smart_low_poly','tripo_delight'
];
SETTINGS_IDS.forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  el.addEventListener('change', () => { if (id === 'model') updateModelPanels(); scheduleSaveSettings(); });
  if (el.tagName === 'INPUT' && el.type !== 'checkbox') el.addEventListener('input', scheduleSaveSettings);
});

document.getElementById('refresh_models').addEventListener('click', refreshModels);
document.getElementById('reset_settings').addEventListener('click', async () => {
  const cfg = await fetch('/api/settings/reset', { method: 'POST' }).then(r => r.json());
  applySettings(cfg.settings);
  const st = document.getElementById('status');
  st.style.display = 'block'; st.className = 'status'; st.textContent = 'Model and settings reset to defaults.';
});
document.getElementById('clear_images').addEventListener('click', async () => {
  Object.values(slotUI).forEach(fn => fn(null));
  await fetch('/api/draft/clear', { method: 'POST' }).catch(() => {});
  const st = document.getElementById('status');
  st.style.display = 'block'; st.className = 'status'; st.textContent = 'Cleared cached draft images.';
});

fetch('/api/config').then(r => r.json()).then(cfg => {
  document.getElementById('api_key').value = cfg.api_key || '';
  if (cfg.host) document.getElementById('host').value = cfg.host;
  document.getElementById('out_dir').value = cfg.out_dir || '';
  applySettings(cfg.settings);
  refreshHistory();
  if (cfg.api_key) refreshModels();
});
fetch('/api/draft').then(r => r.json()).then(draft => {
  let count = 0;
  Object.entries(draft || {}).forEach(([k, item]) => {
    if (slotUI[k] && item && item.data_b64) { slotUI[k](item); count++; }
  });
  if (count > 0) {
    const st = document.getElementById('status');
    st.style.display = 'block';
    st.className = 'status';
    st.textContent = `Restored ${count} cached image(s) from local draft.`;
  }
}).catch(() => {});

document.getElementById('open_dir').addEventListener('click', () => {
  fetch('/api/open-dir', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ out_dir: document.getElementById('out_dir').value }) });
});

document.getElementById('restart_btn').addEventListener('click', async () => {
  const st = document.getElementById('status');
  st.style.display = 'block';
  st.className = 'status';
  st.textContent = 'Restarting local server... page will reload in 2 seconds.';
  try { await fetch('/api/restart', { method: 'POST' }); } catch (_) {}
  setTimeout(() => location.reload(), 2000);
});

document.getElementById('resume_manual').addEventListener('click', () => {
  const tid = document.getElementById('resume_id').value.trim();
  if (!tid) return;
  startResume(tid, document.getElementById('job_name').value, '');
});

document.getElementById('go').addEventListener('click', async () => {
  const st = document.getElementById('status');
  const filesEl = document.getElementById('files');
  filesEl.innerHTML = '';
  st.style.display = 'block';
  st.className = 'status';
  if (!state.front) { st.className = 'status err'; st.textContent = 'Drop a Front image first.'; return; }
  st.textContent = 'Starting job...';
  try {
    const res = await fetch('/api/submit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        api_key: document.getElementById('api_key').value,
        host: document.getElementById('host').value,
        out_dir: document.getElementById('out_dir').value,
        ...collectSettings(),
        views: state,
      }),
    }).then(r => r.json());
    if (res.error) throw new Error(res.error);
    watchJob(res.local_id);
  } catch (e) {
    st.className = 'status err';
    st.textContent = e.message;
  }
});

document.querySelectorAll('#tabs .tab').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#tabs .tab').forEach(b => b.classList.remove('on'));
    document.querySelectorAll('.pane').forEach(p => p.classList.remove('on'));
    btn.classList.add('on');
    document.getElementById('pane-' + btn.dataset.tab).classList.add('on');
  });
});

function projStatus(msg, cls) {
  const el = document.getElementById('proj_status');
  el.style.display = 'block'; el.className = 'status ' + (cls || ''); el.textContent = msg;
}
document.getElementById('proj_new').addEventListener('click', async () => {
  const res = await fetch('/api/charpipe/project/new', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ name: document.getElementById('proj_name').value }) }).then(r => r.json());
  document.getElementById('proj_path').value = res.path || '';
  projStatus('Created ' + (res.path || JSON.stringify(res)), res.error ? 'err' : 'ok');
});
document.getElementById('proj_load').addEventListener('click', async () => {
  const res = await fetch('/api/charpipe/project/get', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ project: document.getElementById('proj_path').value }) }).then(r => r.json());
  projStatus(res.error || ('Loaded ' + res.name), res.error ? 'err' : 'ok');
  document.getElementById('proj_likeness').textContent = JSON.stringify(res.likeness || {}, null, 2);
});
document.getElementById('proj_addimg').addEventListener('click', async () => {
  const res = await fetch('/api/charpipe/project/add', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    project: document.getElementById('proj_path').value, kind: document.getElementById('proj_kind').value,
    slot: document.getElementById('proj_slot').value, image: document.getElementById('proj_img').value
  }) }).then(r => r.json());
  projStatus(res.error || 'Image copied into project', res.error ? 'err' : 'ok');
});
document.getElementById('proj_ref_btn').addEventListener('click', async () => {
  const res = await fetch('/api/charpipe/project/add', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    project: document.getElementById('proj_path').value, reference_model: document.getElementById('proj_ref').value
  }) }).then(r => r.json());
  projStatus(res.error || ('Reference path stored locally: ' + (res.reference_model || '')), res.error ? 'err' : 'ok');
});
document.getElementById('proj_puppet_btn').addEventListener('click', async () => {
  const body = { project: document.getElementById('proj_path').value };
  if (document.getElementById('proj_puppet_src').value) body.src = document.getElementById('proj_puppet_src').value;
  if (document.getElementById('proj_puppet_img').value) body.image = document.getElementById('proj_puppet_img').value;
  const res = await fetch('/api/charpipe/puppet', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body) }).then(r => r.json());
  projStatus(res.error || ('Puppet: ' + (res.source_kind || 'ok') + ' — not Live2D'), res.error ? 'err' : 'ok');
});
document.getElementById('pipe_est').addEventListener('click', async () => {
  const res = await fetch('/api/charpipe/pipeline/estimate', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    generate_model: document.getElementById('pipe_gen').value,
    retopo_model: document.getElementById('pipe_retopo').value,
    rig_model: document.getElementById('pipe_rig').value,
    credit_cap: Number(document.getElementById('pipe_cap').value || 0),
  }) }).then(r => r.json());
  const el = document.getElementById('pipe_est_out');
  el.style.display = 'block';
  el.textContent = JSON.stringify(res, null, 2);
});
let scPoll = null;
document.getElementById('sc_go').addEventListener('click', async () => {
  const st = document.getElementById('sc_status');
  st.style.display = 'block'; st.className = 'status'; st.textContent = 'Starting local self-check (no TokenHub calls)…';
  const res = await fetch('/api/charpipe/selfcheck', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    model: document.getElementById('sc_model').value,
    out_dir: document.getElementById('sc_out').value,
    ref_front: document.getElementById('sc_ref_front').value,
    reference_model: document.getElementById('sc_ref_model').value,
  }) }).then(r => r.json());
  if (res.error) { st.className = 'status err'; st.textContent = res.error; return; }
  if (scPoll) clearInterval(scPoll);
  scPoll = setInterval(async () => {
    const j = await fetch('/api/charpipe/run/' + res.run_id).then(r => r.json());
    st.textContent = j.message || j.status;
    if (j.status === 'done') {
      clearInterval(scPoll); scPoll = null;
      st.className = 'status ' + (j.report && j.report.status === 'PASS' ? 'ok' : 'err');
      st.textContent = JSON.stringify({ status: j.report.status, score: j.report.score, artifacts: j.report.artifacts, honesty: j.report.honesty }, null, 2);
      const sheet = j.report && j.report.artifacts && j.report.artifacts.sheet;
      if (sheet) {
        const img = document.getElementById('sc_sheet');
        img.style.display = 'block';
        img.src = '/api/charpipe/png?path=' + encodeURIComponent(sheet);
      }
    } else if (j.status === 'error') {
      clearInterval(scPoll); scPoll = null;
      st.className = 'status err';
    }
  }, 1500);
});
document.getElementById('wb_doctor').addEventListener('click', async () => {
  const el = document.getElementById('wb_doctor_out');
  el.style.display = 'block';
  el.textContent = 'Checking tools…';
  const res = await fetch('/api/charpipe/doctor').then(r => r.json());
  el.textContent = JSON.stringify(res, null, 2);
});
document.getElementById('wb_recipe').addEventListener('click', async () => {
  const proj = document.getElementById('wb_project').value || document.getElementById('proj_path').value;
  const res = await fetch('/api/charpipe/recipe/show', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ project: proj }) }).then(r => r.json());
  document.getElementById('wb_recipe_json').value = JSON.stringify(res.error ? res : { version: res.version, name: res.name, notes: res.notes, steps: res.steps }, null, 2);
});
document.getElementById('wb_save').addEventListener('click', async () => {
  const el = document.getElementById('wb_run_out');
  el.style.display = 'block';
  let recipe;
  try { recipe = JSON.parse(document.getElementById('wb_recipe_json').value); }
  catch (e) { el.className = 'status err'; el.textContent = 'Recipe is not JSON: ' + e.message; return; }
  const proj = document.getElementById('wb_project').value || document.getElementById('proj_path').value;
  const res = await fetch('/api/charpipe/recipe/save', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ project: proj, recipe }) }).then(r => r.json());
  el.className = 'status ' + (res.error ? 'err' : 'ok');
  el.textContent = JSON.stringify(res, null, 2);
});
let wbPoll = null;
document.getElementById('wb_run').addEventListener('click', async () => {
  const el = document.getElementById('wb_run_out');
  el.style.display = 'block'; el.className = 'status'; el.textContent = 'Starting recipe…';
  let recipe = null;
  const raw = document.getElementById('wb_recipe_json').value.trim();
  if (raw) {
    try { recipe = JSON.parse(raw); }
    catch (e) { el.className = 'status err'; el.textContent = 'Recipe is not JSON: ' + e.message; return; }
  }
  const proj = document.getElementById('wb_project').value || document.getElementById('proj_path').value;
  const res = await fetch('/api/charpipe/recipe/run', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({
    project: proj, glb: document.getElementById('wb_glb').value, recipe
  }) }).then(r => r.json());
  if (res.error) { el.className = 'status err'; el.textContent = res.error; return; }
  if (wbPoll) clearInterval(wbPoll);
  wbPoll = setInterval(async () => {
    const j = await fetch('/api/charpipe/run/' + res.run_id).then(r => r.json());
    el.textContent = j.message || j.status;
    if (j.status === 'done' || j.status === 'error') {
      clearInterval(wbPoll); wbPoll = null;
      el.className = 'status ' + (j.status === 'done' ? 'ok' : 'err');
      el.textContent = JSON.stringify(j.run || j, null, 2);
    }
  }, 1500);
});
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _gate(self, mutating=False):
        if not host_allowed(self.headers.get("Host") or "", PORT):
            self._send(421, json.dumps({"error": "Refusing non-localhost Host (DNS rebinding guard)."}))
            return False
        if mutating and not origin_allowed(self.headers.get("Origin") or "", self.headers.get("Referer") or "", PORT):
            self._send(403, json.dumps({"error": "Cross-origin POST refused."}))
            return False
        return True

    def _send(self, code, data, ctype="application/json"):
        raw = data.encode("utf-8") if isinstance(data, str) else data
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if not self._gate(False):
            return
        from charpipe.studio_routes import handle_get as charpipe_get
        if charpipe_get(self, self.path):
            return
        if self.path == "/" or self.path.startswith("/?"):
            return self._send(200, HTML_PAGE, "text/html; charset=utf-8")
        if self.path == "/api/config":
            return self._send(200, json.dumps(load_config()))
        if self.path == "/api/draft":
            return self._send(200, json.dumps(load_draft()))
        if self.path == "/api/jobs":
            with JOBS_LOCK:
                items = sorted(JOBS.values(), key=lambda j: j.get("created_ts", 0), reverse=True)[:25]
            return self._send(200, json.dumps(items))
        if self.path.startswith("/api/job/"):
            lid = self.path.split("/api/job/", 1)[1]
            with JOBS_LOCK:
                job = JOBS.get(lid)
            if not job:
                return self._send(404, json.dumps({"error": "Job not found"}))
            return self._send(200, json.dumps(job))
        self._send(404, json.dumps({"error": "Not found"}))

    def do_POST(self):
        if not self._gate(True):
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length > 32 * 1024 * 1024:
            return self._send(413, json.dumps({"error": "Request too large"}))
        body = self.rfile.read(length).decode("utf-8") if length else "{}"
        try:
            data = json.loads(body or "{}")
        except json.JSONDecodeError:
            return self._send(400, json.dumps({"error": "Invalid JSON"}))
        from charpipe.studio_routes import handle_post as charpipe_post
        if charpipe_post(self, self.path, data):
            return
        if self.path == "/api/draft/slot":
            slot = (data.get("slot") or "").strip()
            if data.get("clear"):
                delete_draft_slot(slot)
            else:
                save_draft_slot(slot, data.get("name") or "", data.get("data_b64") or "", data.get("url") or "")
            return self._send(200, json.dumps({"ok": True}))
        if self.path == "/api/draft/clear":
            clear_draft()
            return self._send(200, json.dumps({"ok": True}))
        if self.path == "/api/settings":
            cfg = save_config(data)
            return self._send(200, json.dumps(cfg))
        if self.path == "/api/settings/reset":
            cfg = reset_saved_settings()
            return self._send(200, json.dumps(cfg))
        if self.path == "/api/models":
            cfg = load_config()
            api_key = (data.get("api_key") or cfg.get("api_key") or "").strip()
            host = (data.get("host") or cfg.get("host") or "https://tokenhub-intl.tencentcloudmaas.com").rstrip("/")
            return self._send(200, json.dumps(fetch_tokenhub_3d_models(host, api_key)))
        if self.path == "/api/open-dir":
            d = os.path.expanduser(data.get("out_dir") or DEFAULT_OUT_DIR)
            os.makedirs(d, exist_ok=True)
            if sys.platform == "darwin":
                subprocess.Popen(["open", d])
            return self._send(200, json.dumps({"ok": True}))
        if self.path == "/api/restart":
            self._send(200, json.dumps({"ok": True}))
            def _reexec():
                time.sleep(0.3)
                try:
                    if SERVER_REF:
                        SERVER_REF.server_close()
                except Exception:
                    pass
                os.execv(sys.executable, [sys.executable, os.path.abspath(__file__), "--no-open"])
            threading.Thread(target=_reexec, daemon=True).start()
            return
        if self.path == "/api/submit":
            lid = uuid.uuid4().hex[:10]
            update_job(lid, status="starting", job_name=data.get("job_name") or "character", message="Starting...")
            threading.Thread(target=run_submit_job, args=(lid, data), daemon=True).start()
            return self._send(200, json.dumps({"local_id": lid}))
        if self.path == "/api/resume":
            tid = (data.get("task_id") or "").strip()
            if not tid:
                return self._send(400, json.dumps({"error": "Paste a Task ID first."}))
            lid = (data.get("local_id") or "").strip() or uuid.uuid4().hex[:10]
            api_key = (data.get("api_key") or load_config().get("api_key") or "").strip()
            host = (data.get("host") or load_config().get("host") or "https://tokenhub-intl.tencentcloudmaas.com").rstrip("/")
            out_dir = data.get("out_dir") or load_config().get("out_dir") or DEFAULT_OUT_DIR
            job_name = data.get("job_name") or "character"
            model = (data.get("model") or (JOBS.get(lid) or {}).get("model") or load_config().get("settings", {}).get("model") or "hy-3d-3.6").strip()
            threading.Thread(target=run_resume_job, args=(lid, tid, api_key, host, out_dir, job_name, model), daemon=True).start()
            return self._send(200, json.dumps({"local_id": lid}))
        self._send(404, json.dumps({"error": "Not found"}))


if __name__ == "__main__":
    load_jobs()
    SERVER_REF = ReusableThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}"
    print(f"Hunyuan 3D 3.6 Local Studio running at {url}")
    print("Press Ctrl+C to stop.")
    if "--no-open" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        SERVER_REF.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
