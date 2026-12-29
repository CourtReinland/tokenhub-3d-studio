# CharPipe TokenHub stages (paid)

Credits are spent on **submit** only. Query/resume is free-ish (no new job). This tool **never retries submit**.

## Estimate first

```bash
python3 charpipe_cli.py pipeline estimate \
  --generate-model tripo-3d-3.1 \
  --retopo-model tripo-3d-retopology \
  --rig-model tripo-3d-rigging
```

Numbers are **estimates** (credits + USD at $0.01/credit Tripo, $0.02/credit Hunyuan), not a bill. Live `credits_consumed` (Tripo) or `result_credit_consumed` (Hunyuan) is stored on the stage JSON and summed for `--credit-cap`.

Default Tripo character chain: 3.1 multiview standard texture 30 + retopo v3.0 triangles 35 + rig check 0 + rig 25 + one animation 10 = **100 credits / $1.00**. Hunyuan rig is never paired with Tripo animation.

## Run one stage at a time

```bash
python3 charpipe_cli.py pipeline run \
  --project ~/.hy3d_projects/character \
  --stage generate \
  --model tripo-3d-3.1 \
  --credit-cap 80 \
  --req-json '{"views":{"front":{"url":"https://.../front.png"},"back":{"url":"https://.../back.png"}}}'
```

Stages: `generate` → `retopo` → `rig_check` → `rig` → `animate`. `rig` reuses the retopo (or generate) model URL; `rig_check` has no URL. If the check returned `riggable=false`, rig is refused. `animate` takes the rig **task id**.

If the process dies after submit, **re-run the same stage**. It polls the saved `task_id` in `stages/<stage>.json` and will not submit again.

## Chaining (no anonymous re-host by default)

| Stage | Input |
|---|---|
| generate | view URLs or image_base64 (Express: front only) |
| retopo / rig_check / rig | previous stage **result URL** (TokenHub COS, ~24h) |
| animate | previous **rig task id**, not a URL (`tripo-3d-animation` docs) |

Do **not** set `export_orientation` on generate if you will rig/retopo later.

`--allow-public-upload` does **not** upload a GLB for you. Host the file yourself and pass `--file-url`. Anonymous public hosts are opt-in and easy to leak.

## Model IDs (international)

- Generate: `tripo-3d-3.1`, `hy-3d-3.6`, `hy-3d-3.1`, `hy-3d-express`, `tripo-3d-p1`
- `hy-3d-3.0` is China-mainland docs only; `tripo-3d-p2` is on the Tripo page but omitted from the intl model list — confirm `GET /v1/models`
- Express: **no** `generate_type`, `face_count`, or `multi_view_images`. Geometry = `enable_geometry: true`
- Retopo: `tripo-3d-retopology` (v3.0 + `smart_uv`) or `hy-3d-retopology`
- Rig: `tripo-3d-rigging-check` then `tripo-3d-rigging` (`spec`: mixamo\|vrm) or `hy-3d-rigging`

Paid retries stay **0**. `--credit-cap` refuses a new submit that would exceed it.

## Workbench recipe (local + paid)

The same stages are tools on the workbench. `python3 charpipe_cli.py tools doctor` shows what is installed. `recipe run --project … --glb …` runs local Angelo Lite + self-check and **skips** TokenHub unless a key is present and you pass `--allow-tokenhub`. Reference models never leave the machine.

Studio UI (local only): `python3 hy3d_studio.py` then http://127.0.0.1:8765/ — **Workbench** tab (`#pane-workbench`).
