"""Multi-turn agent loop with server-side tool execution.

This is the engine the existing `AgentService.invoke()` was missing — it calls
Claude with the agent's tool descriptors, executes any tool_use blocks against
the database, feeds tool_result blocks back, and loops until Claude returns a
text-only reply.

Running out of room — the iteration ("hop") cap, or a reply truncated at the
output ceiling — is NOT an error. The turn ends `status="paused"` with
done/pending lists (see `_wrap_up`), the work so far is persisted, and the user
is offered a continue. Raising there used to strand the user with an app the
agent had already changed and no transcript of what happened.

Two tool execution paths:

  • **System tools** (`tool.is_system == True`): dispatched by tool name into
    the Python handler registry at [app/system_tools/registry.py]. Goes
    through the service layer (TableService, FormService, etc.) directly so
    handlers can use real DB sessions.

  • **User tools** (`tool.is_system == False`): executed via
    `run_tool_code(code, input_data)`, which runs the tool body as real
    Python (full builtins, unrestricted imports, network/filesystem) — same
    trust model as workflow Python steps.

`app_id` is always the value passed in from the route's path param — it is
never read from Claude's tool input JSON. This guarantees the agent can only
modify the app the user explicitly opened, even though system agents are
discoverable cross-app.

The loop has two public entry points that share all setup/finalize logic:
  • `run()`            — blocking; returns a LoopResult.
  • `run_streaming()`  — async generator; yields live `tokens` events (real
                         output-token counts from the Anthropic stream) then a
                         final `done` event. Powers the App Builder's live
                         token counter.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import PikeException
from app.core.logger import get_logger
from app.core.system_agents import SHARED_HISTORY_AGENT_IDS
from app.llm import FAST, LLM, SMART, resolve_llm
from app.llm.builder_model import get_override as _builder_model_override
from app.models.agent import Agent
from app.models.agent_chat_message import AgentChatMessage
from app.models.runtime import Runtime
from app.models.tool import Tool
from app.services.attachment_parser import build_content_with_attachments
from app.services import chat_attachments
from app.services.html_app_import import attachment_history_note
from app.workflow.attachments import grounding_context
from app.services.tool_service import run_tool_code

logger = get_logger(__name__)


# A full "build me an app" prompt routinely makes 30-50 tool calls — Claude
# typically does ~5 turns just to inspect/plan, then 1 turn per resource. 60
# gives comfortable headroom without letting a runaway loop burn unlimited
# tokens. Override per-call via AgentLoopService.run(max_iterations=...) for
# tests or higher-budget calls.
_MAX_ITERATIONS_DEFAULT = 60

# Rough English chars-per-token, used only to ESTIMATE the live token count from
# streamed content (Anthropic streams text continuously but reports exact
# output_tokens just once, at message end). The estimate is reconciled to the
# exact count when each message finishes, so the final number is always correct.
_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class _ToolFacts:
    """Plain copies of the `Tool` columns the loop reads while dispatching.

    Same hazard `_AgentFacts` exists for, one object further along: the
    name→tool map is built ONCE per turn and then read on every hop, so any
    rollback between hops expires those `Tool` rows and the next
    `tool.is_system` read becomes a lazy reload — IO outside a greenlet, i.e.
    MissingGreenlet.

    That used to be theoretical here because nothing in the loop rolled back.
    `_execute_tool` now does, on every failed tool, so these have to be plain
    values or fixing the aborted-transaction bug would simply move the crash.
    """
    id: str
    name: str
    is_system: bool
    code: str | None


def _tool_facts(tool: Tool) -> _ToolFacts:
    """Snapshot `tool` while its attributes are still loaded."""
    return _ToolFacts(
        id=tool.id,
        name=tool.name,
        is_system=bool(getattr(tool, "is_system", False)),
        code=getattr(tool, "code", None),
    )


def _safe_tool_name(tool: Tool | _ToolFacts) -> str:
    """Anthropic tool names must match ^[a-zA-Z0-9_-]{1,64}$."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", tool.name).strip("_") or f"tool_{tool.id[:8]}"
    return cleaned[:64]


@dataclass
class ToolInvocation:
    """One tool call executed during the loop, captured for audit + chat history."""
    tool_use_id: str
    tool_name: str
    input: dict
    output: Any = None
    error: str | None = None


@dataclass
class LoopResult:
    """Final outcome of a complete user turn (one or more Claude iterations)."""
    response_text: str
    tool_calls: list[ToolInvocation] = field(default_factory=list)
    input_tokens: int = 0
    # The part of `input_tokens` served from the prompt cache (billed at ~10%).
    cache_read_input_tokens: int = 0
    output_tokens: int = 0
    iterations: int = 0
    # Output tokens of the FINAL (reply-producing) turn only. This — not the
    # cumulative `output_tokens` summed across tool-loop turns — is what we
    # compare against the cap to detect a truncated reply.
    final_output_tokens: int = 0
    # stop_reason of the final turn ("end_turn", "max_tokens", "tool_use", …).
    stop_reason: str | None = None
    # "complete" when the agent produced a final answer; "paused" when the turn
    # ran out of room (hop cap, or a reply truncated at the output ceiling). A
    # paused turn is NOT an error — the work done so far is persisted and the
    # user is shown done/pending so they can ask to continue.
    # "interrupted" is the third state: the turn never produced a reply, either
    # because the provider failed or because the client disconnected. Its
    # checkpoint is persisted and the exception re-raised.
    status: str = "complete"
    # "hop_limit" | "max_tokens" | "provider_error" | "disconnected"
    pause_reason: str | None = None
    done_items: list[str] = field(default_factory=list)
    pending_items: list[str] = field(default_factory=list)


@dataclass
class _Prepared:
    """Everything resolved once per turn, shared by run() and run_streaming()."""
    llm: LLM
    client: Any
    messages: list[dict[str, Any]]
    name_to_tool: dict[str, _ToolFacts]
    anthropic_tools: list[dict[str, Any]]
    sys_prompt: str
    mcp_servers: list[Any]
    attachment_betas: list[str]
    # Per-app App Builder model choice, or None to use the provider default.
    builder_model: str | None = None


# Output ceiling sent to the model when the agent has no explicit setting.
# This is a SAFETY CEILING, not a budget the user manages: a build turn that
# emits a dozen parallel tool_use blocks needs real room, and a reply cut off
# at the cap is a truncation bug, not a message to show the user. Anthropic
# requires max_tokens on every request, hence a number rather than "unlimited".
_MAX_OUTPUT_TOKENS_DEFAULT = 32000

# Wrap-up call budget: two short lists, nothing more.
_WRAP_UP_MAX_TOKENS = 1000

# Markers the wrap-up turn is asked to emit, and the instruction that asks for
# them. Kept next to the parser so the two never drift apart.
_DONE_HEADER = "DONE:"
_PENDING_HEADER = "PENDING:"

_WRAP_UP_INSTRUCTION = (
    "\n\n---\nSTOP AND REPORT: you have run out of room for this turn — no more "
    "tool calls are possible. Do NOT continue working. Instead, tell the user "
    "exactly where things stand, in two labelled blocks and nothing else:\n"
    f"{_DONE_HEADER}\n"
    "- one short plain-English line per thing you actually finished\n"
    f"{_PENDING_HEADER}\n"
    "- one short plain-English line per thing still to do\n"
    "Describe what the user will see (\"Created the Orders table with 6 fields\"), "
    "not tool names. If nothing is left, write 'Nothing' under PENDING."
)


def _split_progress(text: str) -> tuple[list[str], list[str]]:
    """Parse a wrap-up reply into (done_items, pending_items).

    Tolerant by design — this runs on model output at the end of an already
    degraded turn, so anything unparseable must degrade to empty lists rather
    than raise. Lines are collected under whichever header was seen last;
    leading bullets/numbering are stripped. Text before the first header (a
    preamble like "Here's where I got to:") is ignored.
    """
    done: list[str] = []
    pending: list[str] = []
    bucket: list[str] | None = None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith(_DONE_HEADER):
            bucket = done
            line = line[len(_DONE_HEADER):].strip()
            if not line:
                continue
        elif upper.startswith(_PENDING_HEADER):
            bucket = pending
            line = line[len(_PENDING_HEADER):].strip()
            if not line:
                continue
        if bucket is None:
            continue
        item = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        # A lone "Nothing" is the prompt's own way of saying the list is empty.
        if item and item.lower().rstrip(".") != "nothing":
            bucket.append(item)
    return done, pending


