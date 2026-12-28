#!/usr/bin/env python3
"""TokenHub 3D Studio — Explicit Tencent Cloud 3D Pose-Reference Generator.

Uses hy3d_studio.py's Tencent Cloud TokenHub client (hy-3d-3.6 / hy-3d-express / tripo-3d-3.1)
to generate an explicit 3D reference pose GLB from a target pose image (e.g. eating ramen,
sitting, waving), then renders a studio reference PNG + extracts 3D silhouette landmarks in
headless Blender so loop_verify.py can double-check our rigged 3D avatar directly against it!
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import pathlib
import subprocess
import sys
import uuid
import zipfile

STUDIO_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))

import hy3d_studio as studio  # noqa: E402

BLENDER_BIN = "/Applications/Blender.app/Contents/MacOS/Blender"


def generate_tencent_pose_glb(
    image_path: pathlib.Path,
    pose_name: str,
    out_dir: pathlib.Path,
    model: str = "hy-3d-express",
    face_count: int = 80000,
) -> dict:
    cfg = studio.load_config()
    api_key = (cfg.get("api_key") or "").strip()
    host = (cfg.get("host") or "https://tokenhub-intl.tencentcloudmaas.com").rstrip("/")
    if not api_key:
        raise RuntimeError("No TokenHub API key in ~/.hy3d_studio.json or TOKENHUB_API_KEY")

    out_dir.mkdir(parents=True, exist_ok=True)
    raw = image_path.read_bytes()
    ext = image_path.suffix.lower().lstrip(".")
    mime = "image/jpeg" if ext in ("jpg", "jpeg") else "image/png"
    b64 = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    local_id = f"qa-pose-{pose_name}-{uuid.uuid4().hex[:6]}"
    req_data = {
        "_ephemeral": True,
        "api_key": api_key,
        "host": host,
        "out_dir": str(out_dir),
        "model": model,
        "job_name": f"pose_ref_{pose_name}",
        "generate_type": "Normal",
        "face_count": face_count,
        "tex_res": "2k",
        "tex_fmt": "jpeg",
        "enable_pbr": True,
        "views": {"front": {"name": image_path.name, "data_b64": b64}},
    }

    print(f"[tencent_pose_ref] Submitting '{pose_name}' to TokenHub ({model}) via {host}...")
    studio.run_submit_job(local_id, req_data)
    job = studio.JOBS.get(local_id) or {}
    if job.get("status") != "done":
        raise RuntimeError(f"Tencent 3D pose job failed: {job.get('message') or job}")

    glb_files = [f for f in (job.get("files") or []) if str(f.get("path", "")).lower().endswith(".glb")]
    zip_files = [f for f in (job.get("files") or []) if str(f.get("path", "")).lower().endswith(".zip")]
    obj_files = [f for f in (job.get("files") or []) if str(f.get("path", "")).lower().endswith(".obj")]
    mesh_path = None
    if glb_files:
        mesh_path = pathlib.Path(glb_files[0]["path"])
    elif obj_files:
        mesh_path = pathlib.Path(obj_files[0]["path"])
    elif zip_files:
        zpath = pathlib.Path(zip_files[0]["path"])
        extract_dir = out_dir / zpath.stem
        extract_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath, "r") as zf:
            zf.extractall(extract_dir)
        found = list(extract_dir.rglob("*.glb")) + list(extract_dir.rglob("*.obj"))
        if found:
            mesh_path = found[0]

    result = {
        "ok": True,
        "pose_name": pose_name,
        "model": model,
        "task_id": job.get("task_id"),
        "glb_path": str(mesh_path) if mesh_path else "",
        "preview_url": job.get("preview_url", ""),
        "files": job.get("files") or [],
    }
    if mesh_path and mesh_path.is_file() and pathlib.Path(BLENDER_BIN).is_file():
        render_png = out_dir / f"pose_ref_{pose_name}_render.png"
        metrics = render_glb_preview_and_metrics(mesh_path, render_png)
        result["render_png"] = str(render_png)
        result["metrics"] = metrics
    meta_path = out_dir / f"pose_ref_{pose_name}.json"
    meta_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def render_glb_preview_and_metrics(mesh_path: pathlib.Path, out_png: pathlib.Path) -> dict:
    """Headlessly inspect & render a Tencent 3D pose GLB/OBJ from a matching front 3/4 camera."""
    metrics_json = out_png.with_suffix(".metrics.json")
    ext = mesh_path.suffix.lower()
    import_stmt = (
        f"bpy.ops.wm.obj_import(filepath={str(mesh_path)!r})"
        if ext == ".obj"
        else f"bpy.ops.import_scene.gltf(filepath={str(mesh_path)!r})"
    )
    py_code = f"""
