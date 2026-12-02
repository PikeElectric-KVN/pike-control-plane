from __future__ import annotations
from typing import Any

from sqlalchemy import delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException
from app.core.logger import get_logger
from app.core.system_agents import SHARED_HISTORY_AGENT_IDS
from app.models.agent import Agent
from app.models.agent_chat_message import AgentChatMessage
from app.models.tool import Tool
from app.models.user import User
from app.repositories.agent_repo import AgentRepository
from app.repositories.tool_repo import ToolRepository
from app.schemas.agent import AgentCreate, AgentInvokeResponse, AgentUpdate

logger = get_logger(__name__)


def visibility_filter(agent_id: str, user_id: str):
    """Row-visibility predicate for one user reading `agent_id`'s history.

    Shared agents: everyone's "shared" rows, plus the reader's own rows (which
    covers their "private" messages written before migration 180 — those stay
    visible to their author and to nobody else)."""
    if agent_id in SHARED_HISTORY_AGENT_IDS:
        return or_(
            AgentChatMessage.visibility == "shared",
            AgentChatMessage.user_id == user_id,
        )
    return AgentChatMessage.user_id == user_id


class AgentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.agent_repo = AgentRepository(db)
        self.tool_repo = ToolRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def _data(self, app_id: str | None) -> AsyncSession:
        """The session holding `agent_chat_messages` — Tier B (d002).

        Routed on the APP, never on the agent: `agents.app_id` is nullable for
        the platform-wide system agents, and one of those serves every app at
        once, so the agent does not identify a shard. Every caller below is
        reached from an `/apps/{app_id}/...` route and passes that id down.

        A `None` app_id has no shard to pick, so it falls through to the control
        session. In a single-database deployment that IS the shard and the query
        is correct; on a real shard the table is not there and the query raises
        `UndefinedTable` — which is the answer we want, because the alternative
        is reporting a conversation as empty when it is merely elsewhere.
        """
        if app_id is None:
            return self.db
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def create_agent(self, app_id: str, data: AgentCreate, actor_id: str | None = None) -> Agent:
        agent = await self.agent_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            system_prompt=data.system_prompt,
            model=data.model,
            max_tokens=data.max_tokens,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.AGENT_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="agent", resource_id=agent.id,
            after={"name": agent.name},
        )
        return agent

    async def get_agent(self, agent_id: str) -> Agent:
        agent = await self.agent_repo.get_by_id(agent_id)
        if not agent:
            raise NotFoundError(f"Agent {agent_id} not found")
        return agent

    async def get_agent_with_tools(self, agent_id: str) -> tuple[Agent, list[Tool]]:
        agent = await self.get_agent(agent_id)
        tools = await self.agent_repo.get_tools(agent_id)
        return agent, tools

    async def update_agent(self, agent_id: str, data: AgentUpdate, actor_id: str | None = None) -> Agent:
        agent = await self.get_agent(agent_id)
        before = {"name": agent.name}
        updates = data.model_dump(exclude_unset=True)
        updated = await self.agent_repo.update(agent, **updates)
        org_id = await self._get_org_id(agent.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.AGENT_UPDATED, actor_id=actor_id, app_id=agent.app_id,
            resource_type="agent", resource_id=agent_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_agent(self, agent_id: str, actor_id: str | None = None) -> None:
        agent = await self.get_agent(agent_id)
        org_id = await self._get_org_id(agent.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.AGENT_DELETED, actor_id=actor_id, app_id=agent.app_id,
            resource_type="agent", resource_id=agent_id,
            before={"name": agent.name},
        )
        # `agent_chat_messages.agent_id` -> `agents.id` CASCADE is gone: the
        # conversation is on the org's shard now (migration d002).
        from app.services.data_plane_sweeper import DataPlaneSweeper
        await DataPlaneSweeper(self.db).schedule_agent(org_id, agent_id)
        await self.agent_repo.delete(agent)

    async def list_agents_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Agent], int]:
        return await self.agent_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def set_tools(self, agent_id: str, tool_ids: list[str]) -> None:
        # Tools must either belong to the same app as the agent OR be platform
        # system tools (app_id IS NULL, is_system=true) — system tools are
        # attachable to any agent across any app.
        agent = await self.get_agent(agent_id)
        if tool_ids:
            tools = await self.tool_repo.list_by_ids(tool_ids)
            found_ids = {t.id for t in tools}
            missing = [tid for tid in tool_ids if tid not in found_ids]
            if missing:
                raise NotFoundError(f"Tools not found: {missing}")
            wrong_app = [
                t.id for t in tools
                if not t.is_system and t.app_id != agent.app_id
            ]
            if wrong_app:
                raise PikeException(
                    code="TOOL_APP_MISMATCH",
                    message="Tools must belong to the same app as the agent (or be a system tool).",
                    status_code=422,
                )
        await self.agent_repo.set_tools(agent_id, tool_ids)

    async def list_history(
        self, agent_id: str, user_id: str, session_id: str | None = None, limit: int = 200,
        app_id: str | None = None,
    ) -> list[AgentChatMessage]:
        """Return the chat history visible to this user for one session, chronologically.

        Scoped to `session_id` (a fresh chat → empty). `session_id is None`
        matches the legacy pre-sessions messages (the implicit NULL bucket).
        `app_id` scopes system agents (which share one agent_id across all apps)
        so chats from different apps don't bleed together. For shared agents this
        returns every app member's turns, not just `user_id`'s — see
        `visibility_filter`."""
        filters = [
            AgentChatMessage.agent_id == agent_id,
            visibility_filter(agent_id, user_id),
            AgentChatMessage.session_id == session_id,
        ]
        if app_id is not None:
            filters.append(AgentChatMessage.app_id == app_id)
        # Take the NEWEST `limit` rows, then flip back to chronological. Ordering
        # ascending before the limit would keep the oldest rows and silently drop
        # recent turns — i.e. a long conversation would stop remembering what was
        # just said, which is the opposite of what a cap is for.
        result = await (await self._data(app_id)).execute(
            select(AgentChatMessage)
            .where(*filters)
            # role asc here → reversed to "user before assistant", the write
            # order within one turn, for the rare rows that share a timestamp.
            .order_by(AgentChatMessage.created_at.desc(), AgentChatMessage.role.asc())
            .limit(limit)
        )
        return list(reversed(result.scalars().all()))

    async def flush_history(self, agent_id: str, user_id: str, session_id: str | None = None,
                            app_id: str | None = None) -> int:
        """Delete the chat history this user can see for one session. Returns rowcount.

        For a shared agent this removes the whole team's record of the
        conversation, so the route gates it on `agent:delete` rather than
        `agent:run`."""
        filters = [
            AgentChatMessage.agent_id == agent_id,
            visibility_filter(agent_id, user_id),
            AgentChatMessage.session_id == session_id,
        ]
        if app_id is not None:
            filters.append(AgentChatMessage.app_id == app_id)
        data = await self._data(app_id)
        result = await data.execute(
            delete(AgentChatMessage).where(*filters)
        )
        await data.flush()
        return int(result.rowcount or 0)

    async def list_sessions(self, agent_id: str, user_id: str,
                            app_id: str | None = None) -> list[dict[str, Any]]:
        """Group the messages this user can see into sessions, newest first.
        Each entry: {session_id, title (first user message), started_by,
        message_count, updated_at}. Used by the chat's history panel. For a
        shared agent this includes conversations started by teammates, hence
        `started_by`."""
        filters = [AgentChatMessage.agent_id == agent_id, visibility_filter(agent_id, user_id)]
        if app_id is not None:
            filters.append(AgentChatMessage.app_id == app_id)
        rows = (await (await self._data(app_id)).execute(
            select(AgentChatMessage)
            .where(*filters)
            .order_by(AgentChatMessage.created_at)
        )).scalars().all()
        groups: dict[str | None, dict[str, Any]] = {}
        for m in rows:
            g = groups.get(m.session_id)
            if g is None:
                g = {"session_id": m.session_id, "title": "", "started_by": None,
                     "message_count": 0, "updated_at": m.created_at}
                groups[m.session_id] = g
            g["message_count"] += 1
            if m.created_at > g["updated_at"]:
                g["updated_at"] = m.created_at
            if not g["title"] and m.role == "user" and (m.content or "").strip():
                g["title"] = m.content.strip()[:80]
                # rows are ordered by created_at, so the first user turn is the starter
                g["started_by"] = m.user_id
        for g in groups.values():
            if not g["title"]:
                g["title"] = "Untitled conversation"
        names = await self.author_names([g["started_by"] for g in groups.values()])
        for g in groups.values():
            g["started_by_name"] = names.get(g["started_by"] or "")
        return sorted(groups.values(), key=lambda g: g["updated_at"], reverse=True)

    async def author_names(self, user_ids: list[str | None]) -> dict[str, str]:
        """Resolve user_id → display name in one query, for attributing shared
        chat turns. Falls back to email when full_name is blank."""
        ids = {u for u in user_ids if u}
        if not ids:
            return {}
        rows = (await self.db.execute(
            select(User.id, User.full_name, User.email).where(User.id.in_(ids))
        )).all()
        return {r[0]: (r[1] or r[2] or "") for r in rows}

    async def invoke(
        self,
        agent_id: str,
        user_input: str,
        extra_context: dict[str, Any] | None = None,
        actor_id: str | None = None,
        app_id: str | None = None,
        attachments: list[dict] | None = None,
        runtime_id: str | None = None,
        session_id: str | None = None,
    ) -> AgentInvokeResponse:
        """Call Claude with the agent's prompt + attached tools, executing any tool
        calls server-side and looping until Claude returns a final text answer.

        Persists the user message + assistant response so subsequent calls
        replay the prior conversation. History is keyed on (agent_id, actor_id).

        `app_id` defaults to the agent's own app_id (legacy single-app behavior).
        Callers invoking a **system agent** (`agent.app_id is None`) must pass
        the URL's app_id explicitly — all tool calls in the loop operate on
        that app, regardless of what Claude returns in its tool input JSON.
        """
        from app.services.agent_loop_service import AgentLoopService

        agent, tools = await self.get_agent_with_tools(agent_id)

        # System agents have app_id=None; the URL's app_id is the operating scope.
        effective_app_id = app_id or agent.app_id
        if not effective_app_id:
            raise PikeException(
                code="AGENT_APP_ID_REQUIRED",
                message=(
                    "System agents require an explicit app_id from the invoke URL "
                    "since they aren't bound to a specific app."
                ),
                status_code=422,
            )

        prior: list[AgentChatMessage] = []
        if actor_id:
            prior = await self.list_history(agent_id, actor_id, session_id=session_id, limit=200, app_id=effective_app_id)

        loop = AgentLoopService(self.db)
        result = await loop.run(
            agent=agent,
            tools=tools,
            app_id=effective_app_id,
            actor_id=actor_id,
            user_input=user_input,
            attachments=attachments,
            extra_context=extra_context,
            prior_history=prior,
            session_id=session_id,
            runtime_id=runtime_id,
        )

        return AgentInvokeResponse(
            response=result.response_text,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            tokens_used=result.input_tokens + result.output_tokens,
            # "paused" means the turn ran out of room; done/pending say where it
            # got to so the caller can offer a continue.
            status=result.status,
            pause_reason=result.pause_reason,
            done_items=result.done_items,
            pending_items=result.pending_items,
            tool_calls=[
                {
                    "tool_use_id": tc.tool_use_id,
                    "tool_name": tc.tool_name,
                    "input": tc.input,
                    "output": tc.output if isinstance(tc.output, (dict, list, str, int, float, bool, type(None))) else str(tc.output),
                    "error": tc.error,
                }
                for tc in result.tool_calls
            ],
        )

    async def invoke_stream(
        self,
        agent_id: str,
        user_input: str,
        extra_context: dict[str, Any] | None = None,
        actor_id: str | None = None,
        app_id: str | None = None,
        attachments: list[dict] | None = None,
        runtime_id: str | None = None,
        session_id: str | None = None,
        plan_only: bool = False,
    ):
        """Streaming variant of invoke(): an async generator yielding progress
        events ({"type": "tokens", ...} then a final {"type": "done", ...}).

        Powers the App Builder's live token counter — the `tokens` events carry
        the real, climbing output-token count from the Anthropic stream. Same
        setup and per-app scoping rules as invoke().
        """
        from app.services.agent_loop_service import AgentLoopService

        agent, tools = await self.get_agent_with_tools(agent_id)

        # System agents have app_id=None; the URL's app_id is the operating scope.
        effective_app_id = app_id or agent.app_id
        if not effective_app_id:
            raise PikeException(
                code="AGENT_APP_ID_REQUIRED",
                message=(
                    "System agents require an explicit app_id from the invoke URL "
                    "since they aren't bound to a specific app."
                ),
                status_code=422,
            )

        prior: list[AgentChatMessage] = []
        if actor_id:
            prior = await self.list_history(agent_id, actor_id, session_id=session_id, limit=200, app_id=effective_app_id)

        loop = AgentLoopService(self.db)
        async for event in loop.run_streaming(
            agent=agent,
            tools=tools,
            app_id=effective_app_id,
            actor_id=actor_id,
            user_input=user_input,
            attachments=attachments,
            extra_context=extra_context,
            prior_history=prior,
            session_id=session_id,
            runtime_id=runtime_id,
            plan_only=plan_only,
        ):
            yield event
