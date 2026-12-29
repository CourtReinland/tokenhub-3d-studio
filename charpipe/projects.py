"""Character project folders: sources, turnaround, puppet, 3D outputs, QA.

Never stores API keys. Reference models stay as local paths in project.json.
"""

from __future__ import annotations

import json
import os
import shutil
import time
import uuid

PROJECTS_ROOT_ENV = "CHARPIPE_PROJECTS"
DEFAULT_ROOT = os.path.join(os.path.expanduser("~"), ".hy3d_projects")

SLOTS = ("front", "back", "left", "right", "three_quarter")


def projects_root() -> str:
    return os.path.abspath(os.path.expanduser(os.environ.get(PROJECTS_ROOT_ENV) or DEFAULT_ROOT))


def _safe_slug(name: str) -> str:
    s = "".join(c if c.isalnum() or c in "-_" else "_" for c in (name or "character").strip())[:64]
    return s or "character"


def new_project(name: str, root=None) -> dict:
    root = os.path.abspath(os.path.expanduser(root or projects_root()))
    os.makedirs(root, exist_ok=True)
    slug = _safe_slug(name)
    path = os.path.join(root, slug)
    if os.path.exists(path):
        path = os.path.join(root, f"{slug}-{uuid.uuid4().hex[:6]}")
    for sub in ("sources", "turnaround", "puppet", "outputs", "stages", "qa"):
        os.makedirs(os.path.join(path, sub), exist_ok=True)
    meta = {
        "id": os.path.basename(path),
        "name": name,
        "created_ts": time.time(),
        "updated_ts": time.time(),
        "sources": {},
        "turnaround": {},
        "puppet": {},
        "outputs": {},
        "reference_model": "",
        "bone_map": {},
        "pipeline": {"stages": {}, "spent_credits": 0, "credit_cap": 0, "paid_retries": 0},
        "notes": "",
    }
    _write(path, meta)
    meta["path"] = path
    return meta


def load_project(path) -> dict:
    path = os.path.abspath(os.path.expanduser(path))
    meta_path = os.path.join(path, "project.json") if not path.endswith("project.json") else path
    folder = os.path.dirname(meta_path) if meta_path.endswith("project.json") else path
    with open(os.path.join(folder, "project.json"), encoding="utf-8") as f:
        meta = json.load(f)
    meta["path"] = folder
    return meta


def _write(folder, meta):
    folder = meta.get("path") or folder
    payload = {k: v for k, v in meta.items() if k != "path"}
    payload["updated_ts"] = time.time()
    dest = os.path.join(folder, "project.json")
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    os.replace(tmp, dest)


def save_project(meta):
    _write(meta["path"], meta)
    return meta


def list_projects(root=None):
    root = os.path.abspath(os.path.expanduser(root or projects_root()))
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name, "project.json")
        if os.path.isfile(p):
            try:
                out.append(load_project(os.path.dirname(p)))
            except Exception:
                pass
    return out


def add_image(meta, kind, slot, src_path):
    """kind: sources | turnaround. Copies into the project (local only)."""
    if kind not in ("sources", "turnaround"):
        raise ValueError("kind must be sources or turnaround")
    src_path = os.path.abspath(os.path.expanduser(src_path))
    ext = os.path.splitext(src_path)[1].lower() or ".png"
    dest = os.path.join(meta["path"], kind, f"{slot}{ext}")
    shutil.copy2(src_path, dest)
    meta.setdefault(kind, {})[slot] = {"path": dest, "name": os.path.basename(src_path)}
    save_project(meta)
    return dest


def set_reference_model(meta, path):
    """Store a local path only. Never copies the reference into the project (keeps derivatives local too)."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    meta["reference_model"] = path
    save_project(meta)
    return path


def record_output(meta, kind, path, extra=None):
    rec = {"path": os.path.abspath(path), "ts": time.time()}
    if extra:
        rec.update(extra)
    meta.setdefault("outputs", {})[kind] = rec
    save_project(meta)
    return rec


def likeness_pairs(meta) -> dict:
    """Paths for side-by-side: puppet/source front vs latest 3D sheet/render."""
    sources = meta.get("sources") or {}
    turn = meta.get("turnaround") or {}
    puppet = meta.get("puppet") or {}
    outputs = meta.get("outputs") or {}
    front = (
        (puppet.get("preview") or {}).get("path")
        or (puppet.get("front") or {}).get("path")
        or (turn.get("front") or {}).get("path")
        or (sources.get("front") or {}).get("path")
    )
    sheet = (outputs.get("qa_sheet") or {}).get("path")
    model = (outputs.get("glb") or {}).get("path") or (outputs.get("repaired") or {}).get("path")
    return {"front_2d": front, "sheet": sheet, "model_3d": model, "puppet_manifest": (puppet.get("manifest") or {}).get("path")}
