"""Tests for app-level (shared) agent chat history.

The App Builder's transcript is the team's record of how an app was built, so
it is scoped to the app rather than to each user. Every other agent stays
per-user — a support or HR agent chat is personal to whoever asked.

Two things must hold, and they pull in opposite directions:
  • teammates see each other's App Builder turns, and
  • nothing written before migration 180 (when everyone reasonably expected
    privacy) is retroactively exposed.

Reuses the Anthropic fake and DB fixtures from test_agent_loop.
"""
from __future__ import annotations

import uuid
from collections import deque

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.system_agents import SHARED_HISTORY_AGENT_IDS, SYSTEM_APP_BUILDER_AGENT_ID
from app.models.agent import Agent
from app.models.agent_chat_message import AgentChatMessage
from app.services.agent_loop_service import AgentLoopService
from app.services.agent_service import AgentService

from ..planes import data_for_app
from .test_agent_loop import (
    _fake_response,
    _make_agent,
    _make_user,
    _seed_app_with_anthropic_key,
    _text_block,
    patch_anthropic,
)


async def _make_app_builder(db: AsyncSession) -> Agent:
    """The App Builder: the fixed-UUID system agent, app_id NULL.

    Fetched before it is created, and that is not defensive tidiness. The id is
    a constant shared by every app, so the row is a singleton — and any other
    suite in the run that provisions an app commits it into the same
    `pike_test`. Inserting unconditionally passes when this file runs alone and
    raises `IntegrityError` on the full pipeline, which is the worst shape a
    test failure can take.
    """
    existing = await db.get(Agent, SYSTEM_APP_BUILDER_AGENT_ID)
    if existing is not None:
        return existing
    agent = Agent(
        id=SYSTEM_APP_BUILDER_AGENT_ID,
        app_id=None,
        is_system=True,
        name="App Builder",
        model="claude-haiku-4-5-20251001",
        max_tokens=2048,
    )
    db.add(agent)
    await db.flush()
    return agent


async def _run_one_turn(db: AsyncSession, agent: Agent, app_id: str, actor_id: str,
                        session_id: str | None = None) -> None:
    """Drive one complete text-only turn so _persist_and_audit writes its rows."""
    queue = deque([_fake_response([_text_block("Done.")], stop_reason="end_turn")])
    patcher, _ = patch_anthropic(queue)
    with patcher:
        svc = AgentLoopService(db)
        await svc.run(
            agent=agent, tools=[], app_id=app_id, actor_id=actor_id,
            user_input="Build me a table.", session_id=session_id,
        )


async def _rows_for(db: AsyncSession, app_id: str, agent_id: str) -> list[AgentChatMessage]:
    """The agent's transcript, read from the app's shard.

    `agent_chat_messages` is Tier B, so it is not on the control session these
    tests drive the loop with — and the App Builder's `agent.app_id` is NULL,
    which is exactly why the app has to be passed in rather than read off the
    agent. Same reason the service routes on the caller's app.

    Filtered on `app_id` as well as `agent_id`. One shard carries every app in
    the org, and the App Builder's agent id is a constant — so any other suite
    in the run that talks to the builder leaves rows this query would otherwise
    count, and the turn-count assertions below fail with a number that has
    nothing to do with the code under test.
    """
    data = await data_for_app(db, app_id)
    return list((await data.execute(
        select(AgentChatMessage).where(
            AgentChatMessage.agent_id == agent_id,
            AgentChatMessage.app_id == app_id,
        )
    )).scalars().all())