def _items_from_tool_calls(tool_calls: list[ToolInvocation]) -> list[str]:
    """Fallback done-list built from what actually executed.

    Used when the wrap-up call fails or comes back without a DONE block — the
    card must never be blank when the app was demonstrably changed.
    """
    items: list[str] = []
    for tc in tool_calls:
        if tc.error:
            continue
        name = (tc.tool_name or "tool").split(".")[-1].replace("_", " ")
        label = tc.input.get("name") or tc.input.get("table_name") or tc.input.get("display_name")
        items.append(f"{name}: {label}" if isinstance(label, str) and label else name)
    # Same call repeated (e.g. add_field ×6) reads as noise — keep first-seen order.
    seen: set[str] = set()
    return [i for i in items if not (i in seen or seen.add(i))]


@dataclass(frozen=True)
class _AgentFacts:
    """Plain copies of the agent columns the loop reads after tools have run.

    A tool that fails part-way calls `db.rollback()` to get the session usable
    again, and rollback EXPIRES every instance in that session — including the
    `Agent` this turn was built from. (`expire_on_commit=False` is set on every
    sessionmaker, so commits are harmless; rollback is not covered by it.) The
    next read of `agent.model` then tries to reload the row, and an implicit
    reload inside an AsyncSession is IO outside a greenlet, which raises
    MissingGreenlet.

    The rollbacks that trigger it are recovery paths that deliberately swallow
    their error and continue — `record_service`'s workflow-enqueue failure and
    `builder_handlers`' default-view failure, for two. So the tool call still
    reports success, the loop keeps going, and the turn dies one hop later on
    an unrelated-looking line. That is how an app could gain ten tables and a
    hundred records while the chat showed nothing but "failed unexpectedly".

    Reading the columns once, before any tool can run, removes the reload
    entirely. Frozen because a fixed copy is the whole point: an agent's model
    and token ceiling must not change midway through its own turn.
    """
    id: str
    model: str | None
    max_tokens: int
    is_system: bool


def _agent_facts(agent: Agent) -> _AgentFacts:
    """Snapshot `agent` while its attributes are still loaded."""
    return _AgentFacts(
        id=agent.id,
        model=getattr(agent, "model", None),
        # Kept raw (not the resolved ceiling) so `_output_ceiling` stays the one
        # place that knows the default.
        max_tokens=getattr(agent, "max_tokens", 0) or 0,
        is_system=bool(getattr(agent, "is_system", False)),
    )


def _output_ceiling(agent: Agent | _AgentFacts) -> int:
    """Per-response output cap for this agent.

    An explicitly configured `max_tokens` wins (it's a real per-agent setting
    in the Agent Builder); otherwise the shared ceiling. Never 0 — Anthropic
    rejects a request without max_tokens.
    """
    configured = getattr(agent, "max_tokens", 0) or 0
    return configured if configured > 0 else _MAX_OUTPUT_TOKENS_DEFAULT


# First line of a persisted plan turn. It marks the message as a proposal for
# both readers: the model (history replay is text-only, so without it a plan
# reads as completed work) and the UI (which renders the latest tagged message
# as an approve/edit card).
PLAN_PREFIX = "[Plan — proposed, not yet built]"


# The read-only inspection a planning turn runs on the user's behalf, and the
# cap on how much of it we paste into the prompt (a 40-table app serialises to
# well under this; anything past it is tail detail the plan doesn't need).
_INSPECT_SCHEMA_TOOL = "ai_builder.inspect_schema"
_PLAN_CONTEXT_MAX_CHARS = 20000


def _planning_suffix(anthropic_tools: list[dict[str, Any]] | None, app_state: str | None = None) -> str:
    """The system suffix appended on a plan-only turn.

    A planning turn sends NO tools at all. Sending them with
    `tool_choice: {"type": "none"}` looked equivalent but isn't: the App
    Builder's own prompt opens with "ALWAYS call inspect_schema FIRST on every
    conversation turn", so with 60 tool schemas still in the request the model
    aims for a tool_use block it is forbidden to emit and answers with an empty
    text block — an empty plan card. Dropping `tools` removes the pull (and a
    large chunk of prompt), so the tool NAMES are restated here to keep the plan
    inside what the agent can actually do.
    """
    names = sorted({str(t.get("name")) for t in (anthropic_tools or []) if t.get("name")})
    scope = (
        "\nOnly plan things these capabilities can do: " + ", ".join(names) + "."
        if names else ""
    )
    # The inspection the model would have made itself, already made for it.
    state = (
        "\nThe app's CURRENT STATE, read from the live database moments ago, is below as "
        "JSON. This is the same data inspect_schema returns, so you are NOT planning blind "
        "— plan against it. Say nothing about being unable to see the app, and reuse the "
        "tables, pages and forms named here instead of proposing duplicates.\n"
        f"<app_state>\n{app_state}\n</app_state>"
        if app_state else
        "\nThe app's current state could not be read this turn, so say which existing "
        "resources your plan assumes and note that you will confirm them while building."
    )
    return (
        "\n\n---\nPLANNING MODE — this turn is a DRY RUN. You cannot call tools on this turn "
        "and nothing you say will change the app; you don't need tools, because the app's "
        "current state is included below. The rule about calling inspect_schema first does "
        "not apply here — ignore it and answer in text.\n"
        "The user has asked what you are about to do. Respond with a numbered list of 3–6 "
        "items describing each visible feature or change they will get — e.g. "
        "'1. Add a new table called Orders with Name, Status and Total fields', "
        "'2. Create a form so users can submit new requests', "
        "'3. Add a KPI card showing total active items'. "
        "Plain language a non-technical user can read and approve: no code, no tool names, "
        "no jargon, no questions back. Never reply with an empty message — if the request is "
        "vague, state the reasonable interpretation you would build."
        + scope
        + state
    )


def _provider_error(exc: BaseException) -> PikeException | None:
    """Translate an LLM provider failure into an error the user can act on.

    Nothing in the loop used to catch these, so a rate limit, a transient 529
    and an expired API key all reached the route's bare `except Exception` and
    rendered as the same sentence — "The agent stream failed unexpectedly" —
    with the real cause left in the server log. A `PikeException` is safe to
    show: the route already treats that branch as user-facing.

    Returns None for anything that is NOT a provider error, so a genuine bug in
    our own code keeps its traceback instead of being dressed up as an outage.
    """
    import anthropic
    import openai

    if isinstance(exc, (anthropic.APITimeoutError, openai.APITimeoutError)):
        return PikeException(
            code="AI_PROVIDER_TIMEOUT",
            message="The AI provider took too long to respond. Try again.",
            status_code=504,
        )
    if isinstance(exc, (anthropic.APIConnectionError, openai.APIConnectionError)):
        return PikeException(
            code="AI_PROVIDER_UNREACHABLE",
            message="Couldn't reach the AI provider. Check network access and try again.",
            status_code=503,
        )
    if not isinstance(exc, (anthropic.APIStatusError, openai.APIStatusError)):
        return None

    status = getattr(exc, "status_code", None) or 0
    if status in (401, 403):
        return PikeException(
            code="AI_PROVIDER_AUTH",
            message=(
                "The AI provider rejected this app's API key. Check the AI Provider "
                "integration in App Settings."
            ),
            status_code=502,
        )
    if status == 429:
        return PikeException(
            code="AI_PROVIDER_RATE_LIMIT",
            message=(
                "The AI provider is rate-limiting this key. Wait a moment and try "
                "again, or raise the account's limits."
            ),
            status_code=429,
        )
    if status == 400:
        # The provider's own 400 text is the actionable part ("prompt is too
        # long: 250123 tokens > 200000"), and it describes OUR request rather
        # than anything about their infrastructure — safe and useful to show.
        return PikeException(
            code="AI_PROVIDER_REQUEST_REJECTED",
            message=f"The AI provider rejected the request: {_provider_detail(exc)}",
            status_code=502,
        )
    if status >= 500:
        # 529 is Anthropic's "overloaded" — a capacity signal, not a bug here.
        return PikeException(
            code="AI_PROVIDER_OVERLOADED",
            message=(
                "The AI provider is overloaded or unavailable right now "
                f"(HTTP {status}). Try again in a moment."
            ),
            status_code=503,
        )
    return PikeException(
        code="AI_PROVIDER_ERROR",
        message=f"The AI provider returned an error (HTTP {status}): {_provider_detail(exc)}",
        status_code=502,
    )


