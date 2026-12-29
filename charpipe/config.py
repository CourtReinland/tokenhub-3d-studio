"""Studio config + cache paths. Stdlib only; never logs the API key."""

from __future__ import annotations

import json
import os


STUDIO_CONFIG = os.path.join(os.path.expanduser("~"), ".hy3d_studio.json")
CACHE_ROOT = os.path.join(os.path.expanduser("~"), ".hy3d_qa")


def cache_dir(*parts) -> str:
    root = os.environ.get("CHARPIPE_CACHE_DIR") or CACHE_ROOT
    path = os.path.join(root, *parts) if parts else root
    os.makedirs(path, exist_ok=True)
    return path


def studio_api_key() -> str:
    """TOKENHUB_API_KEY, else the key saved by the studio UI (0600 JSON)."""
    env = (os.environ.get("TOKENHUB_API_KEY") or "").strip()
    if env:
        return env
    path = STUDIO_CONFIG
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return str(data.get("api_key") or "").strip()
    except Exception:
        return ""


def studio_host() -> str:
    env = (os.environ.get("TOKENHUB_HOST") or "").strip()
    if env:
        return env
    try:
        if os.path.isfile(STUDIO_CONFIG):
            with open(STUDIO_CONFIG, encoding="utf-8") as f:
                data = json.load(f)
            return str(data.get("host") or "").strip()
    except Exception:
        pass
    return "https://tokenhub-intl.tencentcloudmaas.com"