import bpy, json, math, numpy as np
from mathutils import Vector

bpy.ops.wm.read_factory_settings(use_empty=True)
{import_stmt}
bpy.context.view_layer.update()

meshes = [o for o in bpy.data.objects if o.type == 'MESH']
all_pts = []
for m in meshes:
    for v in m.data.vertices:
        p = m.matrix_world @ v.co
        all_pts.append([p.x, p.y, p.z])
pts = np.array(all_pts, dtype=np.float32)
mn, mx = pts.min(axis=0), pts.max(axis=0)
center = (mn + mx) * 0.5
size = mx - mn
max_dim = float(max(size[0], size[1], size[2], 0.01))

# Setup clean studio lighting & front-3/4 camera matching /tube3d
scene = bpy.context.scene
scene.render.engine = 'BLENDER_EEVEE'
scene.render.resolution_x = 768
scene.render.resolution_y = 768
scene.render.filepath = {str(out_png)!r}
scene.world = bpy.data.worlds.new('QAWorld')
scene.world.use_nodes = True
bg = scene.world.node_tree.nodes.get('Background')
if bg: bg.inputs[0].default_value = (0.04, 0.04, 0.05, 1.0)

cam_data = bpy.data.cameras.new('QACam')
cam_data.lens = 55
cam = bpy.data.objects.new('QACam', cam_data)
bpy.context.collection.objects.link(cam)
scene.camera = cam
dist = max_dim * 2.15
cam.location = Vector((center[0] - dist * 0.25, center[1] - dist * 0.96, center[2] + max_dim * 0.12))
direction = Vector((center[0], center[1], center[2])) - cam.location
cam.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()

for name, loc, energy in [
    ('Key', (center[0] + max_dim, center[1] - max_dim * 2, center[2] + max_dim * 1.5), 240.0),
    ('Fill', (center[0] - max_dim * 1.5, center[1] - max_dim, center[2] + max_dim), 110.0),
]:
    ld = bpy.data.lights.new(name, type='AREA')
    ld.energy = energy
    ld.size = max_dim * 1.2
    lo = bpy.data.objects.new(name, ld)
    lo.location = Vector(loc)
    lo.rotation_euler = (Vector(center) - lo.location).to_track_quat('-Z', 'Y').to_euler()
    bpy.context.collection.objects.link(lo)

bpy.ops.render.render(write_still=True)
metrics = {{
    'verts': int(len(pts)),
    'bounds_min': [round(float(x), 4) for x in mn],
    'bounds_max': [round(float(x), 4) for x in mx],
    'size': [round(float(x), 4) for x in size],
    'aspect_hw': round(float(size[2] / max(0.01, size[0])), 3),
}}
open({str(metrics_json)!r}, 'w').write(json.dumps(metrics, indent=2))
"""
    subprocess.run(
        [BLENDER_BIN, "--factory-startup", "-b", "--python-expr", py_code],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if metrics_json.is_file():
        return json.loads(metrics_json.read_text(encoding="utf-8"))
    return {}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate an explicit 3D pose reference GLB via Tencent TokenHub API")
    ap.add_argument("--image", required=True, help="Pose reference image path (e.g. Nano Banana ramen reference)")
    ap.add_argument("--pose", required=True, help="Pose slug (e.g. eat_ramen, wave_greeting)")
    ap.add_argument("--out-dir", required=True, help="Output folder for reference GLB & render")
    ap.add_argument("--model", default="hy-3d-express", help="TokenHub 3D model (default: hy-3d-express for fast pose refs, or hy-3d-3.6)")
    args = ap.parse_args(argv)

    res = generate_tencent_pose_glb(
        pathlib.Path(args.image),
        args.pose,
        pathlib.Path(args.out_dir),
        model=args.model,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
