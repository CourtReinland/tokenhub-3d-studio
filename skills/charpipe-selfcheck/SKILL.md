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

- `status` / `score.status`: `PASS` only if **every ran check** passed (a high weighted score is not enough).
- Each entry in `checks[]` has `status`: `PASS` | `FAIL` | `not_run`.
- **`not_run` is never a pass.** If Blender, ffmpeg, a bone, or a reference image is missing, that check says `not_run` and gives `reason`. Dummy (1,0,0,0) weights are `not_run`, not PASS. `motion_loop` is `not_run` until animation tracks are sampled (ROM is scored under `deformation_rom`).
- `mesh_topology`: non-manifold **after welding UV-seam duplicates**. `index_edges_not_two` is the misleading raw count.
- `tube_limbs`: thickness/length per arm/leg. FAIL means pencil/tube limbs.
- `skeleton_quality`: very short bones / low skin coverage reported as implausible.
- `deformation_rom`: elbow/knee 90°, shoulder raise, forearm twist on verts skinned to those joints (or rigid children). Watch `worst_volume_loss`, `worst_edge_stretch` (p95 **near the posed joint**), `unskinned_posed_bones`, `regions`.
- `likeness`: silhouette IoU vs reference PNGs only — not textured likeness. Views listed as `held_out` were not used to accept a repair.
- `repair_kept`: a local mesh edit was kept only when the score improved **and** held-out likeness / topology did not drop. Unchanged files are copied byte-for-byte (`write_glb.mode = copy`).
- `honesty.paid_api` must be `false`.
- `artifacts.sheet`: only real panels (shaded/textured front/3-4/left/back, ROM poses that ran, before/after when a repair was kept, scores). No mislabeled depth as COMPARE.
- `artifacts.combined_video` / `turntable` / `motion`: ffmpeg outputs, or `not_run` if ffmpeg is missing.

## Optional external reviewer

Set `CHARPIPE_REVIEWER` to a command that takes `SHEET_PNG OUT_DIR`. The API key is stripped from that subprocess environment.

## Bounded repairs (what actually runs)

Default: normalize weights + 1-ring smooth around mixed influences. Tube inflate and candy-wrapper rebind exist as explicit functions but are **not** in the default loop (they were fixture-specific). Topology welding, textures, animations, and retopo are not auto-repaired. No paid re-generation. FBX converts land in the output/cache folder, not beside the source.

## Workbench

`python3 charpipe_cli.py tools doctor` lists every adapter. `recipe run --project … --glb …` runs the editable recipe (Angelo Lite + local self-check; TokenHub skipped without a key).
