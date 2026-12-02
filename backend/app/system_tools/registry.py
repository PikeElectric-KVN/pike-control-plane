"""Handler registry for system tools.

System tools dispatch by name (matching `tools.name` for `is_system=true` rows)
into Python handler functions registered here via the `@register` decorator.

Handler signature:

    @register("ai_builder.create_table_with_fields")
    async def create_table_with_fields(
        *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
    ) -> dict:
        ...

Handlers return any JSON-serializable Python value; the agent loop serializes
it into a `tool_result` content block fed back to Claude.

Errors should be raised as [`PikeException`](app/core/errors.py) — the loop
captures the code/message into a readable string for Claude instead of crashing.

User-uploaded attachments are exposed to handlers via the `current_attachments()`
context helper rather than as a handler kwarg, so existing handlers don't need
to declare a parameter they'll never read.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException

# (db, app_id, actor_id, input_data) → result
HandlerFn = Callable[..., Awaitable[Any]]

_HANDLERS: dict[str, HandlerFn] = {}

# Attachments uploaded by the user on the current turn. The agent loop sets
# this contextvar before each tool dispatch; handlers can read it via
# current_attachments(). List[{"name": str, "type": mime, "data": base64_str}].
_attachments_ctx: ContextVar[list[dict] | None] = ContextVar(
    "system_tool_attachments", default=None,
)


def set_current_attachments(attachments: list[dict] | None) -> None:
    """Stash the current turn's attachments so handlers can read them by name."""
    _attachments_ctx.set(attachments or [])


def current_attachments() -> list[dict]:
    """Return the current turn's attachments (or empty list outside a request)."""
    return _attachments_ctx.get() or []


# Id of the agent driving the current tool call. Set by AgentLoopService so
# handlers can consult per-agent config (e.g. the knowledge-base allow-list)
# without changing every handler's signature. None outside an agent loop.
_agent_id_ctx: ContextVar[str | None] = ContextVar("system_tool_agent_id", default=None)


def set_current_agent_id(agent_id: str | None) -> None:
    """Stash the current loop's agent id for handlers that need it."""
    _agent_id_ctx.set(agent_id)


def current_agent_id() -> str | None:
    """Return the agent id driving the current tool call (or None)."""
    return _agent_id_ctx.get()


def register(tool_name: str) -> Callable[[HandlerFn], HandlerFn]:
    """Register a handler under a tool name. The tool name must match the
    `tools.name` column of the seeded system-tool row.

    Re-registration overwrites the previous entry. This is required for
    uvicorn's --reload mode: when a handler file is re-imported the module
    runs its `@register(...)` decorators again, and a duplicate-check would
    raise `RuntimeError` at import time, preventing the reload from taking
    effect (uvicorn would silently keep the OLD module loaded). The
    duplicate-detection responsibility is moved to `test_seed_count_matches_registry`
    which catches genuine collisions between distinct handler files at
    import time — that's the case that actually matters.
    """
    def decorator(fn: HandlerFn) -> HandlerFn:
        _HANDLERS[tool_name] = fn
        return fn
    return decorator


def registered_names() -> list[str]:
    """Return all registered tool names (for testing / introspection)."""
    return sorted(_HANDLERS.keys())


async def dispatch(
    *,
    tool_name: str,
    db: AsyncSession,
    app_id: str,
    actor_id: str | None,
    input_data: dict,
) -> Any:
    """Execute the registered handler for a system tool.

    `app_id` is always the URL-scoped app (provided by AgentLoopService from
    the invoke route's path param). Handlers MUST use this `app_id` parameter
    exclusively for their target — never anything from `input_data`. The agent
    cannot break out of the URL's app scope by hallucinating an app_id in its
    tool input.
    """
    handler = _HANDLERS.get(tool_name)
    if handler is None:
        raise PikeException(
            code="SYSTEM_TOOL_NOT_REGISTERED",
            message=f"No system tool handler registered for '{tool_name}'.",
            status_code=500,
        )
    return await handler(
        db=db, app_id=app_id, actor_id=actor_id, input_data=input_data,
    )
