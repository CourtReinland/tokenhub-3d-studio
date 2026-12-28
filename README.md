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