def _provider_detail(exc: BaseException) -> str:
    """The provider's own error text, trimmed to one readable line."""
    body = getattr(exc, "body", None)
    detail = ""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            detail = str(err.get("message") or "")
    detail = detail or str(exc)
    detail = " ".join(detail.split())
    return detail[:300] if detail else "no detail given"


def _format_checkpoint(result: LoopResult, reason: str) -> str:
    """Render the paused turn as the text persisted to chat history.

    History is replayed to the model as TEXT ONLY (see `_prepare`), so this
    string is what a later "continue" turn actually sees — it has to read as a
    self-contained status report, not as UI scaffolding.
    """
    lead = {
        "hop_limit": "I've paused — this turn hit its step limit before everything was done.",
        "max_tokens": "I've paused — my reply was getting too long to finish in one turn.",
        # No wrap-up call is possible here: the provider is the thing that
        # failed, so the done-list is reconstructed from what actually ran.
        "provider_error": "I stopped early — the connection to the model failed partway "
                          "through this turn, so I couldn't finish.",
        # The browser went away (refresh, closed tab, or Stop). Worded without
        # blame in either direction because the model reads this back on the
        # next turn and must not conclude the work itself went wrong.
        "disconnected": "I stopped early — this turn was interrupted before it finished "
                        "(the page was refreshed or closed, or you pressed Stop).",
    }.get(reason, "I stopped early and couldn't finish this turn.")
    parts = [lead]
    if result.done_items:
        parts.append("\nDone so far:\n" + "\n".join(f"• {i}" for i in result.done_items))
    if result.pending_items:
        parts.append("\nStill to do:\n" + "\n".join(f"• {i}" for i in result.pending_items))
    parts.append("\nAsk me to continue and I'll pick up from here.")
    return "\n".join(parts)


# Strong references to in-flight detached checkpoint writers. asyncio holds only
# a weak reference to a running task, so a task nothing else refers to can be
# collected mid-await — and this is the one write we cannot afford to drop.
_checkpoint_writers: set[asyncio.Task] = set()


async def _write_checkpoint_detached(
    facts: _AgentFacts,
    app_id: str,
    actor_id: str | None,
    user_input: str,
    result: LoopResult,
    session_id: str | None,
) -> None:
    """Persist an interrupted turn on a session of its own, and commit it.

    The request's session is unusable for this. When the client disconnects,
    Starlette cancels the request's task group, so every remaining `await` on
    that task raises `CancelledError` again the moment it reaches a checkpoint —
    and `get_db`'s teardown catches `Exception`, not `BaseException`, so it skips
    its commit and falls through to `session.close()`, which rolls back. A write
    made there would be cancelled, and if it somehow completed it would be rolled
    back anyway.

    So this runs on a fresh session in a task the request's cancel scope does not
    own, and does its own commit.
    """
    from app.db.routing import (
        close_data_sessions,
        commit_data_sessions,
        rollback_data_sessions,
    )
    from app.db.session import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            writer = AgentLoopService(session)
            # `_persist_and_audit` reads the agent only through `_facts_for`, so
            # the snapshot is all it needs — the ORM `Agent` belongs to the dead
            # request's session and must not be touched from here.
            writer._facts = facts
            try:
                await writer._persist_and_audit(
                    None, app_id, actor_id, user_input, result, session_id,  # type: ignore[arg-type]
                )
                await commit_data_sessions(session)
                await session.commit()
            except Exception:
                await rollback_data_sessions(session)
                await session.rollback()
                raise
            finally:
                await close_data_sessions(session)
    except Exception:  # noqa: BLE001 — a lost checkpoint must not take the server with it
        logger.exception(
            "agent_loop: could not persist the interrupted turn after a disconnect",
            agent_id=facts.id, app_id=app_id,
        )


