import json
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, PikeException
from app.core.logger import get_logger
from app.core.pagination import PaginatedResponse
from app.core.system_agents import SHARED_HISTORY_AGENT_IDS
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.agent import (
    AgentChatHistoryResponse,
    AgentChatMessageResponse,
    AgentChatSessionResponse,
    AgentChatSessionsResponse,
    AgentCreate,
    AgentInvokeRequest,
    AgentInvokeResponse,
    AgentResponse,
    AgentSetMcpServersRequest,
    AgentSetToolsRequest,
    AgentUpdate,
)
from app.schemas.tool import ToolResponse
from app.schemas.mcp_server import McpServerResponse
from app.services.agent_service import AgentService
from app.services.mcp_server_service import McpServerService
from app.services.permission_service import PermissionService

router = APIRouter()
logger = get_logger(__name__)

async def _agent_app_id(agent_id: str, db: AsyncSession) -> str:
    row = (await db.execute(text("SELECT app_id FROM agents WHERE id = :id"), {"id": agent_id})).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


def _to_response(agent, tools) -> AgentResponse:
    return AgentResponse(
        id=agent.id,
        app_id=agent.app_id,
        is_system=bool(getattr(agent, "is_system", False)),
        name=agent.name,
        description=agent.description,
        system_prompt=agent.system_prompt,
        model=agent.model,
        max_tokens=agent.max_tokens,
        tools=[ToolResponse.model_validate(t) for t in tools],
        created_at=agent.created_at,
        updated_at=agent.updated_at,
    )


async def _reject_if_system_agent(agent_id: str, db: AsyncSession) -> None:
    """System agents are read-only via the public API — only Alembic migrations
    can modify them. Modification endpoints call this and return 403 if hit."""
    row = (await db.execute(
        text("SELECT is_system FROM agents WHERE id = :id"), {"id": agent_id}
    )).fetchone()
    if row and row[0]:
        raise ForbiddenError(
            "This is a system agent. Its configuration and tools are managed "
            "by the platform and cannot be modified."
        )


