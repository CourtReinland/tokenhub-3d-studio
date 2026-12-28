#!/usr/bin/env python3
"""TokenHub 3D Studio — Outboard Motion Video & Wrist/Hand/Mouth Close-Up Recorder.

Drives headless Google Chrome over Chrome DevTools Protocol (CDP) against /tube3d,
steps window.__AMELIE_QA__.setState() deterministically across a full motion cycle,
collects exact 3D joint telemetry on every frame, and uses ffmpeg to produce:
  - full_motion.mp4          (full-body animation loop)
  - wrists_hands_closeup.mp4 (zoomed close-up video of BOTH wrists, hands, chopsticks & bowl)
  - face_mouth_closeup.mp4   (zoomed close-up video of face, open mouth & chopsticks)
  - filmstrip_6frame.png     (6-phase timeline sheet across the full loop)
  - telemetry_frames.json    (per-frame 3D joint positions, mouth morphs, noodle length)
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request

CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FFMPEG_BIN = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"


class MinimalCDPWebSocket:
    """Zero-dependency RFC-6455 WebSocket client for local Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 30.0) -> None:
        assert ws_url.startswith("ws://")
        rest = ws_url[len("ws://"):]
        hostport, path = rest.split("/", 1)
        host, port_s = hostport.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {hostport}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake failed")
            buf += chunk
        self._extra = buf.split(b"\r\n\r\n", 1)[1]
        self._msg_id = 0

    def _recv_exact(self, n: int) -> bytes:
        out = bytearray()
        if self._extra:
            take = min(n, len(self._extra))
            out.extend(self._extra[:take])
            self._extra = self._extra[take:]
        while len(out) < n:
            chunk = self.sock.recv(n - len(out))
            if not chunk:
                raise RuntimeError("CDP socket closed")
            out.extend(chunk)
        return bytes(out)

    def send_text(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        ln = len(payload)
        if ln < 126:
            header.append(0x80 | ln)
        elif ln < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", ln))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", ln))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def recv_text(self) -> str:
        chunks = bytearray()
        while True:
            hdr = self._recv_exact(2)
            fin = (hdr[0] & 0x80) != 0
            opcode = hdr[0] & 0x0F
            masked = (hdr[1] & 0x80) != 0
            ln = hdr[1] & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._recv_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            data = self._recv_exact(ln)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 8:
                raise RuntimeError("CDP closed")
            if opcode in (9, 10):  # ping / pong
                continue
            chunks.extend(data)
            if fin:
                return chunks.decode("utf-8", errors="replace")

    def call(self, method: str, params: dict | None = None) -> dict:
        self._msg_id += 1
        mid = self._msg_id
        self.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.recv_text())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} error: {msg['error']}")
                return msg.get("result") or {}

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def _pick_free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def capture_motion_sequence(
    base_url: str,
    outfit: str,
    preset: str,
    ramen: bool,
    duration: float,
    fps: int,
    out_dir: pathlib.Path,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = out_dir / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("frame_*.png"):
        old.unlink()

    cdp_port = _pick_free_port()
    user_data = tempfile.mkdtemp(prefix="qa_chrome_")
    target_url = (
        f"{base_url.rstrip('/')}?qa_outfit={outfit}&qa_preset={preset}"
        f"&qa_ramen={'1' if ramen else '0'}&qa_t=0"
    )
    chrome_cmd = [
        CHROME_BIN,
        "--headless=new",
        f"--remote-debugging-port={cdp_port}",
        f"--user-data-dir={user_data}",
        "--window-size=1280,720",
        "--use-gl=angle",
        "--use-angle=metal",
        "--enable-webgl",
        "--ignore-gpu-blocklist",
        "--no-first-run",
        "--no-default-browser-check",
        target_url,
    ]
    proc = subprocess.Popen(chrome_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ws = None
    telemetry = []
    try:
        # Wait for Chrome DevTools target list
        ws_url = None
        for _ in range(40):
            try:
                raw = urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=2).read()
                targets = json.loads(raw.decode("utf-8"))
                page_t = next((t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
                if page_t:
                    ws_url = page_t["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.25)
        if not ws_url:
            raise RuntimeError("Could not connect to headless Chrome CDP")

        ws = MinimalCDPWebSocket(ws_url, timeout=30.0)
        ws.call("Page.enable")
        ws.call("Runtime.enable")
        ws.call("Emulation.setDeviceMetricsOverride", {
            "width": 1280, "height": 720, "deviceScaleFactor": 2, "mobile": False
        })

        # Wait until Amelie_Layered_Rigged.glb (51 bones) and motion clip are ready
        ready = False
        for _ in range(80):
            ev = ws.call("Runtime.evaluate", {
                "expression": "window.__AMELIE_QA__ ? JSON.stringify(window.__AMELIE_QA__.snapshot()) : '{}'",
                "returnByValue": True,
            })
            val = json.loads((ev.get("result") or {}).get("value") or "{}")
            if val.get("ready"):
                ready = True
                break
            time.sleep(0.25)
        if not ready:
            raise RuntimeError("Timed out waiting for Amelie 3D stage to become ready")

        # Hide HUD pills & chat bar cleanly? Keep statsBox visible in full_motion, clean crop in closeups!
        n_frames = max(6, int(round(duration * fps)))
        for idx in range(n_frames):
            t = round((idx / max(1, n_frames - 1)) * duration, 3)
            # Step state & wait 2 animation frames for WebGL render + morph smoothing
            expr = (
                f"(async () => {{"
                f"  await window.__AMELIE_QA__.setState({{outfit:{outfit!r}, preset:{preset!r}, ramen:{'true' if ramen else 'false'}, t:{t}}});"
                f"  for (let k=0; k<4; k++) await new Promise(r => requestAnimationFrame(r));"
                f"  return JSON.stringify(window.__AMELIE_QA__.snapshot());"
                f"}})()"
            )
            ev = ws.call("Runtime.evaluate", {"expression": expr, "awaitPromise": True, "returnByValue": True})
            snap = json.loads((ev.get("result") or {}).get("value") or "{}")
            snap["frame_idx"] = idx
            telemetry.append(snap)

            shot = ws.call("Page.captureScreenshot", {"format": "png"})
            png_bytes = base64.b64decode(shot["data"])
            (frames_dir / f"frame_{idx:04d}.png").write_bytes(png_bytes)

    finally:
        if ws:
            ws.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    (out_dir / "telemetry_frames.json").write_text(json.dumps(telemetry, indent=2), encoding="utf-8")

    # Encode full_motion.mp4, wrists_hands_closeup.mp4, face_mouth_closeup.mp4, and 6-frame filmstrip via ffmpeg!
    full_mp4 = out_dir / f"{preset}_full.mp4"
    wrists_mp4 = out_dir / f"{preset}_wrists_hands_closeup.mp4"
    face_mp4 = out_dir / f"{preset}_face_mouth_closeup.mp4"
    filmstrip_png = out_dir / f"{preset}_filmstrip_6frame.png"
    wrists_strip_png = out_dir / f"{preset}_wrists_6frame.png"

    pattern = str(frames_dir / "frame_%04d.png")

    def ff(args: list[str]) -> None:
        r = subprocess.run([FFMPEG_BIN, "-y", *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {r.stderr[-300:]}")

    ff(["-framerate", str(fps), "-i", pattern, "-vf", "scale=1280:720", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", str(full_mp4)])
    ff([
        "-framerate", str(fps), "-i", pattern,
        "-vf", "crop=iw*0.38:ih*0.48:iw*0.31:ih*0.22,scale=512:512:force_original_aspect_ratio=decrease,pad=512:512:(ow-iw)/2:(oh-ih)/2:black",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(wrists_mp4),
    ])
    ff([
        "-framerate", str(fps), "-i", pattern,
        "-vf", "crop=iw*0.24:ih*0.34:iw*0.38:ih*0.07,scale=512:512:force_original_aspect_ratio=decrease,pad=512:512:(ow-iw)/2:(oh-ih)/2:black",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", str(face_mp4),
    ])

    # 6 evenly-spaced keyframe filmstrips (full-body + tight wrists/hands/mouth zoom!)
    picks = [int(round(i * (len(telemetry) - 1) / 5)) for i in range(6)]
    inputs = []
    for p_idx in picks:
        inputs.extend(["-i", str(frames_dir / f"frame_{p_idx:04d}.png")])

    fc_full = "".join(f"[{i}:v]crop=iw*0.44:ih*0.92:iw*0.28:ih*0.04,scale=320:-1[v{i}];" for i in range(6)) + \
              "".join(f"[v{i}]" for i in range(6)) + "hstack=inputs=6"
    ff([*inputs, "-filter_complex", fc_full, "-frames:v", "1", "-update", "1", str(filmstrip_png)])

    fc_wrists = "".join(f"[{i}:v]crop=iw*0.34:ih*0.52:iw*0.33:ih*0.10,scale=320:360:force_original_aspect_ratio=decrease,pad=320:360:(ow-iw)/2:(oh-ih)/2:black[v{i}];" for i in range(6)) + \
                "".join(f"[v{i}]" for i in range(6)) + "hstack=inputs=6"
    ff([*inputs, "-filter_complex", fc_wrists, "-frames:v", "1", "-update", "1", str(wrists_strip_png)])

    return {
        "ok": True,
        "frames": len(telemetry),
        "fps": fps,
        "full_mp4": str(full_mp4),
        "wrists_hands_closeup_mp4": str(wrists_mp4),
        "face_mouth_closeup_mp4": str(face_mp4),
        "filmstrip_6frame": str(filmstrip_png),
        "wrists_6frame": str(wrists_strip_png),
        "telemetry_path": str(out_dir / "telemetry_frames.json"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Capture deterministic motion loop videos + wrist/hand/mouth close-ups")
    ap.add_argument("--url", default="http://127.0.0.1:53000/tube3d")
    ap.add_argument("--outfit", default="indoor")
    ap.add_argument("--preset", default="eat_ramen")
    ap.add_argument("--ramen", action="store_true")
    ap.add_argument("--duration", type=float, default=4.2)
    ap.add_argument("--fps", type=int, default=8)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)

    res = capture_motion_sequence(
        args.url, args.outfit, args.preset, args.ramen, args.duration, args.fps, pathlib.Path(args.out_dir)
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
