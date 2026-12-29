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

FBX requires Blender (`/Applications/Blender.app` or `CHARPIPE_BLENDER`). GLB works with the built-in software rasterizer.

`--bone-map` is a user-editable JSON of deform role → bone name. Mixamo / Tripo / VRM / AccuRIG / namespaced `L_arm_1_joint` aliases are built in. Helper `_scale_joint`, `_stretchRig_twist_n_joint`, `_psd_*` bones are skipped. FBX exports usually lose driven correctives; scoring compares deformation **per body region** on the body mesh, not bone-for-bone.

## How to read `qa_report.json`

- `status` / `score.status`: `PASS` or `FAIL` over checks that **ran**.
- Each entry in `checks[]` has `status`: `PASS` | `FAIL` | `not_run`.
- **`not_run` is never a pass.** If Blender, ffmpeg, a bone, or a reference image is missing, that check says `not_run` and gives `reason`.
- `tube_limbs`: thickness/length per arm/leg. FAIL means pencil/tube limbs.
- `deformation_rom`: elbow/knee 90°, shoulder raise, forearm twist. Watch `worst_volume_loss`, `worst_edge_stretch` (p95), `unskinned_posed_bones`, `regions`.
- `likeness`: silhouette IoU vs reference PNGs. Views listed as `held_out` were not used to accept a repair.
- `repair_kept`: a local mesh edit was kept only when the score improved **and** held-out likeness / topology did not drop.
- `honesty.paid_api` must be `false`.
- `artifacts.sheet`: one combined diagnostic PNG (front/3-4/side/back, hidden mask, depth heatmap, grey, before/after, ROM poses).
- `artifacts.combined_video` / `turntable` / `motion`: ffmpeg outputs, or `not_run` if ffmpeg is missing.

## Optional external reviewer

Set `CHARPIPE_REVIEWER` to a command that takes `SHEET_PNG OUT_DIR`. The API key is stripped from that subprocess environment.

## Bounded repairs (what actually runs)

Normalize weights, re-bind candy-wrapper 50/50 skips, inflate tube limbs toward a thickness ratio. Coincident-vert welding exists but is not in the default loop. No paid re-generation.

## Workbench

`python3 charpipe_cli.py tools doctor` lists every adapter. `recipe run --project … --glb …` runs the editable recipe (Angelo Lite + local self-check; TokenHub skipped without a key).
