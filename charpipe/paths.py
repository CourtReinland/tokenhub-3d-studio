"""Discover Blender / ffmpeg without putting secrets on any command line."""

from __future__ import annotations

import os
import shutil


def ffmpeg_bin() -> str:
    env = os.environ.get("CHARPIPE_FFMPEG") or os.environ.get("FFMPEG_BIN")
    if env and os.path.isfile(env):
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(p):
            return p
    return ""


def blender_bin() -> str:
    env = os.environ.get("CHARPIPE_BLENDER") or os.environ.get("BLENDER_BIN")
    if env and os.path.isfile(env):
        return env
    mac = "/Applications/Blender.app/Contents/MacOS/Blender"
    if os.path.isfile(mac):
        return mac
    found = shutil.which("blender")
    if found:
        return found
    for p in (
        "/usr/bin/blender",
        "/usr/local/bin/blender",
        "/snap/bin/blender",
        os.path.expanduser("~/blender/blender"),
    ):
        if os.path.isfile(p):
            return p
    return ""


def blender_note() -> str:
    b = blender_bin()
    if b:
        return f"Blender: {b}"
    return (
        "Blender not found. Self-check uses the built-in software rasterizer. "
        "On macOS the owner path is /Applications/Blender.app (not on PATH); "
        "set CHARPIPE_BLENDER if it lives elsewhere."
    )
