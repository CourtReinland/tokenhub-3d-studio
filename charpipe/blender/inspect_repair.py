"""Runs INSIDE Blender. Invoked as: blender -b --python inspect_repair.py -- args.json

Compatible with Blender 3.6–5.3: try EEVEE then EEVEE_NEXT. Avoid APIs that
flipped between 4.x and 5.x where we can.
"""
import json
import os
import sys

import bpy


def _args_path():
    if "--" in sys.argv:
        i = sys.argv.index("--")
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    raise SystemExit("missing args json")


def _set_engine(scene):
    # Blender 5.x: EEVEE_NEXT is gone; Workbench is BLENDER_WORKBENCH.
    for eng in ("BLENDER_WORKBENCH", "BLENDER_EEVEE", "CYCLES"):
        try:
            scene.render.engine = eng
            return eng
        except Exception:
            continue
    scene.render.engine = "CYCLES"
    return "CYCLES"


def _import(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        try:
            bpy.ops.wm.obj_import(filepath=path)
        except Exception:
            bpy.ops.import_scene.obj(filepath=path)
    elif ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=path)
    else:
        raise RuntimeError(f"unsupported import {ext}")


def _sync_scene_animation(scene):
    """Keep the imported clip's frame range (do not bake factory 1–250 @ 24fps)."""
    actions = list(bpy.data.actions)
    if not actions:
        return
    a = actions[0]
    try:
        scene.frame_start = int(round(float(a.frame_range[0])))
        scene.frame_end = int(round(float(a.frame_range[1])))
    except Exception:
        pass


def _export_glb(path):
    _sync_scene_animation(bpy.context.scene)
    kwargs = dict(filepath=path, export_format="GLB", export_skins=True, export_animations=True)
    try:
        bpy.ops.export_scene.gltf(export_frame_range=True, **kwargs)
    except TypeError:
        bpy.ops.export_scene.gltf(**kwargs)


def main():
    job = json.loads(open(_args_path(), encoding="utf-8").read())
    out = {"ok": False}
    try:
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        op = job.get("op")
        if op == "import_glb":
            _import(job["src"])
            _export_glb(job["dest"])
            out = {"ok": True, "dest": job["dest"], "objects": [o.name for o in bpy.data.objects]}
        else:
            out = {"ok": False, "error": f"unknown op {op}"}
    except Exception as e:
        out = {"ok": False, "error": str(e)}
    dest = job.get("out_json")
    if dest:
        open(dest, "w", encoding="utf-8").write(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
