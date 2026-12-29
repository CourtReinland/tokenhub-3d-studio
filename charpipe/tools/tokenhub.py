"""TokenHub stage adapters. Paid. Submit is never retried."""

from __future__ import annotations

from .base import Tool, ToolSpec


class _TokenHubStage(Tool):
    stage = ""
    spec = ToolSpec(
        id="tokenhub._",
        title="TokenHub",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API; key stays in ~/.hy3d_studio.json",
        where="remote",
        cost="credits",
        capabilities=[],
        inputs=["payload"],
        outputs=["task"],
        remote_opt_in=True,
        notes="Paid. Automatic submit retries are off. Images may be posted to TokenHub's required HTTPS image hosts.",
    )

    def available(self) -> dict:
        from ..config import studio_api_key
        key = studio_api_key()
        if key:
            return {"available": True, "reason": None, "key_source": "env_or_studio_config"}
        return {
            "available": False,
            "reason": "No TokenHub key in TOKENHUB_API_KEY or ~/.hy3d_studio.json",
        }

    def run(self, inputs, ctx):
        from .base import allow_remote
        if not allow_remote(ctx) and not ctx.get("allow_tokenhub"):
            return {
                "ok": False,
                "status": "not_run",
                "reason": "TokenHub is a paid remote API. Pass allow_tokenhub in the recipe context (CLI pipeline run already does).",
            }
        from ..pipeline import PipelineError, ensure_stage_handoff, run_stage, spent_credits
        client = ctx.get("client")
        project_dir = ctx.get("project_dir") or inputs.get("project_dir")
        if not client:
            from ..client import TokenHubClient
            from ..config import studio_api_key, studio_host
            key = studio_api_key()
            if key:
                client = TokenHubClient(studio_host(), key)
        if not client or not project_dir:
            return {"ok": False, "status": "not_run", "reason": "need TokenHub client and project_dir"}
        req = dict(inputs.get("req") or {})
        if inputs.get("model"):
            req.setdefault("model", inputs.get("model"))
        try:
            req = ensure_stage_handoff(
                project_dir, self.stage, req,
                allow_public_upload=bool(ctx.get("allow_public_upload")),
                local_url=inputs.get("file_url") or inputs.get("url") or "",
            )
        except PipelineError as e:
            return {"ok": False, "status": "not_run", "reason": str(e)}
        rec = run_stage(
            project_dir, self.stage, req, client,
            credit_cap=int(ctx.get("credit_cap") or 0),
            spent=spent_credits(project_dir),
            poll=not inputs.get("no_poll"),
            downloader=ctx.get("downloader"),
            sleep=float(ctx["sleep"]) if ctx.get("sleep") is not None else 5,
        )
        rec["ok"] = rec.get("status") in ("completed", "queued", "in_progress", "resuming")
        return rec


class TokenHubGenerate(_TokenHubStage):
    stage = "generate"
    spec = ToolSpec(
        id="tokenhub.generate",
        title="TokenHub generate",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API",
        where="remote",
        cost="credits",
        capabilities=["image_to_3d"],
        inputs=["images", "model"],
        outputs=["glb_url", "task_id"],
        remote_opt_in=True,
        notes="Paid. Submit never retried.",
    )


class TokenHubRetopo(_TokenHubStage):
    stage = "retopo"
    spec = ToolSpec(
        id="tokenhub.retopo",
        title="TokenHub retopology",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API",
        where="remote",
        cost="credits",
        capabilities=["retopo"],
        inputs=["previous_url"],
        outputs=["glb_url", "task_id"],
        remote_opt_in=True,
    )


class TokenHubRigCheck(_TokenHubStage):
    stage = "rig_check"
    spec = ToolSpec(
        id="tokenhub.rig_check",
        title="TokenHub rig check",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API",
        where="remote",
        cost="credits",
        capabilities=["rig_preflight"],
        inputs=["previous_url"],
        outputs=["task_id"],
        remote_opt_in=True,
    )


class TokenHubRig(_TokenHubStage):
    stage = "rig"
    spec = ToolSpec(
        id="tokenhub.rig",
        title="TokenHub rig",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API",
        where="remote",
        cost="credits",
        capabilities=["auto_rig"],
        inputs=["previous_url"],
        outputs=["glb_url", "task_id"],
        remote_opt_in=True,
    )


class TokenHubAnimate(_TokenHubStage):
    stage = "animate"
    spec = ToolSpec(
        id="tokenhub.animate",
        title="TokenHub animate",
        maker="Tencent Cloud TokenHub",
        license_note="Commercial API",
        where="remote",
        cost="credits",
        capabilities=["clip_from_rig_task_id"],
        inputs=["rig_task_id"],
        outputs=["glb_url", "task_id"],
        remote_opt_in=True,
        notes="Chains by rig task id, not a URL.",
    )


TOOLS = [
    TokenHubGenerate(),
    TokenHubRetopo(),
    TokenHubRigCheck(),
    TokenHubRig(),
    TokenHubAnimate(),
]
