# CharPipe character project + 2.5D

## New project

```bash
python3 charpipe_cli.py project new --name mychar
python3 charpipe_cli.py project add --project ~/.hy3d_projects/mychar \
  --kind turnaround --slot front --image /path/to/front.png
python3 charpipe_cli.py project add --project ~/.hy3d_projects/mychar \
  --reference-model /path/to/licensed_rig.fbx
```

The reference path is stored in `project.json`. The file is **not** copied, **not** uploaded, **not** committed.

## Existing 2.5D puppets

Accept a folder of pose PNGs with `manifest.json` (`poses.front.closed/half/open/blink`, optional head anchors `top/cx/hw`):

```bash
python3 charpipe_cli.py puppet --project ~/.hy3d_projects/mychar --src /path/to/pose_pack
```

Live2D Cubism `.moc3` is **not** auto-rigged. You can still drop Live2D **rendered** turnaround PNGs into `--kind turnaround`.

## Modest built-in 2.5D (not Live2D)

```bash
python3 charpipe_cli.py puppet --project ~/.hy3d_projects/mychar --image /path/to/front.png
```

Produces head/body layers plus painted mouth closed/half/open and a blink overlay. Poses crossfade; they do not tween.

## Likeness view

```bash
python3 charpipe_cli.py project show --project ~/.hy3d_projects/mychar
```

`likeness.front_2d` vs latest QA sheet / GLB. In the studio UI, open the **Character project** tab.

After a 3D export, run `selfcheck` with `--ref-front` set to the puppet or turnaround front PNG.
