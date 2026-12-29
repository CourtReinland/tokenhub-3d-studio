"""Angelo adapters — call an *installed* official binary, never vendored source.

Documented public interfaces (Angelo 4.0.1, https://angelo.studio/docs):

Angelo Lite (preferred for this pipeline; zero Blender / GPU / LLM):
  angelo-lite version
  angelo-lite inspect <file>
  angelo-lite check <file> --profile unreal --rig humanoid
  angelo-lite fix <in> <out> --origin base --height 1.75
  angelo-lite optimize <in> <out> --ratio 0.5
  angelo-lite shot <file> --view sheet --out sheet.png
  angelo-lite mcp

Official Lite downloads (not GitHub Releases — that repo has none):
  https://downloads.angelo.studio/lite/4.0.1/Angelo-4.0.1-lite-linux-x64.tar.xz
  https://downloads.angelo.studio/lite/4.0.1/Angelo-4.0.1-lite-macos-arm64.zip
  https://downloads.angelo.studio/lite/4.0.1/Angelo-4.0.1-lite-windows-x64.zip

Full Desktop / Headless (`angelo --file path.blend status|tools|call|batch`)
is detected but not invoked here unless CHARPIPE_ANGELO is set; those
commands were not live-verified on the Linux CI VM (no Desktop/Server install).

Agent features (`angelo_send`, in-app chat) need the user's own LLM key
(ChatGPT / Claude / local). This adapter never spends that money.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tarfile
import zipfile

from .base import Tool, ToolSpec, strip_secret_env

LITE_VERSION = "4.0.1"
LITE_SHA256 = {
    "linux-x64": "7ff2084d1ab169bd09bb8c8832fc9ff01999835c2736adbadef93ef8647e59ac",
}
LITE_URL = {
    "linux-x64": f"https://downloads.angelo.studio/lite/{LITE_VERSION}/Angelo-{LITE_VERSION}-lite-linux-x64.tar.xz",
    "macos-arm64": f"https://downloads.angelo.studio/lite/{LITE_VERSION}/Angelo-{LITE_VERSION}-lite-macos-arm64.zip",
    "windows-x64": f"https://downloads.angelo.studio/lite/{LITE_VERSION}/Angelo-{LITE_VERSION}-lite-windows-x64.zip",
}
INSTALL_DIR = os.path.join(os.path.expanduser("~"), ".local", "opt", "angelo-lite")


def _platform_key() -> str:
    sysname = platform.system().lower()
    mach = platform.machine().lower()
    if sysname == "linux" and mach in ("x86_64", "amd64"):
        return "linux-x64"
    if sysname == "darwin" and mach in ("arm64", "aarch64"):
        return "macos-arm64"
    if sysname == "windows" and mach in ("amd64", "x86_64"):
        return "windows-x64"
    return f"{sysname}-{mach}"


def find_angelo_lite() -> str:
    env = os.environ.get("CHARPIPE_ANGELO_LITE") or ""
    if env and os.path.isfile(env) and os.access(env, os.X_OK):
        return env
    which = shutil.which("angelo-lite")
    if which:
        return which
    local = os.path.join(INSTALL_DIR, "angelo-lite")
    if os.path.isfile(local) and os.access(local, os.X_OK):
        return local
    win = os.path.join(INSTALL_DIR, "angelo-lite.exe")
    if os.path.isfile(win):
        return win
    home = os.path.expanduser("~")
    try:
        for name in os.listdir(home):
            if "lite" in name.lower() and "angelo" in name.lower():
                cand = os.path.join(home, name, "angelo-lite")
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    return cand
    except OSError:
        pass
    return ""


def find_angelo_desktop() -> str:
    env = os.environ.get("CHARPIPE_ANGELO") or ""
    if env and os.path.isfile(env):
        return env
    mac = "/Applications/Angelo.app/Contents/MacOS/Angelo"
    if os.path.isfile(mac):
        return mac
    which = shutil.which("angelo")
    return which or ""


def find_angelo_server() -> str:
    return (os.environ.get("CHARPIPE_ANGELO_SERVER") or "").rstrip("/")


def _lite_env(bin_path: str) -> dict:
    env = strip_secret_env(dict(os.environ))
    lib = os.path.join(os.path.dirname(os.path.abspath(bin_path)), "lib")
    if os.path.isdir(lib):
        env["LD_LIBRARY_PATH"] = lib + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        env["DYLD_LIBRARY_PATH"] = lib + os.pathsep + env.get("DYLD_LIBRARY_PATH", "")
    return env


def run_lite(args, *, timeout=60) -> dict:
    bin_path = find_angelo_lite()
    if not bin_path:
        return {"ok": False, "status": "not_run", "reason": "angelo-lite not installed"}
    try:
        r = subprocess.run(
            [bin_path, *args],
            capture_output=True,
            timeout=timeout,
            env=_lite_env(bin_path),
        )
    except Exception as e:
        return {"ok": False, "status": "not_run", "reason": str(e), "cmd": args}
    raw = (r.stdout or b"").decode("utf-8", "replace")
    err = (r.stderr or b"").decode("utf-8", "replace")
    parsed = None
    try:
        parsed = json.loads(raw) if raw.strip().startswith("{") or raw.strip().startswith("[") else None
    except json.JSONDecodeError:
        parsed = None
    # Documented: 0 clean, 1 IO, 2 asset issues, 80 bad args
    return {
        "ok": r.returncode in (0, 2),
        "returncode": r.returncode,
        "status": "PASS" if r.returncode == 0 else ("FAIL" if r.returncode == 2 else "not_run"),
        "json": parsed,
        "stdout": raw[-4000:],
        "stderr": err[-1000:],
        "cmd": ["angelo-lite", *args],
        "binary": bin_path,
    }


def lite_version() -> dict:
    rec = run_lite(["version"], timeout=10)
    if rec.get("json"):
        rec["version"] = rec["json"].get("version")
        rec["name"] = rec["json"].get("name")
    return rec


class AngeloLiteBase(Tool):
    def available(self) -> dict:
        path = find_angelo_lite()
        if not path:
            return {
                "available": False,
                "reason": (
                    "angelo-lite not found. Opt-in: python3 charpipe_cli.py tools install-angelo "
                    "or set CHARPIPE_ANGELO_LITE. Installs outside this repo."
                ),
            }
        ver = lite_version()
        return {
            "available": bool(ver.get("ok")),
            "path": path,
            "version": ver.get("version") or ver.get("stdout", "")[:80],
            "verified_live": True,
        }


class AngeloLiteInspect(AngeloLiteBase):
    spec = ToolSpec(
        id="angelo.lite.inspect",
        title="Angelo Lite inspect",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-2.0-or-later (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["glb_inventory", "rig_joint_count"],
        inputs=["glb"],
        outputs=["inspect_json"],
        notes="Live-verified: angelo-lite inspect <glb>",
    )

    def run(self, inputs, ctx):
        glb = inputs.get("glb") or ""
        if not glb or not os.path.isfile(glb):
            return {"ok": False, "status": "not_run", "reason": "missing glb"}
        return run_lite(["inspect", os.path.abspath(glb)])


class AngeloLiteCheck(AngeloLiteBase):
    spec = ToolSpec(
        id="angelo.lite.check",
        title="Angelo Lite engine/rig check",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-2.0-or-later (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["unreal_budget", "humanoid_rig_gate", "grounding"],
        inputs=["glb"],
        outputs=["check_json"],
        notes="Live-verified: angelo-lite check <glb> --profile unreal --rig humanoid",
    )

    def run(self, inputs, ctx):
        glb = inputs.get("glb") or ""
        if not glb or not os.path.isfile(glb):
            return {"ok": False, "status": "not_run", "reason": "missing glb"}
        profile = (inputs.get("profile") or ctx.get("profile") or "unreal")
        args = ["check", os.path.abspath(glb), "--profile", str(profile), "--rig", "humanoid"]
        rec = run_lite(args)
        rec["check_name"] = "angelo_lite_check"
        return rec


class AngeloLiteFix(AngeloLiteBase):
    spec = ToolSpec(
        id="angelo.lite.fix",
        title="Angelo Lite origin/height normalize",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-2.0-or-later (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["origin_base", "height_normalize"],
        inputs=["glb"],
        outputs=["glb"],
        notes="Live-verified: angelo-lite fix in.glb out.glb --origin base --height 1.75",
    )

    def run(self, inputs, ctx):
        glb = inputs.get("glb") or ""
        if not glb or not os.path.isfile(glb):
            return {"ok": False, "status": "not_run", "reason": "missing glb"}
        out = inputs.get("out") or os.path.join(ctx.get("out_dir") or os.path.dirname(glb), "angelo_fixed.glb")
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        rec = run_lite(["fix", os.path.abspath(glb), os.path.abspath(out), "--origin", "base", "--height", "1.75"])
        rec["glb"] = out if rec.get("ok") and os.path.isfile(out) else None
        return rec


class AngeloLiteOptimize(AngeloLiteBase):
    spec = ToolSpec(
        id="angelo.lite.optimize",
        title="Angelo Lite LOD optimize",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-2.0-or-later (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["meshoptimizer_lod"],
        inputs=["glb"],
        outputs=["glb"],
        notes="Live-verified: angelo-lite optimize in.glb out.glb --ratio 0.5",
    )

    def run(self, inputs, ctx):
        glb = inputs.get("glb") or ""
        if not glb or not os.path.isfile(glb):
            return {"ok": False, "status": "not_run", "reason": "missing glb"}
        out = inputs.get("out") or os.path.join(ctx.get("out_dir") or os.path.dirname(glb), "angelo_lod.glb")
        ratio = str(inputs.get("ratio") or "0.5")
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        rec = run_lite(["optimize", os.path.abspath(glb), os.path.abspath(out), "--ratio", ratio])
        rec["glb"] = out if rec.get("ok") and os.path.isfile(out) else None
        return rec


class AngeloLiteShot(AngeloLiteBase):
    spec = ToolSpec(
        id="angelo.lite.shot",
        title="Angelo Lite contact sheet",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-2.0-or-later (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["cpu_contact_sheet"],
        inputs=["glb"],
        outputs=["png"],
        notes="Live-verified: angelo-lite shot <glb> --view sheet --size 256x256 --out sheet.png",
    )

    def run(self, inputs, ctx):
        glb = inputs.get("glb") or ""
        if not glb or not os.path.isfile(glb):
            return {"ok": False, "status": "not_run", "reason": "missing glb"}
        out = inputs.get("out") or os.path.join(ctx.get("out_dir") or os.path.dirname(glb), "angelo_sheet.png")
        os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
        rec = run_lite(["shot", os.path.abspath(glb), "--view", "sheet", "--size", "256x256", "--out", os.path.abspath(out)])
        rec["png"] = out if rec.get("ok") and os.path.isfile(out) else None
        return rec


class AngeloDesktopFile(Tool):
    spec = ToolSpec(
        id="angelo.desktop.file",
        title="Angelo Desktop --file (untested on Linux CI)",
        maker="Hyperbond Studio (Angelo)",
        license_note="GPL-3.0-like Blender fork (official binary; source not vendored)",
        where="local",
        cost="none",
        capabilities=["blend_headless_inspect"],
        inputs=["blend"],
        outputs=["json"],
        notes=(
            "Documented: angelo --file path.blend status|tools|call|batch. "
            "Not live-verified here (no Desktop build on this VM). Agent chat needs your LLM key."
        ),
    )

    def available(self) -> dict:
        path = find_angelo_desktop()
        if not path:
            return {
                "available": False,
                "reason": "Angelo Desktop not found. Install from https://angelo.studio/download and set CHARPIPE_ANGELO.",
                "verified_live": False,
            }
        return {"available": True, "path": path, "verified_live": False, "note": "CLI wired from docs only"}

    def run(self, inputs, ctx):
        path = find_angelo_desktop()
        blend = inputs.get("blend") or inputs.get("glb") or ""
        if not path:
            return {"ok": False, "status": "not_run", "reason": "Angelo Desktop not installed"}
        if not blend:
            return {"ok": False, "status": "not_run", "reason": "need --file path.blend"}
        # Documented only — do not invent flags. `--file <blend> status` is in the docs.
        try:
            r = subprocess.run(
                [path, "--file", os.path.abspath(blend), "status"],
                capture_output=True, timeout=60, env=strip_secret_env(dict(os.environ)),
            )
        except Exception as e:
            return {"ok": False, "status": "not_run", "reason": str(e), "verified_live": False}
        return {
            "ok": r.returncode == 0,
            "status": "PASS" if r.returncode == 0 else "FAIL",
            "returncode": r.returncode,
            "stdout": (r.stdout or b"").decode("utf-8", "replace")[-4000:],
            "stderr": (r.stderr or b"").decode("utf-8", "replace")[-1000:],
            "verified_live": False,
            "cmd": ["angelo", "--file", blend, "status"],
        }


class AngeloServerHint(Tool):
    spec = ToolSpec(
        id="angelo.server",
        title="Angelo Headless Server (opt-in remote)",
        maker="Hyperbond Studio (Angelo)",
        license_note="Official server packages; not vendored",
        where="remote",
        cost="llm",
        capabilities=["batch_rig_export", "remote_mcp"],
        inputs=["blend"],
        outputs=["job"],
        remote_opt_in=True,
        notes=(
            "Documented: angelo-server --port 8420, POST /v1/batch-rig-export, MCP angelo_server_submit_job. "
            "Set CHARPIPE_ANGELO_SERVER + CHARPIPE_ALLOW_REMOTE=1. Reference models are never sent. "
            "Linux CPU package is ~420MB; not downloaded here. Agent jobs need your LLM key — we do not spend it."
        ),
    )

    def available(self) -> dict:
        url = find_angelo_server()
        if not url:
            return {"available": False, "reason": "CHARPIPE_ANGELO_SERVER unset", "verified_live": False}
        return {"available": True, "endpoint": url, "verified_live": False, "remote_opt_in": True}

    def run(self, inputs, ctx):
        from .base import refuse_remote_reference
        reason = refuse_remote_reference(inputs, ctx)
        if reason:
            return {"ok": False, "status": "not_run", "reason": reason}
        return {
            "ok": False,
            "status": "not_run",
            "reason": "angelo-server HTTP is documented but not live-verified on this VM; refusing to invent a request body.",
        }


def install_lite(*, dest=None, timeout=120) -> dict:
    """Download the official Lite tarball outside this repo. Opt-in only."""
    key = _platform_key()
    url = LITE_URL.get(key)
    if not url:
        return {"ok": False, "reason": f"No official Lite build URL for {key}. See https://angelo.studio/download"}
    dest = os.path.abspath(dest or INSTALL_DIR)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    import hashlib
    import tempfile
    import urllib.request

    tmpdir = tempfile.mkdtemp(prefix="angelo-lite-")
    fname = os.path.basename(url)
    archive = os.path.join(tmpdir, fname)
    try:
        urllib.request.urlretrieve(url, archive)
    except Exception as e:
        return {"ok": False, "reason": f"download failed: {e}", "url": url}
    digest = hashlib.sha256(open(archive, "rb").read()).hexdigest()
    expect = LITE_SHA256.get(key)
    if expect and digest != expect:
        return {"ok": False, "reason": f"SHA256 mismatch: got {digest}, expected {expect}", "url": url}
    if fname.endswith(".tar.xz") or fname.endswith(".tar.gz"):
        with tarfile.open(archive) as tf:
            tf.extractall(tmpdir)
    elif fname.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(tmpdir)
    else:
        return {"ok": False, "reason": f"unknown archive {fname}"}
    extracted = None
    for root, dirs, files in os.walk(tmpdir):
        for fn in files:
            if fn in ("angelo-lite", "angelo-lite.exe"):
                extracted = os.path.join(root, fn)
                extract_root = root
                break
        if extracted:
            break
    if not extracted:
        return {"ok": False, "reason": "archive had no angelo-lite binary"}
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    shutil.copytree(extract_root, dest)
    bin_path = os.path.join(dest, os.path.basename(extracted))
    os.chmod(bin_path, 0o755)
    ver = lite_version() if find_angelo_lite() else {}
    return {
        "ok": True,
        "path": bin_path,
        "sha256": digest,
        "url": url,
        "version": ver.get("version"),
        "note": "Installed outside the git repo. Not vendored.",
    }


TOOLS = [
    AngeloLiteInspect(),
    AngeloLiteCheck(),
    AngeloLiteFix(),
    AngeloLiteOptimize(),
    AngeloLiteShot(),
    AngeloDesktopFile(),
    AngeloServerHint(),
]
