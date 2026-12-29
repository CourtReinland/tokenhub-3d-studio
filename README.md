# TokenHub 3D Local Studio + CharPipe

Zero-dependency Python 3 local web UI for **Tencent Cloud TokenHub** 3D generation, plus a **game-character workbench**: a recipe of tools from different makers that can check and repair its own output on your machine.

`python3 hy3d_studio.py` still starts the studio with **no pip installs**. Existing `~/.hy3d_studio.json`, `~/.hy3d_jobs.json`, `~/.hy3d_draft/`, and the `qa/` scripts keep working.

**This app is meant to run locally on the owner’s Mac.** There is no hosted deploy.

## Start (local only)

From the repo root:

```bash
python3 hy3d_studio.py
```

Then open:

- Studio home: [http://127.0.0.1:8765/](http://127.0.0.1:8765/)
- **Workbench / pipeline UI:** click the **Workbench** tab on that page (same origin; doctor + editable recipe). Direct markers in the HTML: `#pane-workbench`, `data-tab="workbench"`.
- JSON doctor: [http://127.0.0.1:8765/api/charpipe/doctor](http://127.0.0.1:8765/api/charpipe/doctor)

Bound to `127.0.0.1` only. Optional: `HY3D_PORT` (default `8765`).

## macOS setup (owner environment)

- **Python:** system `python3` (this repo is written for 3.12+; the owner Mac is 3.15.3).
- **Blender 5.x (optional, for Workbench renders, anatomical ROM, and animation sampling):** `/Applications/Blender.app` (owner is on 5.3) — not on `PATH`. CharPipe looks there, then `CHARPIPE_BLENDER`, `~/.local/opt/blender/blender`, then `blender` on PATH. Official Linux builds: https://download.blender.org/release/. Without Blender, topology/weights still run in stdlib Python and the report says rendering/ROM/anims were skipped.
- **ffmpeg (optional, for turntable/motion mp4):** Homebrew `ffmpeg` at `/opt/homebrew/bin/ffmpeg`, or `ffmpeg` on PATH / `CHARPIPE_FFMPEG`.
- **TokenHub:** international host `https://tokenhub-intl.tencentcloudmaas.com`. Paste the key in the UI (saved `0600` in `~/.hy3d_studio.json`) or set `TOKENHUB_API_KEY`.
- **Angelo Lite (optional, official binary, not vendored):** `python3 charpipe_cli.py tools install-angelo` downloads [Angelo Lite 4.0.1](https://angelo.studio/download) to `~/.local/opt/angelo-lite`. Or set `CHARPIPE_ANGELO_LITE`. macOS zip: `https://downloads.angelo.studio/lite/4.0.1/Angelo-4.0.1-lite-macos-arm64.zip`.

This Linux CI image has Python 3.12, ffmpeg, and a live Angelo Lite 4.0.1 install for tests. Blender 5.x is optional (`CHARPIPE_BLENDER`). Without it, self-check falls back to the built-in software rasterizer and says so. `charpipe/blender/analyze.py` targets Blender 5.0–5.3 (`BLENDER_WORKBENCH`; `EEVEE_NEXT` is gone). JPEG/PNG/WebP base-color textures are rendered by Blender’s glTF importer, not the stdlib rasterizer.

## Tool-bench architecture

The pipeline is a **harness**, not a single vendor stack. A recipe (JSON, persisted on the project as `recipe.json`, resumable via `recipe_runs/latest.json`) lists tools in order. Each adapter implements the same small interface: capabilities, availability, inputs/outputs, cost, where it runs, license note.

Third-party tools (TokenHub, Angelo, Blender) are **installed separately** and called through their public interface (HTTP API, CLI, or MCP). They are **never vendored** into this repo.

- Remote or third-party sends need clear opt-in (`--allow-remote` / `CHARPIPE_ALLOW_REMOTE=1`, plus `--allow-tokenhub` for paid stages).
- A **reference rig never leaves the machine**.

```bash
python3 charpipe_cli.py tools doctor
python3 charpipe_cli.py recipe run --project ~/.hy3d_projects/character --glb ./hero.glb
```

## What v1 actually does

### 1. Local self-check & repair (zero credits)

Works on an existing **GLB** with no API key. FBX/OBJ need Blender to import.

Measures:

- likeness vs optional reference drawings (PNG or JPEG, including JPEG bytes named `.png`): opaque paper is flood-filled without eating pale clothing; silhouettes are height-normalized and torso-aligned (side views tolerate perspective); one weak side view is `WARN`, not a model fail; writes a side-by-side overlay (`likeness_overlay.png`); left/right views sit on the character's matching side; a check that cannot run names the reason per view
- shape: tube-like limbs, topology **after welding UV-seam duplicates** (a handful of leftover non-manifold edges is `WARN`, not a model-wide fail), skeleton plausibility
- deformation across meshes actually skinned to the tested joints (not a leftover hat named `Mesh_13`); ROM uses **anatomical** character-space poses (knees back, elbows forward, hips flex forward, shoulders up, twist about the limb). Stretch is **joint-neighborhood** + local cross-section, not AABB volume. Low-influence bones (few direct verts) are labelled `low_influence`, not unskinned. Rigid node-assembled models get `not_applicable`, not PASS
- optional comparison to a **local** known-good rig **per body region** (all bones of torso/head/arms/legs, including split spines), not bone-for-bone. Reference profiles are cached under `~/.hy3d_qa/ref_profiles/`
- motion_loop samples **embedded animations** in Blender at scene speed (integer frames; every frame up to 36, then strided). Snap is a heights/second outlier (independent of sample count, fps, and model scale). In-place locomotion does not treat treadmill foot travel as sliding. The human-facing motion clip is a **lit, textured ~640px** front-¾ loop at **real speed (aim 30–60 fps**, subframe-sampled when the scene is slower), mid-grey background, **locked camera** (union bounds; traveling clips follow the centroid at a fixed ortho scale). Studio light is camera-space so every turntable angle stays bright. Cyclic clips drop the duplicate last pose so the loop seam does not hitch. Looped to about 3–4 s without re-rendering. ROM poses are scored under deformation_rom, not as a fake loop
- when Blender is present, stdlib LBS ROM is skipped (UV-split meshes report absurd stretch); the known-good **reference** comparison is kept on the Blender `deformation_rom` result
- overall **FAIL** if any ran check FAILs; **incomplete** if most checks are `not_run` / `not_applicable` (that is not a PASS)

Then applies **conservative local repairs** (weight normalize + 1-ring smooth). Tube inflate and candy-wrapper rebind stay available but are **not** applied automatically — they were fixture-specific. A change is kept only if the score improves and held-out likeness / topology do not regress. If nothing changed, `repaired.glb` is a **byte copy** of the input (textures, UVs, materials, animations, node counts preserved). FBX/Blend imports write converted GLBs into the output/cache folder, not beside the source.

Each run writes `qa_report.json`, one diagnostic contact sheet, `repaired.glb`, and ffmpeg turntable/motion clips when ffmpeg is present.

A check that could not run is **`not_run`**, never `PASS`. TokenHub availability reads `TOKENHUB_API_KEY` or the key saved in `~/.hy3d_studio.json`.

```bash
python3 charpipe_cli.py make-humanoid --out /tmp/broken.glb --broken
python3 charpipe_cli.py selfcheck --model /tmp/broken.glb --out-dir ./qa_out
```

### 2. Angelo as an inline workbench tool

Angelo is a Blender fork ([docs](https://angelo.studio/docs), [download](https://angelo.studio/download)). This repo does **not** copy its source.

**Angelo Lite 4.0.1** is the v1 adapter: a ~2 MB official C++ glTF/GLB CLI (zero Blender, zero GPU, **zero LLM**). Live-verified on Linux CI:

| Command | Result on this VM |
| --- | --- |
| `angelo-lite version` | `{"name":"angelo-lite","version":"4.0.1",...}` |
| `angelo-lite inspect <glb>` | JSON inventory (meshes, skins, bounds) |
| `angelo-lite check <glb> --profile unreal --rig humanoid` | engine/rig gate (exit 2 = issues found) |
| `angelo-lite fix in.glb out.glb --origin base --height 1.75` | origin/height normalize |
| `angelo-lite optimize in.glb out.glb --ratio 0.5` | meshoptimizer LOD |
| `angelo-lite shot <glb> --view sheet --out sheet.png` | CPU contact sheet |

Results go through the same local scorer; `keep_if: score_improves` drops an Angelo output that makes the character worse.

**Not live-verified (documented only):** Angelo Desktop `angelo --file path.blend status\|tools\|call\|batch`, Headless Server `angelo-server` / `POST /v1/batch-rig-export`. Set `CHARPIPE_ANGELO` / `CHARPIPE_ANGELO_SERVER` if you install them. GitHub Releases for `call-me-sensei-app/angelo` are empty; use the official download CDN.

**LLM / money:** in-app agent chat and `angelo_send` need **your** ChatGPT / Claude / local key. Lite CLI does not. CharPipe never spends that money.

```bash
python3 charpipe_cli.py tools install-angelo   # official Lite binary → ~/.local/opt/angelo-lite
python3 charpipe_cli.py tools doctor
```

### 3. TokenHub stages (paid — mocked in tests)

`generate` (Tripo / Hunyuan) → `retopo` → `rig_check` → `rig` → `animate`.

- Documented model IDs and payloads (`charpipe/payloads.py`).
- Chain by **previous result URL** (valid ~24h) or, for `tripo-3d-animation`, the **rig task id**.
- Every stage is persisted under the project `stages/` folder. A crash + re-run **polls** the saved task id and will not submit again.
- **Automatic paid retries are off.** Submit is never retried (a HTTP 5xx may already have created a billed job). `--credit-cap` blocks a new submit that would exceed it. The UI shows **estimated** spend only.

Anonymous public hosting of **your models** is **not** done unless you pass a URL you already control. View images still use the existing temp image hosts (same as before) because TokenHub needs HTTPS inputs.

### 4. Character project + 2.5D

`~/.hy3d_projects/<name>/` holds sources, turnaround, puppet, outputs, QA, `recipe.json`.

- Ingest pose PNG packs with `manifest.json` (closed/half/open/blink).
- Modest built-in image→layered 2.5D (painted mouth/blink). **Not** Live2D Cubism rigging.
- Side-by-side likeness paths via `project show` and the studio **Character project** tab.
- Known-good reference rig: local path only, never uploaded or named in the repo.

### 5. Reference rig loader (private yardstick)

The owner’s high-end rig stays on disk and is **not** distributed. The loader is tested against a license-clean fixture that mimics that *kind* of asset:

- many separate meshes (body, clothes, hair, eyes, teeth, rigid accessory)
- centimeter FBX scale (bbox height > 10 → cm; ratios stay unitless)
- dozens of deform bones plus helper `_scale_joint`, `_stretchRig_twist_n_joint`, `_psd_*` (skipped)
- namespaced names: `L_arm_1_joint`, `L_leg_1_joint`, `M_spine_1_joint` … `M_spine_7_joint`
- T-pose, no animation

Deformation is compared **per body region** on the body mesh (accessories excluded), not skeleton-to-skeleton. Mixamo / Tripo / VRM / AccuRIG aliases are built in. Override with a user JSON map (`charpipe/bone_maps/common.json` or `--bone-map`).

**FBX exports usually lose driven correctives.** That is expected; region volume-loss is the yardstick, not matching `_psd_*` bones.

```bash
python3 charpipe_cli.py make-humanoid --out /tmp/ns.glb --namespaced
python3 charpipe_cli.py selfcheck --model /tmp/ns.glb --out-dir ./qa_out --bone-map charpipe/bone_maps/common.json
```

### 6. API mismatch fixes (verified against public docs)

- `hy-3d-express` no longer sends `generate_type`, `face_count`, or `multi_view_images`. Geometry is `enable_geometry`.
- Face-count clamp: 3.6 `[1000, 2e6]`; 3.1/3.0 `[3000, 1.5e6]`.
- `hy-3d-3.0` labeled China-mainland-docs-only; `tripo-3d-p2` labeled “confirm via GET /v1/models”.
- Tripo 3.1 **quad** face_limit max is **150,000** (not 25k). `smart_low_poly` uses 500–20k tris / 500–10k quads.
- Tripo `inputs` stays `[{front,back,left,right}]`. The old “unwrap and submit again” fallback is **gone** (that was a second paid job).
- `export_orientation` is not sent when a model may be rigged later.

## Agent CLI

```bash
python3 charpipe_cli.py -h
python3 charpipe_cli.py tools doctor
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

Includes a mocked generate→retopo→rig→animate chain (no network), a **real** local check/repair on a procedural rigged humanoid with tube limbs and bad weights, a namespaced multi-mesh fixture, and **live** Angelo Lite CLI calls when the official binary is installed.

## Local files (never commit)

- `~/.hy3d_studio.json` — API key, host, settings
- `~/.hy3d_jobs.json` — job history / task IDs
- `~/.hy3d_draft/` — draft view images
- `~/.hy3d_projects/` — character projects
- `~/.local/opt/angelo-lite/` — official Angelo Lite binary (outside git)
- `~/Downloads/hy3d-models/` — default TokenHub downloads

## Security

The HTTP server binds `127.0.0.1`. Requests with a non-localhost `Host` are rejected (DNS rebinding). Cross-origin POSTs are rejected. The API key is never placed on a Blender/ffmpeg/Angelo command line.

## Outboard `qa/` (unchanged)

`qa/loop_verify.py`, `qa/capture_motion_video.py`, and `qa/tencent_pose_ref.py` still drive `/tube3d` motion capture. Pose-reference submits now go through the corrected Express payload builder (`_ephemeral` still avoids clobbering studio settings).

## Roadmap (deferred)

- Automatic Live2D Cubism rigging
- Paid auto-retry of submits
- Uploading local GLBs to anonymous public hosts
- Angelo Desktop/Server rigging, twist/corrective bones, 2.5D puppeting (need Desktop/Server; Lite cannot rig)
- Baking Mixamo clips from the web
- Vision-LLM reviewer (hook only today)
- Native FBX parser without Blender
- EEVEE diagnostic renders (software raster is the default without Blender)

## License

This public repository has **no LICENSE file**. Do not vendor Angelo source (Lite is GPL-2.0-or-later; Desktop is a GPL Blender fork). Official binaries stay outside this repo. Ideas from public posts were reimplemented independently.
