"""Workbench registry: every adapter behind one list."""

from __future__ import annotations

from .angelo import TOOLS as ANGELO
from .blender import TOOLS as BLENDER
from .local import TOOLS as LOCAL
from .tokenhub import TOOLS as TOKENHUB

_ALL = list(LOCAL) + list(TOKENHUB) + list(ANGELO) + list(BLENDER)
_BY_ID = {t.spec.id: t for t in _ALL}


def list_tools():
    return list(_ALL)


def get_tool(tool_id: str):
    return _BY_ID.get(tool_id)


def doctor() -> dict:
    rows = []
    for t in _ALL:
        avail = t.available()
        rows.append({
            "id": t.spec.id,
            "title": t.spec.title,
            "maker": t.spec.maker,
            "where": t.spec.where,
            "cost": t.spec.cost,
            "license": t.spec.license_note,
            "capabilities": t.spec.capabilities,
            "inputs": t.spec.inputs,
            "outputs": t.spec.outputs,
            "available": bool(avail.get("available")),
            "availability": avail,
            "notes": t.spec.notes,
            "remote_opt_in": t.spec.remote_opt_in,
        })
    return {
        "tools": rows,
        "n_available": sum(1 for r in rows if r["available"]),
        "n_total": len(rows),
        "safety": {
            "reference_models_never_leave_the_machine": True,
            "remote_requires_CHARPIPE_ALLOW_REMOTE": True,
            "angelo_agent_llm": "Bring your own ChatGPT/Claude/local key. Lite CLI uses zero LLM. We do not spend it.",
        },
    }
