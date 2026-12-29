# TokenHub 3D Local Studio + CharPipe

Zero-dependency Python 3 local web UI for **Tencent Cloud TokenHub** 3D generation, plus a **game-character pipeline** that can check and repair its own output on your machine.

`python3 hy3d_studio.py` still starts the studio with **no pip installs**. Existing `~/.hy3d_studio.json`, `~/.hy3d_jobs.json`, `~/.hy3d_draft/`, and the `qa/` scripts keep working.

## macOS setup (owner environment)

- **Python:** system `python3` (this repo is written for 3.12+; the owner Mac is 3.15.3).
- **Blender (optional, for FBX and EEVEE):** `/Applications/Blender.app` — not on `PATH`. CharPipe looks there, then `CHARPIPE_BLENDER`, then `blender` on PATH.
- **ffmpeg (optional, for turntable/motion mp4):** Homebrew `ffmpeg` at `/opt/homebrew/bin/ffmpeg`, or `ffmpeg` on PATH / `CHARPIPE_FFMPEG`.
- **TokenHub:** international host `https://tokenhub-intl.tencentcloudmaas.com`. Paste the key in the UI (saved `0600` in `~/.hy3d_studio.json`) or set `TOKENHUB_API_KEY`.

```bash
python3 hy3d_studio.py
# http://127.0.0.1:8765  — bound to localhost only
```

Optional: `HY3D_PORT` (default `8765`).

This Linux CI image has Python 3.12 and ffmpeg, **not** Blender 5.3. Self-check tests use a built-in software rasterizer. Blender 5.3 APIs that differ from 4.x are avoided in `charpipe/blender/inspect_repair.py` (EEVEE then EEVEE_NEXT).

## What v1 actually does

### 1. Local self-check & repair (zero credits)

Works on an existing **GLB** with no API key. FBX/OBJ need Blender to import.

Measures:

- likeness vs optional reference PNGs (silhouette IoU)
- shape: tube-like limbs (thickness / bone length), mesh topology
- rigged ROM: elbow/knee 90°, shoulder raise, forearm twist — volume loss, edge stretch, limb AABB overlap, weight problems
- optional comparison to a **local** known-good rig under the same poses
- motion stand-in: ping-pong of those ROM poses (loop gap, foot slide, snapping)

Then applies **bounded local repairs** (normalize weights, re-bind candy-wrapper skips, inflate tubes, weld coincident verts) and **keeps a change only if the score improves and held-out views do not regress**.

Each run writes `qa_report.json`, one diagnostic contact sheet, `repaired.glb`, and ffmpeg turntable/motion clips when ffmpeg is present.

A check that could not run is **`not_run`**, never `PASS`.

```bash
python3 charpipe_cli.py make-humanoid --out /tmp/broken.glb --broken
python3 charpipe_cli.py selfcheck --model /tmp/broken.glb --out-dir ./qa_out
```

### 2. TokenHub stages (paid — mocked in tests)

`generate` (Tripo / Hunyuan) → `retopo` → `rig_check` → `rig` → `animate`.

- Documented model IDs and payloads (`charpipe/payloads.py`).
- Chain by **previous result URL** (valid ~24h) or, for `tripo-3d-animation`, the **rig task id**.
- Every stage is persisted under the project `stages/` folder. A crash + re-run **polls** the saved task id and will not submit again.
- **Automatic paid retries are off.** Submit is never retried (a HTTP 5xx may already have created a billed job). `--credit-cap` blocks a new submit that would exceed it. The UI shows **estimated** spend only.

Anonymous public hosting of **your models** is **not** done unless you pass a URL you already control. View images still use the existing temp image hosts (same as before) because TokenHub needs HTTPS inputs.

### 3. Character project + 2.5D

`~/.hy3d_projects/<name>/` holds sources, turnaround, puppet, outputs, QA.

- Ingest pose PNG packs with `manifest.json` (closed/half/open/blink).
- Modest built-in image→layered 2.5D (painted mouth/blink). **Not** Live2D Cubism rigging.
- Side-by-side likeness paths via `project show` and the studio **Character project** tab.
- Known-good reference rig: local path only, never uploaded.

### 4. API mismatch fixes (verified against public docs)

- `hy-3d-express` no longer sends `generate_type`, `face_count`, or `multi_view_images`. Geometry is `enable_geometry`.
- Face-count clamp: 3.6 `[1000, 2e6]`; 3.1/3.0 `[3000, 1.5e6]`.
- `hy-3d-3.0` labeled China-mainland-docs-only; `tripo-3d-p2` labeled “confirm via GET /v1/models”.
- Tripo 3.1 **quad** face_limit max is **150,000** (not 25k). `smart_low_poly` uses 500–20k tris / 500–10k quads.
- Tripo `inputs` stays `[{front,back,left,right}]`. The old “unwrap and submit again” fallback is **gone** (that was a second paid job).
- `export_orientation` is not sent when a model may be rigged later.

## Agent CLI

```bash
python3 charpipe_cli.py -h
python3 -m charpipe selfcheck --model ./hero.glb --out-dir ./qa_out
```

Skills in this repo:

- `skills/charpipe-selfcheck/SKILL.md`
- `skills/charpipe-pipeline/SKILL.md`
- `skills/charpipe-project/SKILL.md`

Optional vision reviewer: `CHARPIPE_REVIEWER=/path/to/cmd` (args: sheet.png out_dir). API keys are stripped from that environment.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Includes a mocked generate→retopo→rig→animate chain (no network) and a **real** local check/repair on a procedural rigged humanoid with tube limbs and bad weights.

## Local files (never commit)

- `~/.hy3d_studio.json` — API key, host, settings
- `~/.hy3d_jobs.json` — job history / task IDs
- `~/.hy3d_draft/` — draft view images
- `~/.hy3d_projects/` — character projects
- `~/Downloads/hy3d-models/` — default TokenHub downloads

## Security

The HTTP server binds `127.0.0.1`. Requests with a non-localhost `Host` are rejected (DNS rebinding). Cross-origin POSTs are rejected. The API key is never placed on a Blender/ffmpeg command line.

## Outboard `qa/` (unchanged)

`qa/loop_verify.py`, `qa/capture_motion_video.py`, and `qa/tencent_pose_ref.py` still drive `/tube3d` motion capture. Pose-reference submits now go through the corrected Express payload builder (`_ephemeral` still avoids clobbering studio settings).

## Roadmap (deferred)

- Automatic Live2D Cubism rigging
- Paid auto-retry of submits
- Uploading local GLBs to anonymous public hosts
- Full garment / hair-card studio (Angelo-class); optional hook if Angelo is installed separately (GPL-3.0 — not vendored)
- Baking Mixamo clips from the web
- Vision-LLM reviewer (hook only today)
- Native FBX parser without Blender
- EEVEE diagnostic renders (software raster is the default without Blender)

## License

This public repository has **no LICENSE file**. Do not vendor GPL-3.0 Angelo (or unlicensed third-party) source. Ideas from public posts were reimplemented independently.
