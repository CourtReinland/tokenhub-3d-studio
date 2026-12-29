"""Optional Blender driver. Secrets never appear on the command line; args go via a JSON file."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

from .paths import blender_bin


SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender", "inspect_repair.py")


def run_blender(job: dict) -> dict:
    b = blender_bin()
    if not b:
        raise RuntimeError("Blender not found. Set CHARPIPE_BLENDER or install Blender.app.")
    if not os.path.isfile(SCRIPT):
        raise RuntimeError(f"Missing Blender script {SCRIPT}")
    fd, args_path = tempfile.mkstemp(prefix="charpipe_blend_", suffix=".json")
    os.close(fd)
    out_path = args_path + ".out.json"
    job = dict(job)
    job["out_json"] = out_path
    with open(args_path, "w", encoding="utf-8") as f:
        json.dump(job, f)
    # Pass only the args file path. No API key, no tokens.
    cmd = [b, "--factory-startup", "-b", "--python", SCRIPT, "--", args_path]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=int(job.get("timeout", 180)))
        if os.path.isfile(out_path):
            with open(out_path, encoding="utf-8") as f:
                result = json.load(f)
        else:
            result = {"ok": False, "error": "Blender produced no out JSON", "returncode": r.returncode}
        result["blender_stderr"] = (r.stderr or "")[-1500:]
        result["blender_bin"] = b
        return result
    finally:
        for p in (args_path, out_path):
            try:
                os.remove(p)
            except OSError:
                pass


def import_to_glb(src_path, dest_path=None) -> str:
    if not dest_path:
        from .config import cache_dir
        dest_path = os.path.join(
            cache_dir("import"),
            os.path.splitext(os.path.basename(src_path))[0] + ".charpipe.glb",
        )
    res = run_blender({"op": "import_glb", "src": src_path, "dest": dest_path})
    if not res.get("ok"):
        raise RuntimeError(res.get("error") or res)
    return res.get("dest") or dest_path
