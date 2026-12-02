"""Tool action — runs a user-defined Pike tool from a workflow step.

Looks up the tool by id, renders the input mapping through the workflow
template (so `{{record.col}}` / `{{context.key}}` tokens resolve), invokes
`tool_service.run_tool_code` with the app-scoped secrets bag, and stores
the tool's return value in context under `result_key`.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select

from app.workflow.loop_state import snapshot_context
from app.core.logger import get_logger
from app.models.tool import Tool
from app.services.tool_service import run_tool_code
from app.workflow.template import render as _render

logger = get_logger(__name__)


def _render_value(v: Any, record: dict, context: dict) -> Any:
    """Apply template rendering to leaf strings; pass other JSON values through."""
    if isinstance(v, str):
        return _render(v, record, context)
    if isinstance(v, dict):
        return {k: _render_value(vv, record, context) for k, vv in v.items()}
    if isinstance(v, list):
        return [_render_value(x, record, context) for x in v]
    return v


# `{{ ... }}` left in a value after rendering = a binding the engine couldn't
# resolve (the referenced key doesn't exist, or the path used spaces/list indices
# the template engine doesn't support). Passing that literal on to the tool gives
# confusing downstream errors (e.g. "invalid base64 data" from an LLM call), so we
# surface it here instead.
_UNRESOLVED_RE = re.compile(r"\{\{.*?\}\}")


def _find_unresolved(obj: Any, _key: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        for tok in _UNRESOLVED_RE.findall(obj):
            out.append(f"{_key}: {tok}" if _key else tok)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.extend(_find_unresolved(v, str(k)))
    elif isinstance(obj, list):
        for x in obj:
            out.extend(_find_unresolved(x, _key))
    return out


async def tool_action(action_config: dict, record: dict, context: dict, db) -> dict:
    """Run a Pike tool and store its result in context.

    action_config:
      tool_id      – id of the Tool to run [required]
      input        – dict of `{input_field_name: value-or-template-string}`
                     mapped to the tool's input_schema. String values are
                     rendered through the workflow template.
      result_key   – context key to store the tool result (default: tool_result)
    """
    tool_id = (action_config.get("tool_id") or "").strip()
    if not tool_id:
        raise ValueError("Tool: tool_id is required")

    tool = (await db.execute(select(Tool).where(Tool.id == tool_id))).scalar_one_or_none()
    if tool is None:
        raise RuntimeError(f"Tool: tool {tool_id!r} not found")

    raw_input = action_config.get("input") or {}
    if not isinstance(raw_input, dict):
        raise ValueError("Tool: 'input' must be an object")
    rendered_input = _render_value(raw_input, record, context)

    unresolved = _find_unresolved(rendered_input)
    if unresolved:
        raise ValueError(
            f"Tool {tool.name!r}: input has unresolved templates {unresolved}. "
            "The referenced key doesn't exist in the record/context. Workflow tokens "
            "use keys WITHOUT spaces and only traverse dicts — e.g. "
            "{{context.image_base64}} (a context key your earlier step set), not a "
            "step's display label and not list indexes like {{context.items.0.x}}."
        )

    result_key = (action_config.get("result_key") or "tool_result").strip()
    app_id = context.get("_app_id") if context else None

    # Per-node runtime: Auto (no runtime_id) runs inline on the backend; a named
    # runtime executes the tool's code on that worker. We offload by suspending
    # the run (the existing __pause__ machinery) and enqueuing a tool-exec job;
    # the runtime posts the result back, which resumes the run (resume_after_tool).
    runtime_id = (action_config.get("runtime_id") or "").strip()
    if runtime_id and not tool.is_system:
        from app.models.runtime import Runtime
        from app.services.tool_test_service import ToolTestService

        runtime = (
            await db.execute(select(Runtime).where(Runtime.id == runtime_id))
        ).scalar_one_or_none()
        if runtime is None:
            raise RuntimeError(f"Tool {tool.name!r}: selected runtime no longer exists")
        if runtime.status != "online":
            raise RuntimeError(
                f"Tool {tool.name!r}: runtime '{runtime.name}' is offline. "
                "Start the runtime worker, or set this node's runtime to Auto."
            )

        job = await ToolTestService(db).enqueue(
            app_id=app_id,
            tool_id=tool_id,
            runtime_id=runtime_id,
            code=tool.code or "",
            input_data=rendered_input,
            requested_by=None,
            purpose="workflow",
            run_id=context.get("_run_id"),
            step_id=context.get("_current_step_id"),
            workflow_id=context.get("_workflow_id"),
            result_key=result_key,
            resume_step_id=context.get("_next_step_id"),
            context_snapshot=snapshot_context(context),  # incl. loop position — see loop_state.py
            record_snapshot=record,
        )
        logger.info("tool_action: offloaded to runtime", tool=tool.name, runtime=runtime.name, job_id=job.id)
        return {
            "__pause__": "wait_for_tool",
            "tool_job_id": job.id,
            "logs": f"Tool: {tool.name} — dispatched to runtime '{runtime.name}', awaiting result.",
        }

    # run_tool_code returns {"result", "logs"} on success and RAISES on failure
    # (with the captured logs attached to the exception as `.logs`). So a normal
    # return means success; re-raise on error so the workflow step is marked
    # failed, surfacing the tool name + message + logs. (PITAI-283: the old
    # code gated on result["ok"], which run_tool_code never returns, so every
    # successful tool run was reported as a failure.)
    try:
        result = await run_tool_code(tool.code or "", rendered_input, app_id=app_id)
    except Exception as exc:
        logs = getattr(exc, "logs", "") or ""
        raise RuntimeError(f"Tool {tool.name!r} failed: {exc}\n{logs}".rstrip()) from exc

    context[result_key] = result.get("result")

    snippet_src = result.get("result")
    try:
        snippet = json.dumps(snippet_src, default=str)[:400]
    except Exception:
        snippet = str(snippet_src)[:400]

    logger.info("tool_action: completed", tool=tool.name, result_key=result_key)
    return {
        "logs": (
            f"Tool: {tool.name}\n"
            f"Result stored in context['{result_key}']:\n{snippet}"
            + ("…" if snippet_src is not None and len(str(snippet_src)) > 400 else "")
            + (f"\n\n{result.get('logs')}" if result.get("logs") else "")
        )
    }
