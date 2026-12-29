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
    home = os.path.expanduser("~")
    for p in (
        os.path.join(home, ".local/opt/blender/blender"),
        os.path.join(home, ".local/opt/blender-5.3.1-linux-x64/blender"),
        os.path.join(home, ".local/opt/blender-5.3.0-linux-x64/blender"),
        "/usr/bin/blender",
        "/usr/local/bin/blender",
        "/snap/bin/blender",
        os.path.join(home, "blender/blender"),
        "/Applications/Blender.app/Contents/MacOS/Blender",
    ):
        if os.path.isfile(p):
            return p
    return ""


def blender_note() -> str:
    b = blender_bin()
    if b:
        return f"Blender: {b}"
    return (
        "Blender not found. Rendering, anatomical ROM, animation sampling, and "
        "textured lighting need a local Blender 5.x (Workbench/Cycles CPU). "
        "On macOS the owner path is /Applications/Blender.app (5.3); "
        "official Linux builds: https://download.blender.org/release/ — "
        "set CHARPIPE_BLENDER to the blender binary. Topology and weight "
        "checks still run in stdlib Python."
    )
