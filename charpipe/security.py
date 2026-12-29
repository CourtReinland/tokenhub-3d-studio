"""Localhost-only HTTP hardening: Host header, DNS-rebinding, mutating POST origin."""

from __future__ import annotations

import hmac
import os


def allowed_hosts(port: int):
    return {
        "127.0.0.1",
        "localhost",
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "[::1]",
        f"[::1]:{port}",
    }


def host_allowed(host_header: str, port: int) -> bool:
    host = (host_header or "").strip().lower()
    if not host:
        return False
    return host in allowed_hosts(port)


def origin_allowed(origin: str, referer: str, port: int) -> bool:
    allowed = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        f"http://[::1]:{port}",
    }
    if origin:
        return origin.rstrip("/") in allowed
    if referer:
        return any(referer.startswith(a + "/") or referer.rstrip("/") == a for a in allowed)
    # No Origin/Referer: CLI (curl, agents). Host check still applies.
    return True


def safe_join(root, *parts):
    root = os.path.abspath(root)
    path = os.path.abspath(os.path.join(root, *parts))
    if path != root and not path.startswith(root + os.sep):
        raise ValueError("path escapes root")
    return path


def local_model_path_ok(path: str) -> bool:
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        return False
    ext = os.path.splitext(path)[1].lower()
    return ext in {".glb", ".gltf", ".fbx", ".obj", ".blend", ".png", ".jpg", ".jpeg", ".webp", ".json", ".mp4"}


def new_csrf_token() -> str:
    return os.urandom(16).hex()


def csrf_ok(expected: str, provided: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)