@pytest.mark.asyncio
class TestSharedVisibilityOnWrite:
    async def test_app_builder_turn_is_written_shared(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_app_builder(db_session)
        actor_id = await _make_user(db_session)

        await _run_one_turn(db_session, agent, app_id, actor_id)

        rows = await _rows_for(db_session, app_id, agent.id)
        assert len(rows) == 2, "one user turn + one assistant turn"
        assert {r.visibility for r in rows} == {"shared"}
        # user_id is kept as the author stamp, not dropped
        assert {r.user_id for r in rows} == {actor_id}

    async def test_ordinary_agent_turn_stays_private(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        actor_id = await _make_user(db_session)

        await _run_one_turn(db_session, agent, app_id, actor_id)

        rows = await _rows_for(db_session, app_id, agent.id)
        assert len(rows) == 2
        assert {r.visibility for r in rows} == {"private"}

    async def test_app_builder_id_is_the_shared_set(self):
        """Guards against widening the policy by accident — only the App
        Builder is app-level, so no ordinary agent's scoping can change."""
        assert SHARED_HISTORY_AGENT_IDS == {SYSTEM_APP_BUILDER_AGENT_ID}


@pytest.mark.asyncio
class TestSharedVisibilityOnRead:
    async def _seed_two_users_history(self, db: AsyncSession, agent_id: str, app_id: str,
                                      session_id: str) -> tuple[str, str]:
        """user_a writes one shared turn and one pre-migration private turn;
        returns (user_a, user_b)."""
        user_a = await _make_user(db)
        user_b = await _make_user(db)
        data = await data_for_app(db, app_id)
        data.add(AgentChatMessage(
            id=str(uuid.uuid4()), agent_id=agent_id, user_id=user_a, app_id=app_id,
            role="user", content="A's shared turn", session_id=session_id, visibility="shared",
        ))
        data.add(AgentChatMessage(
            id=str(uuid.uuid4()), agent_id=agent_id, user_id=user_a, app_id=app_id,
            role="user", content="A's old private turn", session_id=session_id, visibility="private",
        ))
        await data.flush()
        return user_a, user_b

    async def test_teammate_sees_shared_but_not_pre_migration_private(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_app_builder(db_session)
        session_id = str(uuid.uuid4())
        user_a, user_b = await self._seed_two_users_history(
            db_session, agent.id, app_id, session_id,
        )

        svc = AgentService(db_session)
        seen = await svc.list_history(agent.id, user_b, session_id=session_id, app_id=app_id)

        contents = [m.content for m in seen]
        assert "A's shared turn" in contents, "teammates must see the team's build record"
        assert "A's old private turn" not in contents, (
            "history written before the shared-history migration must stay private"
        )

    async def test_author_still_sees_their_own_private_history(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_app_builder(db_session)
        session_id = str(uuid.uuid4())
        user_a, _ = await self._seed_two_users_history(
            db_session, agent.id, app_id, session_id,
        )

        svc = AgentService(db_session)
        seen = await svc.list_history(agent.id, user_a, session_id=session_id, app_id=app_id)

        assert {m.content for m in seen} == {"A's shared turn", "A's old private turn"}

    async def test_ordinary_agent_history_stays_per_user(self, db_session: AsyncSession):
        """Regression: sharing must not leak into ordinary agents."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        session_id = str(uuid.uuid4())
        user_a = await _make_user(db_session)
        user_b = await _make_user(db_session)
        data = await data_for_app(db_session, app_id)
        data.add(AgentChatMessage(
            id=str(uuid.uuid4()), agent_id=agent.id, user_id=user_a, app_id=app_id,
            role="user", content="A's private question", session_id=session_id,
            visibility="private",
        ))
        await data.flush()

        svc = AgentService(db_session)
        assert await svc.list_history(agent.id, user_b, session_id=session_id, app_id=app_id) == []
        a_sees = await svc.list_history(agent.id, user_a, session_id=session_id, app_id=app_id)
        assert [m.content for m in a_sees] == ["A's private question"]

    async def test_sessions_list_attributes_the_starter(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_app_builder(db_session)
        session_id = str(uuid.uuid4())
        user_a, user_b = await self._seed_two_users_history(
            db_session, agent.id, app_id, session_id,
        )

        svc = AgentService(db_session)
        sessions = await svc.list_sessions(agent.id, user_b, app_id=app_id)

        assert len(sessions) == 1, "B sees A's conversation in the history panel"
        assert sessions[0]["started_by"] == user_a
        assert sessions[0]["started_by_name"], "the panel needs a name to show"


@pytest.mark.asyncio
class TestSharedFlush:
    async def test_flush_removes_the_whole_shared_conversation(self, db_session: AsyncSession):
        """Clearing a shared conversation wipes teammates' turns too — which is
        exactly why the route gates it on agent:delete rather than agent:run."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_app_builder(db_session)
        session_id = str(uuid.uuid4())
        user_a = await _make_user(db_session)
        user_b = await _make_user(db_session)
        data = await data_for_app(db_session, app_id)
        for uid, who in ((user_a, "A"), (user_b, "B")):
            data.add(AgentChatMessage(
                id=str(uuid.uuid4()), agent_id=agent.id, user_id=uid, app_id=app_id,
                role="user", content=f"{who}'s turn", session_id=session_id, visibility="shared",
            ))
        await data.flush()

        svc = AgentService(db_session)
        deleted = await svc.flush_history(agent.id, user_b, session_id=session_id, app_id=app_id)

        assert deleted == 2
        assert await svc.list_history(agent.id, user_a, session_id=session_id, app_id=app_id) == []
