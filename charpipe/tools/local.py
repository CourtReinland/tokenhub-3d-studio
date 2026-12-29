"""Local zero-cost self-check / repair tools."""

from __future__ import annotations

import os

from .base import Tool, ToolSpec


class LocalSelfcheck(Tool):
    spec = ToolSpec(
        id="local.selfcheck",
        title="Local self-check + bounded repair",
        maker="CharPipe (this repo)",
        license_note="Same as this repository",
        where="local",
        cost="none",
        capabilities=["tube_limbs", "skin_weights", "deformation_rom", "likeness", "repair_if_improves"],
        inputs=["glb", "ref_images?", "reference_model?"],
        outputs=["qa_report", "repaired_glb", "sheet", "video"],
        notes="Reference models stay on disk. Repairs kept only if score improves.",
    )

    def available(self) -> dict:
        return {"available": True, "renderer": "software_raster"}

    def run(self, inputs, ctx):
        from ..selfcheck import run_selfcheck
        glb = inputs.get("glb") or ""
        out_dir = inputs.get("out_dir") or ctx.get("out_dir")
        if not glb or not out_dir:
            return {"ok": False, "status": "not_run", "reason": "need glb and out_dir"}
        report = run_selfcheck(
            glb,
            out_dir,
            ref_images=inputs.get("ref_images") or ctx.get("ref_images"),
            reference_model=inputs.get("reference_model") or ctx.get("reference_model"),
            bone_map=inputs.get("bone_map") or ctx.get("bone_map"),
            bone_map_file=inputs.get("bone_map_file") or ctx.get("bone_map_file"),
            max_repair_iters=int(inputs.get("max_repair_iters") or 2),
            apply_repair=not inputs.get("no_repair"),
        )
        return {
            "ok": True,
            "status": report.get("status"),
            "report": report,
            "glb": (report.get("artifacts") or {}).get("repaired_glb"),
            "score": report.get("score"),
            "repair_kept": report.get("repair_kept"),
        }


class LocalRaster(Tool):
    spec = ToolSpec(
        id="local.raster",
        title="Software silhouette raster",
        maker="CharPipe (this repo)",
        license_note="Same as this repository",
        where="local",
        cost="none",
        capabilities=["silhouette"],
        inputs=["positions", "indices"],
        outputs=["mask"],
    )

    def available(self) -> dict:
        return {"available": True}

    def run(self, inputs, ctx):
        from ..raster import raster_mesh
        return {"ok": True, "status": "PASS", "result": raster_mesh(inputs["positions"], inputs["indices"], view=inputs.get("view") or "front")}


TOOLS = [LocalSelfcheck(), LocalRaster()]
