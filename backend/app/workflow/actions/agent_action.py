"""AI Agent action — calls the app's LLM with a prompt and stores the response.

The provider and its credential are looked up per-app from the
`app_integrations` table (Anthropic or Azure AI Foundry — see `app.llm`). Apps
with no AI integration raise RuntimeError at execution time — there is no
platform-key fallback.
"""
from __future__ import annotations

import json
import re
from types import SimpleNamespace
from typing import Any

from app.core.errors import PikeException
from app.core.logger import get_logger
from app.llm import FAST, resolve_llm, response_text

logger = get_logger(__name__)

from app.workflow.attachments import file_attachments, grounding_context  # noqa: E402
from app.workflow.template import describe_value, lookup_path  # noqa: E402
from app.workflow.template import render as _render  # noqa: E402,F401


def _resolve_attachments(spec: Any, record: dict, context: dict) -> list[dict]:
    """The files named by the step's `attachments` paths.

    A configured path that finds no file FAILS the step: run on without it and
    the model answers from nothing — as it did when it reported "the PDF has no
    readable text" for a file it was never shown.
    """
    if not spec:
        return []
    paths = spec if isinstance(spec, list) else [spec]
    files: list[dict] = []
    for path in paths:
        if not isinstance(path, str) or not path.strip():
            continue
        value = lookup_path(path, record, context)
        found = file_attachments(value, label=path.strip().strip("{} ").split(".")[-1] or "attachment")
        if not found:
            raise RuntimeError(
                f"Agent: attachments path {path!r} resolved to {describe_value(value)}, "
                "not a file. Point it at the step output holding the document "
                "(a dict with base64 data, a data URI, or bare base64)."
            )
        files.extend(found)
    return files


def continue_message(done: list[str], pending: list[str]) -> str:
    """What a paused agent is told to pick up from — the workflow twin of the
    chat's Continue button (`buildContinueMessage` in agentChatKit.ts)."""
    lines = ["Continue the previous task — do not redo finished work."]
    if done:
        lines += ["", "Already done:", *(f"- {d}" for d in done)]
    if pending:
        lines += ["", "Still pending:", *(f"- {p}" for p in pending)]
    return "\n".join(lines)


def paused_error(agent: Any, result: Any, continued: int) -> str:
    """The step's failure when the agent still could not finish: why it
    stopped, which setting governs that, and what was left — instead of the
    old "Agent paused before finishing: unknown remaining work"."""
    from app.services.agent_loop_service import _MAX_ITERATIONS_DEFAULT, _output_ceiling

    name = getattr(agent, "name", None) or "The agent"
    after = (f" after {continued} automatic continue{'s' if continued != 1 else ''}"
             if continued else "")
    if result.pause_reason == "max_tokens":
        why = (
            f"Agent '{name}' stopped before finishing{after}: its reply hit the agent's "
            f"Max Tokens limit ({_output_ceiling(agent)} tokens). Raise Max Tokens on the "
            "Agents page (32000 is a safe ceiling), ask for less in one step, or allow more "
            "continues on this step."
        )
    elif result.pause_reason == "hop_limit":
        why = (
            f"Agent '{name}' stopped before finishing{after}: it used all "
            f"{_MAX_ITERATIONS_DEFAULT} tool rounds in a turn. Split the work across steps "
            "or allow more continues on this step."
        )
    else:
        why = f"Agent '{name}' stopped before finishing{after} ({result.pause_reason or 'no reason given'})."
    parts = [why]
    if result.done_items:
        parts.append("Done: " + "; ".join(result.done_items))
    parts.append("Still to do: " + ("; ".join(result.pending_items) or "the agent did not say"))
    return " ".join(parts)


