# CharPipe self-check (zero TokenHub cost)

Run this on any local GLB/FBX. It never uploads the model and never calls TokenHub.

## Command

```bash
python3 charpipe_cli.py selfcheck \
  --model /absolute/path/to/character.glb \
  --out-dir ./qa_out \
  --ref-front /absolute/path/to/front.png \
  --ref-left /absolute/path/to/left.png \
  --reference-model /absolute/path/to/known_good.glb \
  --bone-map charpipe/bone_maps/common.json
```

`--reference-model` is optional. It stays on disk; nothing is copied into git. A private high-end rig is a local path only — never named in the repo.

FBX import, Workbench renders (JPEG/PNG/WebP base color + lighting), anatomical ROM, and animation sampling require **Blender 5.x** (`/Applications/Blender.app` 5.3 on the owner Mac, or `CHARPIPE_BLENDER`, or a Linux build from https://download.blender.org/release/). Without Blender the stdlib server still scores topology/weights and **says clearly** that renders/ROM/anims were skipped. Weight-only repairs are patched into the original GLB.

`--bone-map` is a user-editable JSON of deform role → bone name. Mixamo / Tripo / VRM / AccuRIG / namespaced `L_arm_1_joint` aliases are built in. Helper `_scale_joint`, `_stretchRig_twist_n_joint`, `_psd_*` bones are skipped. FBX exports usually lose driven correctives; scoring compares deformation **per body region** on the body mesh, not bone-for-bone.

## How to read `qa_report.json`

- `status` / `score.status`: `PASS` only if **every ran check** passed (a high weighted score is not enough). `incomplete` if most checks are `not_run` / `not_applicable`.
- Each entry in `checks[]` has `status`: `PASS` | `FAIL` | `WARN` | `not_run` | `not_applicable`.
- **`not_run` is never a pass.** If Blender, ffmpeg, a bone, or a reference image is missing, that check says `not_run` and gives `reason`. Dummy (1,0,0,0) weights are `not_run`, not PASS. `motion_loop` stays `not_run` until **embedded animation tracks** are sampled in Blender (ROM is scored under `deformation_rom`).
- `mesh_topology`: non-manifold **after welding UV-seam duplicates**. A handful of leftover non-manifold edges (≤8) is `WARN` (still `pass_`), not a model-wide fail.
- `tube_limbs`: thickness/length per arm/leg. FAIL means pencil/tube limbs.
- `skeleton_quality`: very short bones / low skin coverage reported as implausible.
- `deformation_rom`: anatomical character-space poses (knees flex back, elbows forward for T/A-pose, hips flex forward, shoulders raise up, twist about the limb). Stretch is joint-neighborhood + cross-section collapse (AABB volume is not the metric). `low_influence` bones (e.g. Mixamo LeftArm with few verts) are described as low influence, not unskinned FAIL. Rigid node-assembled models are `not_applicable`. Regions group **all** bones of torso/head/arm/leg (split spines included). When Blender is set, stdlib LBS ROM is skipped (UV-seam edges are not a real 10,000× stretch) and a local `--reference-model` comparison is **kept** after the Blender replace.
- `likeness`: height-normalized, torso-centered silhouettes (small shift search; side views also try a 1-axis scale). PNG or JPEG drawings (JPEG sniff, not the extension); opaque light paper is flood-filled from the border without eating pale chromatic clothing. Left/right cameras sit on the character's named side. One weak side view is `WARN` (`pass_` still true), not a model-wide fail; a bad front/back or a clearly different silhouette still FAILs. Color MAE when a textured Blender render exists. Untextured silhouettes are not a full likeness score. Writes `likeness_overlay.png` (drawing | model | yellow/red/green mismatch). Views listed as `held_out` were not used to accept a repair. If no view can be compared, `reason` lists each file's problem.
- `motion_loop`: sampled at scene fps (every frame up to 36, then strided). Snap is heights/second vs the rest of the clip, not a raw jump vs 25% of height. In-place clips subtract mean foot velocity (treadmill) before judging slide. The human-facing motion MP4 is lit/textured ~640px at real speed (aim 30–60 fps; subframe-sampled if the scene is slower), mid-grey background, locked camera (no per-frame refit). Workbench studio light is **camera-space** (not world-locked) so every turntable angle stays bright. Cyclic clips drop the matching last pose so the loop is seamless. Looped to about 3–4 s without re-rendering. Turntable is ~36 frames at 30 fps.
- `repair_kept`: a local mesh edit was kept only when the score improved **and** held-out likeness / topology did not drop. Unchanged files are copied byte-for-byte (`write_glb.mode = copy`).
- `honesty.paid_api` must be `false`.
- `artifacts.sheet`: only real panels (shaded/textured front/3-4/left/back, ROM poses that ran, before/after when a repair was kept, scores). No mislabeled depth as COMPARE.
- `artifacts.combined_video` / `turntable` / `motion`: ffmpeg outputs, or `not_run` if ffmpeg is missing. Motion is real-speed; turntable stays a short orbit.
- Diagnostic sheet: elbow/twist/hip frames show the whole bent joint from outside, perpendicular to the bend; heatmaps are neighborhood edge-stretch (not whole-limb displacement); SILHOUETTE is a white-on-black matte; grey pass and pose close-ups use camera-space studio shading (form reads, not world-locked silhouettes); textured rest panels stay evenly lit (FLAT) so likeness is not lit-dependent. Motion and turntable previews use bright camera-space STUDIO + texture on a mid-grey background.

## Optional external reviewer

Set `CHARPIPE_REVIEWER` to a command that takes `SHEET_PNG OUT_DIR`. The API key is stripped from that subprocess environment.

## Bounded repairs (what actually runs)

Default: normalize weights + 1-ring smooth around mixed influences. Tube inflate and candy-wrapper rebind exist as explicit functions but are **not** in the default loop (they were fixture-specific). Topology welding, textures, animations, and retopo are not auto-repaired. No paid re-generation. FBX converts land in the output/cache folder, not beside the source.

## Workbench

`python3 charpipe_cli.py tools doctor` lists every adapter. `recipe run --project … --glb …` runs the editable recipe (Angelo Lite + local self-check; TokenHub skipped without a key).