@router.get("/apps/{app_id}/agents", response_model=PaginatedResponse[AgentResponse], tags=["agents"])
async def list_agents(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[AgentResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "agent", "view")
    service = AgentService(db)
    agents, total = await service.list_agents_by_app(app_id=app_id, offset=offset, limit=limit)
    items: list[AgentResponse] = []
    for a in agents:
        tools = await service.agent_repo.get_tools(a.id)
        items.append(_to_response(a, tools))
    return PaginatedResponse(items=items, total=total, offset=offset, limit=limit)


@router.post("/apps/{app_id}/agents", response_model=AgentResponse, status_code=201, tags=["agents"])
async def create_agent(
    app_id: str,
    data: AgentCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> AgentResponse:
    await _require(PermissionService(db), current_user.id, app_id, "agent", "edit")
    service = AgentService(db)
    agent = await service.create_agent(app_id=app_id, data=data, actor_id=current_user.id)
    return _to_response(agent, [])


@router.get("/agents/{agent_id}", response_model=AgentResponse, tags=["agents"])
async def get_agent(
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AgentResponse:
    service = AgentService(db)
    agent, tools = await service.get_agent_with_tools(agent_id)
    # System agents are platform metadata — readable by any authenticated user.
    if not agent.is_system:
        app_id = await _agent_app_id(agent_id, db)
        await _require(PermissionService(db), current_user.id, app_id, "agent", "view")
    return _to_response(agent, tools)


@router.patch("/agents/{agent_id}", response_model=AgentResponse, tags=["agents"])
async def update_agent(
    agent_id: str,
    data: AgentUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AgentResponse:
    await _reject_if_system_agent(agent_id, db)
    app_id = await _agent_app_id(agent_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "agent", "edit")
    service = AgentService(db)
    await service.update_agent(agent_id, data, actor_id=current_user.id)
    agent, tools = await service.get_agent_with_tools(agent_id)
    return _to_response(agent, tools)


@router.delete("/agents/{agent_id}", status_code=204, tags=["agents"])
async def delete_agent(
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    await _reject_if_system_agent(agent_id, db)
    app_id = await _agent_app_id(agent_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "agent", "delete")
    service = AgentService(db)
    await service.delete_agent(agent_id, actor_id=current_user.id)


@router.put("/agents/{agent_id}/tools", status_code=204, tags=["agents"])
async def set_agent_tools(
    agent_id: str,
    data: AgentSetToolsRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    await _reject_if_system_agent(agent_id, db)
    app_id = await _agent_app_id(agent_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "agent", "edit")
    service = AgentService(db)
    await service.set_tools(agent_id, data.tool_ids)


@router.get("/agents/{agent_id}/mcp-servers", response_model=list[McpServerResponse], tags=["agents"])
async def get_agent_mcp_servers(
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[McpServerResponse]:
    app_id = await _agent_app_id(agent_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "agent", "view")
    servers = await McpServerService(db).get_for_agent(agent_id)
    return [McpServerResponse.model_validate(s) for s in servers]


@router.put("/agents/{agent_id}/mcp-servers", status_code=204, tags=["agents"])
async def set_agent_mcp_servers(
    agent_id: str,
    data: AgentSetMcpServersRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    await _reject_if_system_agent(agent_id, db)
    app_id = await _agent_app_id(agent_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "agent", "edit")
    await McpServerService(db).set_for_agent(agent_id, data.mcp_server_ids, app_id=app_id)


@router.post("/apps/{app_id}/agents/{agent_id}/invoke", response_model=AgentInvokeResponse, tags=["agents"])
async def invoke_agent(
    app_id: str,
    agent_id: str,
    data: AgentInvokeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AgentInvokeResponse:
    await _require(PermissionService(db), current_user.id, app_id, "agent", "run")
    service = AgentService(db)
    attachments = [
        {"name": a.name, "type": a.type, "data": a.data}
        for a in data.attachments
    ]
    return await service.invoke(
        agent_id=agent_id,
        user_input=data.input,
        extra_context=data.extra_context,
        actor_id=current_user.id,
        app_id=app_id,
        attachments=attachments or None,
        runtime_id=data.runtime_id,
        session_id=data.session_id,
    )


@router.post("/apps/{app_id}/agents/{agent_id}/invoke/stream", tags=["agents"])
async def invoke_agent_stream(
    app_id: str,
    agent_id: str,
    data: AgentInvokeRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> StreamingResponse:
    """Server-Sent Events variant of /invoke that streams live token usage so
    the App Builder counter climbs with the reply's real output tokens.

    Emits `data: {json}\\n\\n` frames: zero or more `{"type":"tokens",...}` then
    one terminal `{"type":"done",...}` (or `{"type":"error",...}` on failure).
    The DB session commits in get_db's teardown once the stream is exhausted.
    """
    await _require(PermissionService(db), current_user.id, app_id, "agent", "run")
    service = AgentService(db)
    attachments = [
        {"name": a.name, "type": a.type, "data": a.data}
        for a in data.attachments
    ]

    async def event_gen():
        # Initial padding comment (~2 KB). Buffering ingress proxies — notably
        # the Azure Container Apps / Envoy front end — otherwise coalesce the SSE
        # frames and flush them only when the response ends, so the live token
        # counter "jumps" at the end instead of climbing. A padding comment that
        # exceeds the proxy's buffer threshold forces it to flush headers and
        # start streaming immediately. SSE comment lines start with ':'.
        yield ":" + (" " * 2048) + "\n\n"
        try:
            async for event in service.invoke_stream(
                agent_id=agent_id,
                user_input=data.input,
                extra_context=data.extra_context,
                actor_id=current_user.id,
                app_id=app_id,
                attachments=attachments or None,
                runtime_id=data.runtime_id,
                session_id=data.session_id,
                plan_only=data.plan_only,
            ):
                # `default=str` is a backstop, not the main defence: tool
                # outputs are already deep-coerced by `_invocation_to_json`.
                # Without it, one stray datetime anywhere in an event would
                # abort the whole stream AFTER the work had been done.
                yield f"data: {json.dumps(event, default=str)}\n\n"
        except PikeException as exc:
            # PikeException messages are intentionally user-facing (validation,
            # "Anthropic not configured", etc.) — safe to surface.
            yield f"data: {json.dumps({'type': 'error', 'code': exc.code, 'message': exc.message})}\n\n"
        except Exception:  # noqa: BLE001 — never leak internal exception detail to the client
            # Provider faults (rate limit, overload, bad key) are translated in
            # the loop and land in the PikeException branch above, so reaching
            # HERE means a defect in our own code. Full detail (incl. traceback)
            # is logged server-side; the client gets a generic message to avoid
            # information exposure.
            logger.exception("invoke_agent_stream failed", agent_id=agent_id, app_id=app_id)
            yield f"data: {json.dumps({'type': 'error', 'message': 'The agent stream failed unexpectedly. Please try again.'})}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",      # disable proxy buffering (nginx)
            "Content-Encoding": "identity",  # prevent gzip buffering of the stream
            "Connection": "keep-alive",
        },
    )


@router.get("/apps/{app_id}/agents/{agent_id}/chat", response_model=AgentChatHistoryResponse, tags=["agents"])
async def get_agent_chat_history(
    app_id: str,
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    session_id: Optional[str] = None,
) -> AgentChatHistoryResponse:
    """Return the stored chat history with this agent visible to the current
    user, for one session. A fresh `session_id` (no messages yet) returns an
    empty list. Shared agents (the App Builder) return every app member's turns,
    each attributed via `author_name`."""
    await _require(PermissionService(db), current_user.id, app_id, "agent", "run")
    service = AgentService(db)
    rows = await service.list_history(agent_id, current_user.id, session_id=session_id, app_id=app_id)
    names = await service.author_names([r.user_id for r in rows])
    messages = []
    for r in rows:
        m = AgentChatMessageResponse.model_validate(r)
        m.author_name = names.get(r.user_id or "")
        messages.append(m)
    return AgentChatHistoryResponse(messages=messages)


@router.get("/apps/{app_id}/agents/{agent_id}/sessions", response_model=AgentChatSessionsResponse, tags=["agents"])
async def list_agent_chat_sessions(
    app_id: str,
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AgentChatSessionsResponse:
    """List the past conversations (sessions) with this agent visible to the
    current user, newest first, for the chat history panel. For shared agents
    this includes conversations teammates started."""
    await _require(PermissionService(db), current_user.id, app_id, "agent", "run")
    service = AgentService(db)
    sessions = await service.list_sessions(agent_id, current_user.id, app_id=app_id)
    return AgentChatSessionsResponse(
        sessions=[AgentChatSessionResponse(**s) for s in sessions],
    )


@router.delete("/apps/{app_id}/agents/{agent_id}/chat", status_code=204, tags=["agents"])
async def flush_agent_chat_history(
    app_id: str,
    agent_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    session_id: Optional[str] = None,
) -> None:
    """Delete the stored chat history with this agent for one session.

    On a shared agent this wipes the whole team's record of the conversation,
    not just the caller's turns — so it needs `agent:delete` (admin) rather than
    the `agent:run` that merely lets you chat."""
    action = "delete" if agent_id in SHARED_HISTORY_AGENT_IDS else "run"
    await _require(PermissionService(db), current_user.id, app_id, "agent", action)
    service = AgentService(db)
    await service.flush_history(agent_id, current_user.id, session_id=session_id, app_id=app_id)