async def agent_action(action_config: dict, record: dict, context: dict, db) -> dict:
    """Call Claude with a rendered prompt and store the response in context.

    action_config:
      agent_id      – optional: a saved Agent (from the Agents page) to run with
                      its own system prompt + attached tools. When set, `model`
                      / `system_prompt` come from the agent and are ignored here.
      prompt        – user message ({{field}} tokens supported) [required]
      system_prompt – optional system instructions (raw-LLM mode only)
      model         – model ID (raw-LLM mode only; defaults to the provider's
                      fast tier, and is ignored on Azure, which routes by
                      deployment)
      max_tokens    – max response tokens (default: 2048; raw-LLM mode — a saved
                      agent uses its own Max Tokens)
      continue_on_pause – saved-agent mode: how many times the step continues an
                      agent that ran out of room before failing (default 2, 0–5)
      result_key    – context key to store the response (default: agent_response)
      parse_json    – if true, try to parse the response as JSON
      attachments   – optional path, or list of paths, to files in the run
                      context (`{{context.invoice_file}}`, `attachment.file`, …)
                      sent to the model as documents/images it can read — a
                      scanned PDF included. A file is a dict holding base64
                      (`data` / `content_base64` / `base64` …, with an optional
                      name and mime type), a data URI, or bare base64.
    """
    prompt = _render(action_config.get("prompt", ""), record, context).strip()
    if not prompt:
        raise ValueError("Agent: prompt is required")

    system_prompt = _render(action_config.get("system_prompt", ""), record, context).strip()
    model = (action_config.get("model") or "").strip()
    max_tokens = int(action_config.get("max_tokens") or 2048)
    result_key = (action_config.get("result_key") or "agent_response").strip()
    parse_json = bool(action_config.get("parse_json", False))

    app_id = context.get("_app_id") if context else None
    if not app_id:
        raise RuntimeError("Agent: workflow context is missing _app_id")

    files = _resolve_attachments(action_config.get("attachments"), record, context)
    attached_note = (
        "Attached: " + ", ".join(
            f"{f['name']} ({f['type']}, {max(1, len(f['data']) * 3 // 4 // 1024)} KB)" for f in files
        ) + "\n"
    ) if files else ""

    def _store(text: str) -> None:
        if parse_json:
            try:
                clean = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.DOTALL)
                context[result_key] = json.loads(clean)
            except Exception:
                context[result_key] = text
        else:
            context[result_key] = text

    # ── Saved-agent mode ──────────────────────────────────────────────────────
    # Run a custom Agent (its system prompt + attached tools + model) created on
    # the Agents page, using the rendered `prompt` as the user message.
    agent_id = (action_config.get("agent_id") or "").strip()
    if agent_id:
        from app.services.agent_service import AgentService
        from app.services.agent_loop_service import AgentLoopService

        agent, tools = await AgentService(db).get_agent_with_tools(agent_id)
        if not agent or (agent.app_id is not None and agent.app_id != app_id):
            raise RuntimeError(f"Agent: saved agent '{agent_id}' not found in this app")
        # Surface the record + non-internal context to the agent as grounding,
        # with files described rather than pasted: it is serialized into the
        # system prompt, and a document's base64 there is only cost and noise.
        # Inside a loop, the list being looped over is left out (loop_state.py).
        from app.workflow.loop_state import LOOP_STACK_KEY, without_loop_lists
        extra = {"record": record}
        if context:
            extra.update({k: v for k, v in context.items() if not k.startswith("_")})
        extra = without_loop_lists(extra, (context or {}).get(LOOP_STACK_KEY))
        # A turn that runs out of room (reply cut off at the agent's Max Tokens,
        # or every tool round used) comes back "paused" with what it did and
        # what is left. In chat the user clicks Continue; a workflow has nobody
        # to click, so the step continues itself — the same continue message,
        # with the earlier turns as history — up to `continue_on_pause` times.
        continues = max(0, min(int(action_config.get("continue_on_pause", 2) or 0), 5))
        grounding = grounding_context(extra)
        runtime_id = (action_config.get("runtime_id") or "").strip() or None
        history: list[Any] = []
        user_input = prompt
        in_tokens = out_tokens = 0
        continued = 0
        while True:
            result = await AgentLoopService(db).run(
                agent=agent, tools=tools, app_id=app_id, actor_id=None,
                user_input=user_input, extra_context=grounding,
                attachments=files or None, prior_history=history,
                runtime_id=runtime_id,
            )
            in_tokens += result.input_tokens
            out_tokens += result.output_tokens
            if result.status != "paused" or continued >= continues:
                break
            continued += 1
            history += [SimpleNamespace(role="user", content=user_input),
                        SimpleNamespace(role="assistant", content=result.response_text or "")]
            user_input = continue_message(result.done_items, result.pending_items)
            logger.info("agent_action: continuing a paused agent", agent_id=agent_id,
                        attempt=continued, reason=result.pause_reason)
        if result.status == "paused":
            raise RuntimeError(paused_error(agent, result, continued))
        text = result.response_text or ""
        _store(text)
        context["agent_input_tokens"] = in_tokens
        context["agent_output_tokens"] = out_tokens
        if continued:
            attached_note = f"{attached_note}\nContinued {continued} time(s) after running out of room.".strip()
        logger.info("agent_action: completed (saved agent)", agent_id=agent_id, result_key=result_key)
        snippet = text[:400]
        return {
            "logs": (
                f"Agent: {agent.name}  |  Tokens: {in_tokens} in / {out_tokens} out\n"
                f"{attached_note}\n"
                f"Response stored in context['{result_key}']:\n{snippet}" + ("…" if len(text) > 400 else "")
            )
        }

    # A misconfigured provider is a step failure, not an API error — the engine
    # records RuntimeError against the run, so keep that contract.
    try:
        llm = await resolve_llm(db, app_id)
    except PikeException as exc:
        raise RuntimeError(f"Agent: {exc.message}") from exc

    client = llm.client

    content: Any = prompt
    betas: list[str] = []
    if files:
        from app.services.attachment_parser import build_content_with_attachments
        content, betas = await build_content_with_attachments(
            prompt, files, llm=llm, db=db, app_id=app_id,
        )

    kwargs: dict = {
        "model": llm.model_for(FAST, requested=model or None),
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": content}],
    }
    if system_prompt:
        kwargs["system"] = system_prompt

    if betas:
        response = await client.beta.messages.create(betas=betas, **kwargs)
    else:
        response = await client.messages.create(**kwargs)
    text: str = response_text(response)

    _store(text)

    context["agent_input_tokens"] = response.usage.input_tokens
    context["agent_output_tokens"] = response.usage.output_tokens

    logger.info(
        "agent_action: completed",
        model=model,
        result_key=result_key,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
    )

    snippet = text[:400]
    return {
        "logs": (
            f"Model: {model}  |  "
            f"Tokens: {response.usage.input_tokens} in / {response.usage.output_tokens} out\n"
            f"{attached_note}\n"
            f"Response stored in context['{result_key}']:\n{snippet}"
            + ("…" if len(text) > 400 else "")
        )
    }