class AgentLoopService:
    def __init__(self, db: AsyncSession):
        self.db = db
        # Set by run()/run_streaming() before the first tool can commit. None
        # when a helper is driven directly (unit tests), in which case the
        # helpers fall back to reading the ORM object.
        self._facts: _AgentFacts | None = None

    def _facts_for(self, agent: Agent) -> Agent | _AgentFacts:
        """The turn's snapshot, or the live object if there isn't one."""
        return self._facts or agent

    # ── Public entry points ────────────────────────────────────────────────

    async def run(
        self,
        agent: Agent,
        tools: list[Tool],
        app_id: str,
        actor_id: str | None,
        user_input: str,
        attachments: list[dict] | None = None,
        extra_context: dict[str, Any] | None = None,
        prior_history: list[AgentChatMessage] | None = None,
        session_id: str | None = None,
        max_iterations: int = _MAX_ITERATIONS_DEFAULT,
        runtime_id: str | None = None,
    ) -> LoopResult:
        """Run the full Claude-tool loop for a single user turn (blocking).

        `app_id` is the URL-scoped app id every system tool will operate on —
        it is NOT read from anything Claude returns. `runtime_id` (when set)
        offloads this run's USER-tool calls to that runtime.

        Running out of iterations is not an error: the result comes back with
        `status="paused"` and done/pending lists, and the work so far is
        persisted like any other turn.
        """
        self._runtime_id = runtime_id
        # Before any tool can run — see _AgentFacts.
        self._facts = _agent_facts(agent)
        prepared = await self._prepare(
            agent, tools, app_id, user_input, attachments, extra_context, prior_history,
        )
        # What this turn is saved as: the typed text plus a reference to any
        # HTML app or file it attached, which later turns can only learn from
        # history. Files are kept only for chat turns (an actor, saved history)
        # — a workflow step's files have no later turn to reach them.
        user_input += attachment_history_note(prepared.messages[-1]["content"])
        if actor_id:
            user_input += await chat_attachments.stage(self.db, app_id, attachments)
        messages = prepared.messages
        result = LoopResult(response_text="")

        try:
            for iteration in range(1, max_iterations + 1):
                result.iterations = iteration
                kwargs, betas = self._build_request_kwargs(prepared, messages, agent)
                if betas:
                    kwargs["betas"] = betas
                    response = await prepared.client.beta.messages.create(**kwargs)
                else:
                    response = await prepared.client.messages.create(**kwargs)

                self._account_turn(result, response)
                done, assistant_blocks, tool_uses, text_parts = self._collate_response(response)
                if done:
                    result.response_text = "\n".join(p for p in text_parts if p).strip()
                    if self._is_truncated(result, text_parts):
                        await self._wrap_up(prepared, messages, agent, result, "max_tokens")
                    break
                await self._execute_tools_turn(
                    messages, assistant_blocks, tool_uses, prepared.name_to_tool, app_id, actor_id, result,
                )
            else:
                await self._wrap_up(prepared, messages, agent, result, "hop_limit")
        except (asyncio.CancelledError, GeneratorExit):
            # Not an error — the caller went away. See `_checkpoint_disconnect`.
            self._checkpoint_disconnect(
                agent, app_id, actor_id, user_input, result, session_id,
            )
            raise
        except Exception as exc:
            translated = await self._fail_turn(
                agent, app_id, actor_id, user_input, result, session_id, exc,
            )
            if translated is exc:
                raise
            raise translated from exc

        await self._persist_and_audit(agent, app_id, actor_id, user_input, result, session_id)
        return result

    async def run_streaming(
        self,
        agent: Agent,
        tools: list[Tool],
        app_id: str,
        actor_id: str | None,
        user_input: str,
        attachments: list[dict] | None = None,
        extra_context: dict[str, Any] | None = None,
        prior_history: list[AgentChatMessage] | None = None,
        session_id: str | None = None,
        max_iterations: int = _MAX_ITERATIONS_DEFAULT,
        runtime_id: str | None = None,
        plan_only: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        """Like run(), but yields live progress events for the App Builder's
        token counter:

          {"type": "tokens", "input_tokens": int, "output_tokens": int}
              emitted repeatedly as the reply streams so the UI counter climbs.
              `output_tokens` is estimated from the streamed content as it
              arrives (Anthropic only reports the exact count at message end),
              then reconciled to the exact total when the message finishes.

          {"type": "done", "response": str, "input_tokens": int,
           "output_tokens": int, "tokens_used": int, "status": str,
           "pause_reason": str | None, "done_items": list[str],
           "pending_items": list[str], "plan_only": bool, "tool_calls": list}
              emitted once at the end with the final, exact totals. `status` is
              "complete" or "paused"; a paused turn carries the done/pending
              lists the UI shows with a Continue button.
        """
        self._runtime_id = runtime_id
        # Before any tool can run — see _AgentFacts.
        self._facts = _agent_facts(agent)
        prepared = await self._prepare(
            agent, tools, app_id, user_input, attachments, extra_context, prior_history,
        )
        # What this turn is saved as: the typed text plus a reference to any
        # HTML app or file it attached, which later turns can only learn from
        # history. Files are kept only for chat turns (an actor, saved history)
        # — a workflow step's files have no later turn to reach them.
        user_input += attachment_history_note(prepared.messages[-1]["content"])
        if actor_id:
            user_input += await chat_attachments.stage(self.db, app_id, attachments)
        messages = prepared.messages
        result = LoopResult(response_text="")
        # A plan is one text-only turn by construction (no tools), so there is
        # nothing for the loop to iterate on. The inspection it would have made
        # for itself is made here instead, so it plans against the real app.
        plan_context: str | None = None
        if plan_only:
            max_iterations = 1
            plan_context = await self._plan_context(tools, app_id, actor_id)

        try:
            for iteration in range(1, max_iterations + 1):
                result.iterations = iteration
                kwargs, betas = self._build_request_kwargs(
                    prepared, messages, agent, plan_only=plan_only, plan_context=plan_context,
                )
                # Output already locked in by previous (tool-loop) turns; the live
                # count = this base + the current turn's streaming output_tokens.
                base_output = result.output_tokens

                if betas:
                    stream_cm = prepared.client.beta.messages.stream(betas=betas, **kwargs)
                else:
                    stream_cm = prepared.client.messages.stream(**kwargs)

                async with stream_cm as stream:
                    # Anthropic reports exact `output_tokens` only once, in the
                    # message_delta near the end of each message — so we can't climb
                    # off real token counts mid-stream. Instead we estimate from the
                    # streamed content as it arrives (text deltas for replies,
                    # partial-JSON deltas while Claude writes tool calls), at
                    # ~_CHARS_PER_TOKEN chars/token. The exact count replaces the
                    # estimate at message end (message_delta) and again post-turn.
                    streamed_chars = 0
                    last_emit_est = -1
                    async for event in stream:
                        etype = getattr(event, "type", None)
                        if etype == "content_block_delta":
                            delta = getattr(event, "delta", None)
                            chunk = ""
                            if delta is not None:
                                chunk = getattr(delta, "text", None) or getattr(delta, "partial_json", None) or ""
                            if chunk:
                                streamed_chars += len(chunk)
                                est = streamed_chars // _CHARS_PER_TOKEN
                                if est != last_emit_est:
                                    last_emit_est = est
                                    yield {
                                        "type": "tokens",
                                        "input_tokens": result.input_tokens,
                                        "output_tokens": base_output + est,
                                    }
                        elif etype == "message_delta":
                            usage = getattr(event, "usage", None)
                            cur_out = getattr(usage, "output_tokens", None) if usage else None
                            if cur_out is not None:
                                yield {
                                    "type": "tokens",
                                    "input_tokens": result.input_tokens,
                                    "output_tokens": base_output + cur_out,
                                }
                    response = await stream.get_final_message()

                self._account_turn(result, response)
                # A definitive post-turn tick with the exact cumulative output.
                yield {
                    "type": "tokens",
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                }
                done, assistant_blocks, tool_uses, text_parts = self._collate_response(response)
                if done:
                    result.response_text = "\n".join(p for p in text_parts if p).strip()
                    if plan_only:
                        # Tag it so replay (and the reader) can't mistake a proposal
                        # for work already done — see PLAN_PREFIX. Tagged even when
                        # the model said nothing, so the UI still shows a plan card
                        # (its empty state) rather than a blank bubble.
                        result.response_text = f"{PLAN_PREFIX}\n{result.response_text}".rstrip()
                    # A plan is text-only by design — never treat it as truncated.
                    elif self._is_truncated(result, text_parts):
                        await self._wrap_up(prepared, messages, agent, result, "max_tokens")
                    break
                await self._execute_tools_turn(
                    messages, assistant_blocks, tool_uses, prepared.name_to_tool, app_id, actor_id, result,
                )
            else:
                await self._wrap_up(prepared, messages, agent, result, "hop_limit")
        except (asyncio.CancelledError, GeneratorExit):
            # The browser refreshed, closed, or pressed Stop. Starlette cancels
            # this request's task group on `http.disconnect`, which lands here —
            # on a `BaseException` the clause below cannot catch, which is why
            # this used to leave a changed app and an empty transcript.
            self._checkpoint_disconnect(
                agent, app_id, actor_id, user_input, result, session_id,
            )
            raise
        except Exception as exc:
            # The tools that already ran are committed; only the record of them
            # would be lost. `_fail_turn` writes that record before re-raising,
            # so a retry starts from what the app actually contains.
            translated = await self._fail_turn(
                agent, app_id, actor_id, user_input, result, session_id, exc,
            )
            if translated is exc:
                raise
            raise translated from exc

        # Plans are persisted too: they change nothing in the app, but a plan the
        # model can't see is a conversation it can't continue — refining one
        # ("make it simpler") only works if the previous plan is in the history.
        await self._persist_and_audit(agent, app_id, actor_id, user_input, result, session_id)
        yield {
            "type": "done",
            "response": result.response_text,
            "input_tokens": result.input_tokens,
            "cache_read_input_tokens": result.cache_read_input_tokens,
            "output_tokens": result.output_tokens,
            # FINAL turn's output tokens — the per-reply value the live counter
            # settles on (vs the cumulative output across tool-loop turns).
            "final_output_tokens": result.final_output_tokens,
            "tokens_used": result.input_tokens + result.output_tokens,
            "status": result.status,
            "pause_reason": result.pause_reason,
            "done_items": result.done_items,
            "pending_items": result.pending_items,
            # Lets the client render a plan card instead of a normal reply.
            "plan_only": plan_only,
            "tool_calls": [_invocation_to_json(tc) for tc in result.tool_calls],
        }

    # ── Shared turn helpers ─────────────────────────────────────────────────

    async def _prepare(
        self,
        agent: Agent,
        tools: list[Tool],
        app_id: str,
        user_input: str,
        attachments: list[dict] | None,
        extra_context: dict[str, Any] | None,
        prior_history: list[AgentChatMessage] | None,
    ) -> _Prepared:
        """Resolve the LLM client, tool descriptors, seeded message list,
        system prompt and MCP servers for a single user turn."""
        # ── Resolve the provider for THIS app (strict per-app scope) ──────
        # Anthropic or Azure AI Foundry, per the app's AI Provider integration.
        # Both clients speak the same message shape, so nothing below branches.
        llm = await resolve_llm(
            self.db, app_id, code="ANTHROPIC_NOT_CONFIGURED", status_code=500,
        )

        # ── Runtime gate (user agents that pin a runtime require it online) ─
        await self._enforce_runtime_gate(agent)

        # ── Build Anthropic tool descriptors ──────────────────────────────
        anthropic_tools, name_to_tool = self._build_tool_descriptors(tools)

        # ── Seed message list with prior history + this turn's user input ──
        #
        # IMPORTANT: only the assistant's final TEXT response is replayed, not
        # the tool_use blocks. We persist one rollup AgentChatMessage per turn
        # with the full tool_calls JSON for audit / UI display, but Anthropic's
        # API requires every tool_use block to be immediately followed by a
        # matching tool_result block in the next user message. Reconstructing
        # those intermediate (assistant→tool_result) message pairs from a
        # collapsed rollup is fragile, and Claude doesn't actually need to see
        # its own prior tool calls to continue — the text it produced already
        # summarized what it did. So we strip tool_use entirely on replay.
        #
        # Files attached on earlier turns of this conversation are rebuilt into
        # the user message that attached them (see `chat_attachments`), so a
        # follow-up turn still sees the spreadsheet its plan was made from.
        earlier_files = await chat_attachments.load_for_history(
            self.db, app_id, [m.content for m in prior_history or [] if m.role == "user"],
        )
        earlier_atts: list[dict] = []
        messages: list[dict[str, Any]] = []
        replay_betas: set[str] = set()
        for m in prior_history or []:
            content_for_msg: Any = m.content or ""
            if not content_for_msg:
                # Skip empty rollups (e.g. assistant turns that were tool_use-only
                # in the loop but produced no final text). They'd just confuse
                # Claude on replay.
                continue
            files = [earlier_files[i] for i in chat_attachments.file_ids(content_for_msg)
                     if i in earlier_files] if m.role == "user" else []
            if files:
                earlier_atts.extend(files)
                content_for_msg, replay_betas = await self._replay_user_content(
                    llm, app_id, content_for_msg, files, replay_betas,
                )
            messages.append({"role": m.role, "content": content_for_msg})

        # Build attachment-aware content. Large images/PDFs (> 5 MB) are
        # uploaded via the Files API inside this call; the returned `betas`
        # list carries any beta tokens we need on messages.create().
        client = llm.client
        user_content, attachment_betas = await build_content_with_attachments(
            user_input, attachments, llm=llm, db=self.db, app_id=app_id,
        )
        messages.append({"role": "user", "content": user_content})

        # Make the raw attachments available to system-tool handlers via the
        # registry contextvar — needed for the import_records_from_csv tool,
        # which reads the un-truncated bytes (not the text-summary Claude sees).
        # This turn's files come first, then earlier turns' newest first, so a
        # name attached twice resolves to the latest copy.
        try:
            from app.system_tools.registry import set_current_agent_id, set_current_attachments
            set_current_attachments(
                list(attachments or [])
                + [{**a, "earlier": True} for a in reversed(earlier_atts)]
            )
            # Lets system-tool handlers consult per-agent config (e.g. the
            # knowledge-base allow-list) for the agent driving this loop.
            set_current_agent_id(agent.id)
        except ImportError:
            pass

        # ── System prompt (with optional injected context) ────────────────
        sys_prompt = agent.system_prompt or ""
        if extra_context:
            sys_prompt = f"{sys_prompt}\n\nContext:\n{json.dumps(extra_context, default=str)}".strip()

        # Remote MCP servers attached to this agent (resolve auth tokens once).
        # Claude runs their tools server-side via the MCP connector — which is
        # an Anthropic feature with no Azure equivalent, so on Azure the agent
        # runs with its own tools only.
        mcp_servers = []
        if llm.supports_mcp:
            try:
                from app.services.mcp_server_service import McpServerService
                mcp_servers = await McpServerService(self.db).build_for_agent(agent.id, app_id)
            except Exception as exc:  # noqa: BLE001 — MCP must never break a plain agent run
                logger.warning("agent_loop: failed to build MCP servers", error=str(exc))
                mcp_servers = []

        return _Prepared(
            llm=llm,
            client=client,
            messages=messages,
            name_to_tool=name_to_tool,
            anthropic_tools=anthropic_tools,
            sys_prompt=sys_prompt,
            mcp_servers=mcp_servers,
            attachment_betas=sorted(set(attachment_betas or []) | replay_betas),
            # Only the App Builder reads this. A user agent carries its own
            # `model` column, so skip the two queries the lookup costs.
            builder_model=(
                await _builder_model_override(self.db, app_id)
                if getattr(agent, "is_system", False) else None
            ),
        )

    async def _replay_user_content(
        self, llm: LLM, app_id: str, text: str, files: list[dict], betas: set[str],
    ) -> tuple[list[dict] | str, set[str]]:
        """A saved user message rebuilt with the files it attached. Files that
        would need a Files API upload or external extraction to re-send are
        replaced by a note (tools still read them by name)."""
        inline = [f for f in files if chat_attachments.replays_inline(f, supports_pdf=llm.supports_pdf)]
        notes = [chat_attachments.not_resent_note(f) for f in files if f not in inline]
        try:
            content, extra = await build_content_with_attachments(text, inline, llm=llm)
        except Exception as exc:  # noqa: BLE001 — a bad old file must not break this turn
            logger.warning("agent_loop: could not replay earlier attachments",
                           app_id=app_id, error=str(exc))
            return text, betas
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        return notes + list(content), betas | set(extra)

    async def _plan_context(
        self, tools: list[Tool], app_id: str, actor_id: str | None,
    ) -> str | None:
        """Read-only snapshot of the app, for a planning turn's system prompt.

        A plan turn carries no tools, so the model can't call inspect_schema —
        and left to itself it answers "I can't see the app in planning mode",
        which makes a plan for an EXISTING app worthless. So the loop runs the
        inspection on its behalf. It is the one read-only handler and it ignores
        its input, so there is nothing here the model can steer.

        Gated on the agent actually having the tool attached: planning must
        never reveal an app the agent couldn't read while building.
        """
        if not any(getattr(t, "name", "") == _INSPECT_SCHEMA_TOOL for t in tools):
            return None
        try:
            from app.system_tools.registry import dispatch as system_dispatch
            snapshot = await system_dispatch(
                tool_name=_INSPECT_SCHEMA_TOOL, db=self.db, app_id=app_id,
                actor_id=actor_id, input_data={},
            )
        except Exception as exc:  # noqa: BLE001 - a plan without state still beats an error
            logger.warning("plan context: inspect_schema failed for app %s: %s", app_id, exc)
            return None
        text = json.dumps(snapshot, default=str, separators=(",", ":"))
        if len(text) > _PLAN_CONTEXT_MAX_CHARS:
            text = text[:_PLAN_CONTEXT_MAX_CHARS] + "…(truncated)"
        return text

    def _build_request_kwargs(
        self, prepared: _Prepared, messages: list[dict[str, Any]], agent: Agent,
        plan_only: bool = False, plan_context: str | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        """Assemble messages.create()/stream() kwargs + the beta tokens list.

        Beta-gated content (Files-API file_id sources, PDFs) and the MCP
        connector both require the beta endpoint with `betas=...`; the non-beta
        endpoint rejects `betas`/`mcp_servers` as unknown kwargs.

        `plan_only=True` suppresses all tool execution so Claude returns a
        plain-text plan of what it would do. The frontend shows this as a
        consent card; on approval it re-invokes without this flag. Tools are
        omitted entirely on that turn — see `_planning_suffix`.
        """
        # Runs on EVERY hop, including ones after a failed tool rolled the
        # session back and expired `agent` — so it must read the snapshot,
        # never the ORM row. This is the line the crash landed on.
        facts = self._facts_for(agent)
        kwargs: dict[str, Any] = {
            # `prepared.builder_model` is the App Builder's per-app choice, set
            # only for the system agent (its row is shared by every app and
            # cannot be edited, so the choice can't live there). It wins on both
            # providers: a model id on Anthropic, a deployment name on Foundry.
            # Otherwise a user agent's own model (Agent settings): sent as-is on
            # Anthropic, used on Foundry when it names a configured deployment.
            # The App Builder's seeded `model` is not a choice anyone made, so it
            # never shadows the app's default deployment.
            "model": prepared.llm.model_for(
                SMART, requested=None if getattr(facts, "is_system", False) else facts.model,
                override=prepared.builder_model,
            ),
            "max_tokens": _output_ceiling(facts),
            "messages": messages,
        }
        # An agent with no system prompt still needs the planning instructions
        # (and the app snapshot), so the suffix is applied to an empty base too.
        system = prepared.sys_prompt or ""
        if plan_only:
            system += _planning_suffix(prepared.anthropic_tools, plan_context)
        if system:
            kwargs["system"] = system
        if prepared.anthropic_tools and not plan_only:
            kwargs["tools"] = prepared.anthropic_tools
        if prepared.mcp_servers and not plan_only:
            kwargs["mcp_servers"] = prepared.mcp_servers
        if prepared.llm.speaks_anthropic:
            # Prompt caching. Every hop resends the tools, the system prompt
            # and the whole tool-loop history; uncached, one App Builder build
            # billed 10M input tokens for ~260 tool calls. Two breakpoints:
            #  - on the system prompt, which (rendered after tools) caches
            #    tools + system together — a read point that survives anything
            #    later in `messages`;
            #  - top-level automatic caching, which moves forward each hop so
            #    the growing history is read back instead of re-billed.
            # Both stay byte-stable within a turn (`prepared` is built once).
            # Not on the OpenAI-shaped Azure flavor, whose adapter speaks
            # chat-completions and has no equivalent field.
            if system:
                kwargs["system"] = [
                    {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}},
                ]
            kwargs["cache_control"] = {"type": "ephemeral"}
        betas = list(prepared.attachment_betas)
        if prepared.mcp_servers:
            betas.append("mcp-client-2025-04-04")
        return kwargs, betas

    @staticmethod
    def _account_turn(result: LoopResult, response: Any) -> None:
        """Fold one Claude response's usage + stop_reason into the result.

        Cumulative input/output drive the live counter + persistence;
        `final_output_tokens`/`stop_reason` track the latest turn only, for the
        truncation check.
        """
        usage = getattr(response, "usage", None)
        # With caching on, `input_tokens` is only the uncached tail. Fold the
        # cache reads and writes back in so `input_tokens` keeps meaning "prompt
        # tokens this turn processed" for the counter and history, and keep the
        # cached share separately so the saving is visible.
        cache_read = (getattr(usage, "cache_read_input_tokens", 0) or 0) if usage else 0
        cache_write = (getattr(usage, "cache_creation_input_tokens", 0) or 0) if usage else 0
        in_tok = ((getattr(usage, "input_tokens", 0) or 0) if usage else 0) + cache_read + cache_write
        out_tok = (getattr(usage, "output_tokens", 0) or 0) if usage else 0
        result.input_tokens += in_tok
        result.cache_read_input_tokens += cache_read
        result.output_tokens += out_tok
        result.final_output_tokens = out_tok
        result.stop_reason = getattr(response, "stop_reason", None)

    @staticmethod
    def _collate_response(
        response: Any,
    ) -> tuple[bool, list[dict], list[dict], list[str]]:
        """Split a response into (done?, assistant_blocks, tool_uses, text_parts).

        `done` is True when Claude produced a final answer (no tool_use to run).
        `assistant_blocks` is the content we feed back to Claude when continuing
        the tool loop.
        """
        text_parts: list[str] = []
        tool_uses: list[dict] = []
        assistant_blocks: list[dict] = []
        for block in response.content or []:
            btype = getattr(block, "type", None)
            if btype == "text":
                t = getattr(block, "text", "") or ""
                text_parts.append(t)
                assistant_blocks.append({"type": "text", "text": t})
            elif btype == "tool_use":
                tu = {
                    "id": getattr(block, "id", None),
                    "name": getattr(block, "name", None),
                    "input": getattr(block, "input", {}) or {},
                }
                tool_uses.append(tu)
                assistant_blocks.append({
                    "type": "tool_use",
                    "id": tu["id"],
                    "name": tu["name"],
                    "input": tu["input"],
                })
        stop_reason = getattr(response, "stop_reason", None)
        done = stop_reason != "tool_use" or not tool_uses
        return done, assistant_blocks, tool_uses, text_parts

    async def _execute_tools_turn(
        self,
        messages: list[dict[str, Any]],
        assistant_blocks: list[dict],
        tool_uses: list[dict],
        name_to_tool: dict[str, _ToolFacts],
        app_id: str,
        actor_id: str | None,
        result: LoopResult,
    ) -> None:
        """Execute every tool_use from a turn and append the assistant +
        tool_result messages so the loop can continue."""
        messages.append({"role": "assistant", "content": assistant_blocks})
        tool_result_blocks: list[dict] = []
        for tu in tool_uses:
            invocation = await self._execute_tool(
                name_to_tool=name_to_tool,
                tool_use=tu,
                app_id=app_id,
                actor_id=actor_id,
            )
            result.tool_calls.append(invocation)
            tool_result_blocks.append({
                "type": "tool_result",
                "tool_use_id": invocation.tool_use_id,
                "content": _serialize_tool_output(invocation),
                "is_error": invocation.error is not None,
            })
        messages.append({"role": "user", "content": tool_result_blocks})

    @staticmethod
    def _is_truncated(result: LoopResult, text_parts: list[str]) -> bool:
        """True when the final turn was cut off at the output ceiling.

        `stop_reason == "max_tokens"` means the model was still writing. That
        used to surface as "Max Tokens Exceeded, Please retry"; now it hands
        off through the same paused path as the hop cap, so the user gets a
        Continue button instead of an instruction to start over.
        """
        return result.stop_reason == "max_tokens" and bool(text_parts)

    async def _wrap_up(
        self,
        prepared: _Prepared,
        messages: list[dict[str, Any]],
        agent: Agent,
        result: LoopResult,
        reason: str,
    ) -> None:
        """End a turn that ran out of room with a done/pending checkpoint.

        Makes ONE extra tool-free call asking the agent to report where it got
        to, then rewrites `result.response_text` as that checkpoint. The caller
        persists it like any other turn — which is the point: every tool call
        in this turn already mutated the app, so losing the transcript (what
        raising used to do) left the user with a silently changed app and no
        way back in.

        Never raises: a failed wrap-up degrades to the mechanical done-list.
        """
        result.status = "paused"
        result.pause_reason = reason

        summary = ""
        try:
            kwargs: dict[str, Any] = {
                # The cheap tier is plenty for "summarise what just happened",
                # and this call is pure overhead on an already-long turn.
                "model": prepared.llm.model_for(FAST),
                "max_tokens": _WRAP_UP_MAX_TOKENS,
                "messages": messages + [{
                    "role": "user",
                    "content": "Stop here and report your progress as instructed.",
                }],
                # No `tools` key at all — the model cannot call anything, so the
                # checkpoint can't kick off more work.
                "system": (prepared.sys_prompt or "") + _WRAP_UP_INSTRUCTION,
            }
            response = await prepared.client.messages.create(**kwargs)
            self._account_turn(result, response)
            summary = "\n".join(
                getattr(b, "text", "") or "" for b in (response.content or [])
                if getattr(b, "type", None) == "text"
            ).strip()
        except Exception as exc:  # noqa: BLE001 — a checkpoint must always render
            logger.warning(
                "agent_loop: wrap-up call failed",
                agent_id=self._facts_for(agent).id, error=str(exc),
            )

        done_items, pending_items = _split_progress(summary)
        result.done_items = done_items or _items_from_tool_calls(result.tool_calls)
        result.pending_items = pending_items
        result.response_text = _format_checkpoint(result, reason)

    def _checkpoint_disconnect(
        self,
        agent: Agent,
        app_id: str,
        actor_id: str | None,
        user_input: str,
        result: LoopResult,
        session_id: str | None,
    ) -> asyncio.Task:
        """Record a turn the client abandoned, from a task it can't cancel.

        The whole turn runs inside the SSE request generator, so a browser
        refresh cancels it mid-flight. The system tools that already ran are
        committed — the app is genuinely half-built — but cancellation arrives as
        `CancelledError`, a `BaseException`, which the loop's `except Exception`
        never sees. Nothing was written, so the reloaded page showed a
        conversation in which the turn had simply never happened, while the app
        had changed underneath it.

        Deliberately NOT a coroutine. There is no await left to spend: the
        request's anyio cancel scope re-raises `CancelledError` at every
        subsequent checkpoint, and when the interruption is a `GeneratorExit`
        instead, awaiting at all would turn it into "async generator ignored
        GeneratorExit". Handing the write to a detached task is the only form
        that works for both. The task is returned so tests can await it; the
        loop itself just re-raises.
        """
        # Never `_facts_for` here: its fallback is the live `Agent`, which belongs
        # to the request's dying session and must not cross into the writer task.
        # Both entry points snapshot before the first tool runs, so the fallback
        # is only reached when no tool could have expired the row.
        facts = self._facts or _agent_facts(agent)
        result.status = "interrupted"
        result.pause_reason = "disconnected"
        result.done_items = _items_from_tool_calls(result.tool_calls)
        result.response_text = _format_checkpoint(result, "disconnected")
        logger.info(
            "agent_loop: client disconnected mid-turn, checkpointing",
            agent_id=facts.id, app_id=app_id,
            tool_calls=len(result.tool_calls), iterations=result.iterations,
        )

        task = asyncio.create_task(_write_checkpoint_detached(
            facts, app_id, actor_id, user_input, result, session_id,  # type: ignore[arg-type]
        ))
        _checkpoint_writers.add(task)
        task.add_done_callback(_checkpoint_writers.discard)
        return task

    async def _fail_turn(
        self,
        agent: Agent,
        app_id: str,
        actor_id: str | None,
        user_input: str,
        result: LoopResult,
        session_id: str | None,
        exc: Exception,
    ) -> Exception:
        """Record an interrupted turn, then return the exception to raise.

        A turn that dies mid-loop has almost always changed the app already:
        every system tool commits as it runs, and the stream route swallows the
        exception so `get_db` commits on the way out rather than rolling back.
        Persistence, though, used to be the LAST statement in the loop — so a
        failure left the app holding half-finished work while the conversation
        had no record that any of it happened, and the next turn re-planned from
        a history one step behind reality.

        Writing the checkpoint here closes that gap: the user sees what landed,
        and the model reads the same summary on the next turn instead of
        rebuilding what already exists.
        """
        facts = self._facts_for(agent)
        result.status = "interrupted"
        result.pause_reason = "provider_error"
        result.done_items = _items_from_tool_calls(result.tool_calls)
        result.response_text = _format_checkpoint(result, "provider_error")

        try:
            await self._persist_and_audit(
                agent, app_id, actor_id, user_input, result, session_id,
            )
        except Exception:  # noqa: BLE001 — never mask the failure we're reporting
            # Most likely the session is poisoned by whatever went wrong, in
            # which case there is nothing useful left to write. The original
            # exception is the one that matters, so it still propagates.
            logger.exception(
                "agent_loop: could not persist the interrupted turn",
                agent_id=facts.id, app_id=app_id,
            )

        translated = _provider_error(exc)
        if translated is None:
            # Not a provider fault — our own bug. Keep it raw so the traceback
            # reaches the log with nothing dressed up as an outage.
            return exc
        logger.warning(
            "agent_loop: provider error ended the turn",
            agent_id=facts.id, app_id=app_id, code=translated.code,
            tool_calls=len(result.tool_calls), iterations=result.iterations,
        )
        return translated

    async def _persist_and_audit(
        self,
        agent: Agent,
        app_id: str,
        actor_id: str | None,
        user_input: str,
        result: LoopResult,
        session_id: str | None = None,
    ) -> None:
        """Persist a single rollup row per top-level turn, then emit the audit
        event. Shared by both run() and run_streaming()."""
        # Reached after every tool has run, so `agent` may be expired here
        # too — this was the second MissingGreenlet, the one that stopped the
        # interrupted-turn checkpoint from ever being written.
        facts = self._facts_for(agent)
        if actor_id:
            # Shared agents (the App Builder) write app-level rows every member
            # can read; everything else stays private to actor_id.
            visibility = "shared" if facts.id in SHARED_HISTORY_AGENT_IDS else "private"
            # `agent_chat_messages` is Tier B — the app's shard (d002). `app_id`
            # here is the loop's effective app, which is the URL's app for a
            # system agent, so it is a real id even when `agent.app_id` is NULL.
            # The audit event below routes itself on `org_id`, and lands on the
            # same shard: both are data-plane rows for the same org.
            from app.db.routing import data_db_for_app

            data = await data_db_for_app(self.db, app_id)
            data.add(AgentChatMessage(
                agent_id=facts.id, user_id=actor_id, app_id=app_id,
                role="user", content=user_input, session_id=session_id,
                visibility=visibility,
            ))
            data.add(AgentChatMessage(
                agent_id=facts.id, user_id=actor_id, app_id=app_id,
                role="assistant", content=result.response_text, session_id=session_id,
                visibility=visibility,
                tool_calls=[_invocation_to_json(tc) for tc in result.tool_calls]
                    if result.tool_calls else None,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
            ))
            await data.flush()

        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.AGENT_INVOKED, actor_id=actor_id, app_id=app_id,
            resource_type="agent", resource_id=facts.id,
            after={
                "input_tokens": result.input_tokens,
                "cache_read_input_tokens": result.cache_read_input_tokens,
                "output_tokens": result.output_tokens,
                "tool_calls": len(result.tool_calls),
                "iterations": result.iterations,
                "is_system": bool(getattr(facts, "is_system", False)),
            },
        )

    # ── Internals ──────────────────────────────────────────────────────────

    async def _enforce_runtime_gate(self, agent: Agent) -> None:
        runtime_id = getattr(self, "_runtime_id", None)
        if not runtime_id:
            return
        from sqlalchemy import select
        runtime = (
            await self.db.execute(select(Runtime).where(Runtime.id == runtime_id))
        ).scalar_one_or_none()
        if not runtime:
            raise PikeException(
                code="AGENT_RUNTIME_MISSING",
                message="The selected runtime no longer exists.",
                status_code=422,
            )
        if runtime.status != "online":
            raise PikeException(
                code="AGENT_RUNTIME_OFFLINE",
                message=(
                    f"Runtime '{runtime.name}' is offline. Start the runtime worker, "
                    "or set the runtime to Auto."
                ),
                status_code=503,
            )

    def _build_tool_descriptors(
        self, tools: list[Tool]
    ) -> tuple[list[dict[str, Any]], dict[str, _ToolFacts]]:
        # The descriptors are plain dicts already; the map is snapshotted to
        # plain values for the same reason (see `_ToolFacts`) — it outlives
        # every rollback a failing tool triggers.
        descriptors: list[dict[str, Any]] = []
        name_to_tool: dict[str, _ToolFacts] = {}
        for t in tools:
            tname = _safe_tool_name(t)
            name_to_tool[tname] = _tool_facts(t)
            descriptors.append({
                "name": tname,
                "description": t.description or f"Tool: {t.name}",
                "input_schema": t.input_schema or {"type": "object", "properties": {}},
            })
        return descriptors, name_to_tool

    async def _execute_tool(
        self,
        name_to_tool: dict[str, _ToolFacts],
        tool_use: dict,
        app_id: str,
        actor_id: str | None,
    ) -> ToolInvocation:
        tool_use_id = tool_use.get("id") or ""
        tool_name = tool_use.get("name") or ""
        tool_input = tool_use.get("input") or {}

        tool = name_to_tool.get(tool_name)
        invocation = ToolInvocation(
            tool_use_id=tool_use_id,
            tool_name=tool_name,
            input=tool_input,
        )
        if not tool:
            invocation.error = f"Tool '{tool_name}' is not attached to this agent."
            return invocation

        try:
            if tool.is_system:
                # Dispatch via Python handler registry. The registry import is
                # lazy so PR 1 can ship without the registry existing yet — a
                # missing registry raises a clear error rather than crashing
                # at module load.
                try:
                    from app.system_tools.registry import dispatch as system_dispatch
                except ImportError:
                    invocation.error = (
                        "System tools registry is not available in this build. "
                        "Ship PR 2 to enable system tool execution."
                    )
                    return invocation
                invocation.output = await system_dispatch(
                    tool_name=tool.name,
                    db=self.db,
                    app_id=app_id,
                    actor_id=actor_id,
                    input_data=tool_input,
                )
            else:
                # User-supplied Python code (full Python access — see
                # tool_service.run_tool_code). app_id scopes the injected
                # `secrets` bag so the tool can read this app's keys.
                runtime_id = getattr(self, "_runtime_id", None)
                if runtime_id:
                    # Offload to the selected runtime: enqueue a tool-exec job and
                    # block-poll for the result (a live LLM loop has no durable
                    # suspend point like a workflow graph). The runtime runs the
                    # code on its own network with the app's pushed secrets.
                    invocation.output = await self._run_tool_on_runtime(
                        tool=tool, tool_input=tool_input, app_id=app_id, runtime_id=runtime_id,
                        actor_id=actor_id,
                    )
                else:
                    invocation.output = await run_tool_code(
                        tool.code, tool_input, app_id=app_id,
                    )
            # Make the tool's work durable before the next one runs. A later
            # tool that fails is recovered with a rollback (`_recover_session`),
            # and without this commit that rollback reached back past this
            # tool too — the model was told "created" for rows that a sibling's
            # failure had quietly undone (whole custom roles, in one build).
            # Inside the try: a commit that fails is this tool's failure.
            await self._commit_tool_work()
        except PikeException as exc:
            # Service-layer errors (permission, validation, etc.) → readable
            # error string for Claude, not a stack trace.
            await self._recover_session()
            invocation.error = f"{exc.code}: {exc.message}"
        except Exception as exc:
            logger.exception(
                "agent_loop: tool execution failed",
                tool_name=tool_name, app_id=app_id, actor_id=actor_id,
            )
            await self._recover_session()
            invocation.error = f"Tool '{tool_name}' raised: {exc}"
        return invocation

    async def _commit_tool_work(self) -> None:
        """Commit what the tool just did, data plane first — `get_db`'s order,
        for the same reason (see app/db/session.py)."""
        from app.db.routing import commit_data_sessions

        await commit_data_sessions(self.db)
        await self.db.commit()

    async def _recover_session(self) -> None:
        """Put the session back in a usable state after a tool has failed.

        A tool that dies mid-statement leaves Postgres' transaction ABORTED:
        every later statement on that connection comes back
        `InFailedSQLTransactionError: current transaction is aborted`. Without
        this, one bad tool call poisoned the whole turn — the agent kept
        working, every remaining tool failed for a reason that had nothing to
        do with it, and the turn finally died when the ROUTE tried to persist
        the user's own chat message, surfacing as "The agent stream failed
        unexpectedly" with the real cause nowhere near the traceback.

        Only the failed tool's own uncommitted work is lost: `_execute_tool`
        commits after every successful tool (`_commit_tool_work`), so the
        rollback unwinds to the last successful tool, not to the start of the
        turn.

        Rollback expires every ORM instance in the session, which is why the
        loop holds `_AgentFacts` / `_ToolFacts` rather than live rows — see
        those classes. Swallowed deliberately: the session may be unusable for
        reasons rollback cannot fix (a dropped connection), and the tool's real
        error is the one worth reporting, not the cleanup's.

        A builder tool writes records on the DATA session and reads `tables` on
        the CONTROL one, so either can be the aborted half — `recover_sessions`
        handles both, in the order `get_db`'s own failure path uses.
        """
        from app.db.routing import recover_sessions

        try:
            await recover_sessions(self.db)
        except Exception:  # noqa: BLE001 — the tool's error is the one to report
            logger.warning("agent_loop: session recovery after tool failure failed")

    async def _run_tool_on_runtime(
        self, *, tool: _ToolFacts, tool_input: dict, app_id: str, runtime_id: str, actor_id: str | None,
    ) -> Any:
        """Enqueue a tool-exec job for `runtime_id` and block until it returns.

        Reuses the same tool-exec transport as tool tests / Run Tool nodes; the
        runtime claims the job (with the app's decrypted secrets in the claim
        payload), runs the code locally, and POSTs the result back.
        """
        from app.services.tool_test_service import ToolTestService

        svc = ToolTestService(self.db)
        job = await svc.enqueue(
            app_id=app_id,
            tool_id=tool.id,
            runtime_id=runtime_id,
            code=tool.code or "",
            input_data=tool_input,
            requested_by=actor_id,
            purpose="agent",
        )
        # Make the job visible to the runtime's own session. The job row is
        # control-plane, but this commits mid-request, so it also has to land
        # whatever earlier tool calls in this loop wrote on the data plane —
        # records, attachments, audit — in the order `get_db` uses. Committing
        # only the control side here would publish a tool's metadata while its
        # rows sat uncommitted until the request ended.
        from app.db.routing import commit_data_sessions

        await commit_data_sessions(self.db)
        await self.db.commit()

        finished = await svc.await_result(job.id)
        if finished is None or finished.status in ("pending", "running"):
            raise RuntimeError(f"Tool '{tool.name}' timed out waiting for runtime to execute it.")
        if finished.status != "done":
            raise RuntimeError(finished.error or f"Tool '{tool.name}' failed on the runtime.")
        return finished.result.get("value") if isinstance(finished.result, dict) else finished.result

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(
            sa_text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id}
        )
        row = result.fetchone()
        return row[0] if row else ""


