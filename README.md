# TokenHub 3D Local Studio

A zero-dependency Python 3 local web UI for generating and downloading 3D models via **Tencent Cloud TokenHub** (`hy-3d-3.6`, `hy-3d-3.1`, `hy-3d-3.0`, `hy-3d-express`, `tripo-3d-3.1`, `tripo-3d-p2`, `tripo-3d-p1`, plus live discovery of activated 3D models via `GET /v1/models`).

## Features

- **Zero external dependencies** — runs on standard library Python 3 (`http.server` + `urllib`).
- **1–4 view drop zones** — Front (required) + Back / Left / Right (optional), with automatic in-browser WebP-to-PNG conversion.
- **Multi-host temp image upload fallback** — `pomf.lain.la` → `uguu.se` → `litterbox.catbox.moe` → `catbox.moe`, with `HEAD` verification that every link serves a real `image/*`.
- **Persistent local draft cache** — dropped images and uploaded HTTPS links are cached in `~/.hy3d_draft/` across errors, reloads, and restarts, and auto-clear once a model downloads.
- **Auto-cached model & settings** — your last model and settings persist in `~/.hy3d_studio.json` until changed or reset.
- **Job history & one-click Resume / Re-download** — every TokenHub Task ID and model is saved in `~/.hy3d_jobs.json`, with a manual Task ID resume box so you never lose a paid run.
- **In-app Restart Server button** — reloads `hy3d_studio.py` cleanly in place.

## Quick Start

```bash
python3 hy3d_studio.py
```

This starts the local server at `http://127.0.0.1:8765` and opens it in your browser.

Optional environment variables:
- `TOKENHUB_API_KEY` — pre-fills your TokenHub Bearer API key (otherwise paste it in the UI; saved locally to `~/.hy3d_studio.json` with `0600` permissions).
- `HY3D_PORT` — change the local port (default `8765`).

## Local Files

- `~/.hy3d_studio.json` — API key, region host, save folder, and cached model settings (never commit this file).
- `~/.hy3d_jobs.json` — recent job history and Task IDs.
- `~/.hy3d_draft/` — temporary local draft images (auto-cleared on successful download).
- `~/Downloads/hy3d-models/` — default output folder for downloaded `.glb` / `.zip` models.

## Outboard Closed-Loop Rig & Motion QA (`qa/`)

The `qa/` module offloads 3D pose-reference generation, multi-frame motion video capture, and hard geometric invariant checking completely outside an agent's context window:

- **`qa/tencent_pose_ref.py`** — Submits a target pose image to Tencent Cloud TokenHub (`hy-3d-express`, `hy-3d-3.6-flash`, `hy-3d-3.6`, or `tripo-3d-3.1`) without mutating your saved `~/.hy3d_studio.json` studio preferences, downloads the `.glb` or `.zip` (`.obj` + `.mtl` + textures), and renders a studio front-3/4 preview PNG + 3D bounds JSON in headless Blender.
- **`qa/capture_motion_video.py`** — Zero-dependency headless Chrome DevTools Protocol (CDP) recorder (`2x` Retina) + `ffmpeg` encoder that steps `window.__AMELIE_QA__.setState()` deterministically across a full motion cycle and exports:
  - `<preset>_full.mp4`
  - `<preset>_wrists_hands_closeup.mp4`
  - `<preset>_face_mouth_closeup.mp4`
  - `<preset>_filmstrip_6frame.png` & `<preset>_wrists_6frame.png`
  - `telemetry_frames.json` (per-frame 3D joint positions, bowl-rim palm distance, mouth morph weights, and noodle length)
- **`qa/loop_verify.py`** — Runs the end-to-end closed-loop check (optional Tencent 3D pose-reference generation + headless video capture + hard geometric assertions on knee/table clearance, bowl-rim hand contact, mouth bite envelope, and noodle continuity + side-by-side render vs. the Tencent 3D pose reference), emitting `qa_report.json` and exiting `0` (PASS) or `1` (FAIL).

Example:

```bash
python3 qa/loop_verify.py \
  --url http://127.0.0.1:53000/tube3d \
  --outfit indoor --preset eat_ramen --ramen \
  --duration 4.2 --fps 10 \
  --out-dir ./qa_out \
  --tencent-pose-image /path/to/pose_reference.jpg \
  --tencent-model hy-3d-express
```
