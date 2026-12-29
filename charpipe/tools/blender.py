"""Optional local Blender import/inspect. Not Angelo; stock Blender if present."""

from __future__ import annotations

from .base import Tool, ToolSpec
from ..paths import blender_bin, blender_note


class BlenderImport(Tool):
    spec = ToolSpec(
        id="blender.import",
        title="Blender FBX/BLEND → GLB",
        maker="Blender Foundation (optional local install)",
        license_note="GPL-2.0-or-later; not vendored",
        where="local",
        cost="none",
        capabilities=["fbx_import", "blend_import"],
        inputs=["fbx|blend|obj|gltf"],
        outputs=["glb"],
        notes="Needed for FBX import and (via analyze.py) Workbench 5.x renders / ROM / anims. Stdlib covers topology without Blender.",
    )

    def available(self) -> dict:
        b = blender_bin()
        return {"available": bool(b), "path": b or None, "reason": None if b else blender_note()}

    def run(self, inputs, ctx):
        src = inputs.get("path") or inputs.get("glb") or ""
        if not src:
            return {"ok": False, "status": "not_run", "reason": "missing path"}
        b = blender_bin()
        if not b:
            return {"ok": False, "status": "not_run", "reason": blender_note()}
        from ..blender_backend import import_to_glb
        glb = import_to_glb(src)
        return {"ok": True, "status": "PASS", "glb": glb}


TOOLS = [BlenderImport()]
