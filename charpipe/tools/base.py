"""Small common tool interface for the character workbench.

Third-party tools (TokenHub, Angelo, Blender) are never vendored. Each adapter
exposes capabilities, an availability check, I/O, cost, where it runs, and a
license note. Remote calls require explicit opt-in; reference models never leave
this machine.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ToolSpec:
    id: str
    title: str
    maker: str
    license_note: str
    where: str  # "local" | "remote" | "local_or_remote"
    cost: str  # "none" | "credits" | "llm"
    capabilities: list
    inputs: list
    outputs: list
    remote_opt_in: bool = False
    notes: str = ""


class Tool:
    spec: ToolSpec

    def available(self) -> dict:
        raise NotImplementedError

    def run(self, inputs: dict, ctx: dict) -> dict:
        raise NotImplementedError


def strip_secret_env(env: dict) -> dict:
    out = {}
    for k, v in env.items():
        ku = k.upper()
        if "API_KEY" in ku or "TOKENHUB" in ku or "SECRET" in ku or "PASSWORD" in ku:
            continue
        out[k] = v
    return out


def allow_remote(ctx: dict) -> bool:
    """Anything sent off-box needs clear opt-in. Reference models never go remote."""
    if not ctx.get("allow_remote"):
        return False
    import os
    if os.environ.get("CHARPIPE_ALLOW_REMOTE") not in ("1", "true", "yes"):
        return False
    return True


def refuse_remote_reference(inputs: dict, ctx: dict) -> str:
    if inputs.get("reference_model") or ctx.get("reference_model"):
        return "Reference models never leave this machine."
    if not allow_remote(ctx):
        return "Remote/third-party send requires --allow-remote and CHARPIPE_ALLOW_REMOTE=1."
    return ""