# ── Helpers ────────────────────────────────────────────────────────────────

# Ceiling on one tool result as the model sees it. Every result stays in the
# turn's message list, so a few oversized ones added up to a request over the
# model's context window (1,537,419 tokens) and the whole turn failed — a
# query_records on a log table holding a base64 PDF per row did that.
_TOOL_RESULT_MAX_CHARS = 120_000


def _cap_tool_text(text: str) -> str:
    if len(text) <= _TOOL_RESULT_MAX_CHARS:
        return text
    return (
        text[:_TOOL_RESULT_MAX_CHARS]
        + f"\n…[tool result truncated: {len(text):,} characters, showing the first "
        f"{_TOOL_RESULT_MAX_CHARS:,}. Narrow the request — a smaller `limit`, fewer "
        "columns, or a filter — to see the rest.]"
    )


def _serialize_tool_output(invocation: ToolInvocation) -> str:
    """Convert a tool's Python output (or error string) into a Claude-friendly
    string: files and base64 blobs become a one-line description (the model
    can't read them as text anyway), and the whole is capped in size."""
    if invocation.error is not None:
        return _cap_tool_text(str(invocation.error))
    if invocation.output is None:
        return "ok"
    output = grounding_context(invocation.output)
    if isinstance(output, str):
        return _cap_tool_text(output)
    try:
        return _cap_tool_text(json.dumps(output, default=str))
    except Exception:
        return _cap_tool_text(repr(output))


def _invocation_to_json(invocation: ToolInvocation) -> dict:
    """For persistence on AgentChatMessage.tool_calls and the SSE `done` payload.

    Both consumers serialize with plain `json.dumps`, so the output must be
    deep-coerced: tool results can nest datetime/Decimal/UUID values (e.g.
    record rows from ai_builder.query_records) that pass a shallow isinstance
    check but are not JSON-serializable.
    """
    try:
        # Files described, not stored: this lands in every saved chat message.
        output = json.loads(json.dumps(grounding_context(invocation.output), default=str))
    except Exception:
        output = repr(invocation.output)
    return {
        "tool_use_id": invocation.tool_use_id,
        "tool_name": invocation.tool_name,
        "input": invocation.input,
        "output": output,
        "error": invocation.error,
    }
