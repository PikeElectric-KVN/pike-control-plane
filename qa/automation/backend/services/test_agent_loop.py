"""Tests for AgentLoopService — the multi-turn tool-execution loop.

Anthropic is mocked via a FakeAnthropic class that returns canned responses
from a queue, so these tests exercise the loop's control flow without making
real API calls.
"""
from __future__ import annotations

import asyncio
import uuid
from collections import deque
from types import SimpleNamespace
from unittest.mock import patch

import anthropic
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import MissingGreenlet
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.models.agent import Agent
from app.models.agent_chat_message import AgentChatMessage
from app.models.agent_tool import AgentTool
from app.models.app import App
from app.models.app_integration import AppIntegration, ANTHROPIC
from app.models.org import Org
from app.models.tool import Tool
from app.models.user import User
from app.core.encryption import encrypt_secret
from app.services import agent_loop_service
from app.services.agent_loop_service import (
    PLAN_PREFIX,
    AgentLoopService,
    _agent_facts,
    _checkpoint_writers,
)

from ..planes import data_for_app


async def _chat_session(db: AsyncSession, app_id: str) -> AsyncSession:
    """The session holding this app's `agent_chat_messages`.

    Tier B, so the transcript is on the app's shard and the control session
    these tests drive the loop with does not have the table at all. Same
    session the loop just wrote through, so the rows are visible uncommitted.
    """
    return await data_for_app(db, app_id)


# ── Fake Anthropic client ──────────────────────────────────────────────────


class _FakeUsage:
    def __init__(self, input_tokens: int = 10, output_tokens: int = 20):
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


def _system_text(system) -> str:
    """`system` goes out as a block list when it carries a cache breakpoint."""
    return system if isinstance(system, str) else "".join(b["text"] for b in system)


def _text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def _tool_use_block(name: str, input_data: dict, block_id: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        type="tool_use",
        id=block_id or f"toolu_{uuid.uuid4().hex[:8]}",
        name=name,
        input=input_data,
    )


def _fake_response(content_blocks: list, stop_reason: str, in_tokens: int = 10, out_tokens: int = 20):
    return SimpleNamespace(
        content=content_blocks,
        stop_reason=stop_reason,
        usage=_FakeUsage(in_tokens, out_tokens),
    )


class _FakeStream:
    """`client.messages.stream(**kwargs)` — an async CM yielding no SSE events.

    The loop only needs `get_final_message()`; the per-token events it iterates
    are an optional progress nicety, so an empty stream exercises the same path.
    """

    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def _empty():
            return
            yield  # pragma: no cover - makes this an async generator
        return _empty()

    async def get_final_message(self):
        return self.response


class _FakeMessages:
    def __init__(self, queue: deque):
        self.queue = queue
        self.calls: list[dict] = []

    def _next(self, kwargs):
        self.calls.append(kwargs)
        if not self.queue:
            raise AssertionError("FakeAnthropic queue is empty — loop made more turns than expected")
        item = self.queue.popleft()
        # Queue an exception to make THIS turn fail — how the provider-error
        # tests reproduce a 529 or a bug arriving mid-loop.
        if isinstance(item, BaseException):
            raise item
        return item

    async def create(self, **kwargs):
        return self._next(kwargs)

    def stream(self, **kwargs):
        return _FakeStream(self._next(kwargs))


class _FakeAnthropic:
    """Drop-in replacement for `anthropic.AsyncAnthropic(api_key=...)`."""

    def __init__(self, queue: deque):
        self.queue = queue
        self.messages_handler = _FakeMessages(queue)

    def __call__(self, *args, **kwargs):
        # Constructor invocation: `anthropic.AsyncAnthropic(api_key=...)`
        # returns an object with a .messages attribute. We return self.
        return self

    @property
    def messages(self):
        return self.messages_handler


def patch_anthropic(queue: deque):
    """Patch `anthropic.AsyncAnthropic` so the loop sees our fake client."""
    fake = _FakeAnthropic(queue)
    return patch("anthropic.AsyncAnthropic", new=fake), fake


# ── DB fixtures ────────────────────────────────────────────────────────────


async def _seed_app_with_anthropic_key(db: AsyncSession) -> tuple[str, str]:
    """Create org + app + Anthropic integration. Returns (app_id, org_id)."""
    org = Org(
        id=str(uuid.uuid4()),
        name="Loop Test Org",
        slug=f"loop-test-{uuid.uuid4().hex[:8]}",
    )
    db.add(org)
    await db.flush()

    app_row = App(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="Loop Test App",
        status="draft",
    )
    db.add(app_row)
    await db.flush()

    # Anthropic integration must be configured per app for the loop to find a key
    db.add(AppIntegration(
        id=str(uuid.uuid4()),
        app_id=app_row.id,
        integration_type=ANTHROPIC,
        encrypted_value=encrypt_secret("sk-ant-test-key"),
        metadata_json=None,
        created_by_user_id=None,
    ))
    await db.flush()

    return app_row.id, org.id


async def _make_agent(db: AsyncSession, app_id: str | None, *, is_system: bool = False) -> Agent:
    agent = Agent(
        id=str(uuid.uuid4()),
        app_id=app_id,
        is_system=is_system,
        name="Test Agent",
        model="claude-haiku-4-5-20251001",
        max_tokens=2048,
    )
    db.add(agent)
    await db.flush()
    return agent


async def _make_user_tool(db: AsyncSession, app_id: str, code: str) -> Tool:
    tool = Tool(
        id=str(uuid.uuid4()),
        app_id=app_id,
        is_system=False,
        name="echo_input",
        description="Returns its input.",
        code=code,
        input_schema={"type": "object", "properties": {"msg": {"type": "string"}}},
    )
    db.add(tool)
    await db.flush()
    return tool


async def _attach_tool(db: AsyncSession, agent: Agent, tool: Tool, sort_order: int = 0):
    db.add(AgentTool(agent_id=agent.id, tool_id=tool.id, sort_order=sort_order))
    await db.flush()


async def _make_user(db: AsyncSession) -> str:
    user = User(
        id=str(uuid.uuid4()),
        email=f"loop-test-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="not-a-real-hash",
        full_name="Loop Tester",
    )
    db.add(user)
    await db.flush()
    return user.id


# ── Tests ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestAgentLoop:
    async def test_text_only_response_ends_immediately(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        actor_id = await _make_user(db_session)

        queue = deque([
            _fake_response(
                [_text_block("Hello, world.")],
                stop_reason="end_turn",
            ),
        ])
        patcher, fake = patch_anthropic(queue)
        with patcher:
            svc = AgentLoopService(db_session)
            result = await svc.run(
                agent=agent, tools=[],
                app_id=app_id, actor_id=actor_id,
                user_input="Hi.",
            )

        assert result.response_text == "Hello, world."
        assert result.tool_calls == []
        assert result.iterations == 1
        assert result.input_tokens == 10
        assert result.output_tokens == 20
        # FakeAnthropic queue should be empty (single call)
        assert len(fake.messages_handler.calls) == 1

    async def test_requests_are_cached_and_cache_reads_are_counted(self, db_session: AsyncSession):
        """Every hop resends tools + system + the whole history; uncached, one
        App Builder build billed 10M input tokens. The system prompt carries a
        breakpoint (caching tools + system), the request carries top-level
        automatic caching for the growing history, and `input_tokens` still
        counts the cached share so the counter means the same thing."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        agent.system_prompt = "You are a careful builder."
        await db_session.flush()
        actor_id = await _make_user(db_session)

        response = _fake_response([_text_block("Done.")], stop_reason="end_turn", in_tokens=7)
        response.usage.cache_read_input_tokens = 900
        response.usage.cache_creation_input_tokens = 100
        patcher, fake = patch_anthropic(deque([response]))
        with patcher:
            result = await AgentLoopService(db_session).run(
                agent=agent, tools=[], app_id=app_id, actor_id=actor_id, user_input="Hi.",
            )

        sent = fake.messages_handler.calls[0]
        assert sent["cache_control"] == {"type": "ephemeral"}
        assert sent["system"][-1]["cache_control"] == {"type": "ephemeral"}
        assert sent["system"][-1]["text"].startswith("You are a careful builder.")
        assert result.input_tokens == 7 + 900 + 100
        assert result.cache_read_input_tokens == 900

    async def test_tool_call_then_text_finalizes(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        # User tool: sandboxed code that simply echoes input into `result`.
        tool = await _make_user_tool(
            db_session, app_id=app_id,
            code="result = {'echoed': input.get('msg', '')}",
        )
        await _attach_tool(db_session, agent, tool)
        actor_id = await _make_user(db_session)

        queue = deque([
            _fake_response(
                [_tool_use_block("echo_input", {"msg": "ping"}, block_id="toolu_1")],
                stop_reason="tool_use",
            ),
            _fake_response(
                [_text_block("All done.")],
                stop_reason="end_turn",
            ),
        ])
        patcher, fake = patch_anthropic(queue)
        with patcher:
            svc = AgentLoopService(db_session)
            result = await svc.run(
                agent=agent, tools=[tool],
                app_id=app_id, actor_id=actor_id,
                user_input="Use the tool.",
            )

        assert result.iterations == 2
        assert result.response_text == "All done."
        assert len(result.tool_calls) == 1
        tc = result.tool_calls[0]
        assert tc.tool_name == "echo_input"
        assert tc.input == {"msg": "ping"}
        assert tc.error is None
        # User tool output comes wrapped from run_tool_code: {'result': ..., 'logs': ...}
        assert isinstance(tc.output, dict) and tc.output.get("result") == {"echoed": "ping"}

        # Token accumulation across turns
        assert result.input_tokens == 20
        assert result.output_tokens == 40

        # Second Claude call should include the tool_result we fed back
        assert len(fake.messages_handler.calls) == 2
        second_call_messages = fake.messages_handler.calls[1]["messages"]
        # Last message is the tool_result back to Claude
        last_msg = second_call_messages[-1]
        assert last_msg["role"] == "user"
        assert isinstance(last_msg["content"], list)
        assert last_msg["content"][0]["type"] == "tool_result"
        assert last_msg["content"][0]["tool_use_id"] == "toolu_1"

    async def test_chat_history_rollup_persisted(self, db_session: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        actor_id = await _make_user(db_session)

        queue = deque([
            _fake_response([_text_block("Reply.")], stop_reason="end_turn"),
        ])
        patcher, _ = patch_anthropic(queue)
        with patcher:
            await AgentLoopService(db_session).run(
                agent=agent, tools=[],
                app_id=app_id, actor_id=actor_id,
                user_input="Question.",
            )

        rows = (await (await _chat_session(db_session, agent.app_id)).execute(
            select(AgentChatMessage)
            .where(AgentChatMessage.agent_id == agent.id, AgentChatMessage.user_id == actor_id)
            .order_by(AgentChatMessage.created_at)
        )).scalars().all()

        assert len(rows) == 2
        assert rows[0].role == "user" and rows[0].content == "Question."
        assert rows[1].role == "assistant" and rows[1].content == "Reply."
        assert rows[1].input_tokens == 10
        assert rows[1].output_tokens == 20
        # No tool calls → tool_calls JSON is null, not an empty list
        assert rows[1].tool_calls is None

    async def test_tool_output_with_datetime_persists(self, db_session: AsyncSession):
        """Tool outputs containing datetimes (e.g. record rows from
        ai_builder.query_records) must not break the tool_calls JSON column
        flush — they get deep-coerced to strings."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        tool = await _make_user_tool(
            db_session, app_id=app_id,
            code=(
                "from datetime import datetime\n"
                "result = {'title': 'Executive Summary',"
                " 'created_at': datetime(2026, 7, 15, 12, 0, 0)}"
            ),
        )
        await _attach_tool(db_session, agent, tool)
        actor_id = await _make_user(db_session)

        queue = deque([
            _fake_response(
                [_tool_use_block("echo_input", {"msg": "fetch"}, block_id="toolu_dt")],
                stop_reason="tool_use",
            ),
            _fake_response([_text_block("Found it.")], stop_reason="end_turn"),
        ])
        patcher, _ = patch_anthropic(queue)
        with patcher:
            result = await AgentLoopService(db_session).run(
                agent=agent, tools=[tool],
                app_id=app_id, actor_id=actor_id,
                user_input="Fetch the record.",
            )

        assert result.tool_calls[0].error is None

        row = (await (await _chat_session(db_session, agent.app_id)).execute(
            select(AgentChatMessage)
            .where(AgentChatMessage.agent_id == agent.id, AgentChatMessage.role == "assistant")
        )).scalar_one()
        persisted = row.tool_calls[0]["output"]["result"]
        assert persisted["title"] == "Executive Summary"
        assert persisted["created_at"] == "2026-07-15 12:00:00"

    async def test_max_iterations_cap_pauses_with_progress(self, db_session: AsyncSession):
        """Running out of hops is a checkpoint, not an error.

        The old behaviour raised 422 *after* the tool calls had already mutated
        the app, so the user got an error, a silently changed app and no
        transcript. Now the turn comes back paused, with done/pending, and is
        persisted so a later "continue" can replay it.
        """
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        tool = await _make_user_tool(db_session, app_id=app_id, code="result = 'ok'")
        await _attach_tool(db_session, agent, tool)
        actor_id = await _make_user(db_session)

        queue = deque(
            [
                _fake_response(
                    [_tool_use_block("echo_input", {"msg": f"loop{i}"})],
                    stop_reason="tool_use",
                )
                for i in range(2)
            ]
            # The tool-free wrap-up call the loop makes once it's out of hops.
            + [_fake_response(
                [_text_block("DONE:\n- Echoed the first message\nPENDING:\n- Echo the rest")],
                stop_reason="end_turn",
            )]
        )
        patcher, _ = patch_anthropic(queue)
        with patcher:
            result = await AgentLoopService(db_session).run(
                agent=agent, tools=[tool],
                app_id=app_id, actor_id=actor_id,
                user_input="Loop forever.",
                max_iterations=2,
            )

        assert result.status == "paused"
        assert result.pause_reason == "hop_limit"
        assert result.done_items == ["Echoed the first message"]
        assert result.pending_items == ["Echo the rest"]
        # The checkpoint is the reply text, so the user sees where it got to…
        assert "Echoed the first message" in result.response_text
        # …and it's in the transcript, which is what a later continue replays.
        row = (await (await _chat_session(db_session, agent.app_id)).execute(
            select(AgentChatMessage)
            .where(AgentChatMessage.agent_id == agent.id, AgentChatMessage.role == "assistant")
        )).scalar_one()
        assert "Echo the rest" in row.content

    async def test_paused_turn_falls_back_to_executed_tools(self, db_session: AsyncSession):
        """When the wrap-up call fails the card is built from what actually ran,
        so it's never blank on an app that was demonstrably changed."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        tool = await _make_user_tool(db_session, app_id=app_id, code="result = 'ok'")
        await _attach_tool(db_session, agent, tool)
        actor_id = await _make_user(db_session)

        # Only one response queued: the wrap-up call finds the queue empty and
        # raises, which must degrade rather than propagate.
        queue = deque([
            _fake_response([_tool_use_block("echo_input", {"msg": "once"})], stop_reason="tool_use"),
        ])
        patcher, _ = patch_anthropic(queue)
        with patcher:
            result = await AgentLoopService(db_session).run(
                agent=agent, tools=[tool],
                app_id=app_id, actor_id=actor_id,
                user_input="Loop forever.",
                max_iterations=1,
            )

        assert result.status == "paused"
        assert result.done_items == ["echo input"]
        assert result.pending_items == []

    async def test_missing_anthropic_key_raises(self, db_session: AsyncSession):
        # App has NO Anthropic integration configured — the loop should refuse to start.
        org = Org(id=str(uuid.uuid4()), name="No-Key Org", slug=f"nokey-{uuid.uuid4().hex[:8]}")
        db_session.add(org)
        await db_session.flush()
        app_row = App(id=str(uuid.uuid4()), org_id=org.id, name="No-Key App", status="draft")
        db_session.add(app_row)
        await db_session.flush()
        agent = await _make_agent(db_session, app_id=app_row.id)

        svc = AgentLoopService(db_session)
        with pytest.raises(PikeException) as exc:
            await svc.run(
                agent=agent, tools=[],
                app_id=app_row.id, actor_id=None,
                user_input="anything",
            )
        assert exc.value.code == "ANTHROPIC_NOT_CONFIGURED"

    async def test_unregistered_system_tool_returns_clean_error(self, db_session: AsyncSession):
        """A system tool whose handler isn't in the registry should produce a
        readable error string fed back to Claude, not crash the whole loop."""
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        # System tool with a name no handler is registered for.
        sys_tool = Tool(
            id=str(uuid.uuid4()),
            app_id=None,
            is_system=True,
            name="ai_builder.totally_not_a_real_tool",
            description="A tool the registry doesn't know about.",
            code="# unregistered",
            input_schema={"type": "object", "properties": {}},
        )
        db_session.add(sys_tool)
        await db_session.flush()
        await _attach_tool(db_session, agent, sys_tool)

        queue = deque([
            _fake_response(
                [_tool_use_block("ai_builder_totally_not_a_real_tool", {})],
                stop_reason="tool_use",
            ),
            _fake_response([_text_block("Couldn't run that.")], stop_reason="end_turn"),
        ])
        patcher, _ = patch_anthropic(queue)
        with patcher:
            result = await AgentLoopService(db_session).run(
                agent=agent, tools=[sys_tool],
                app_id=app_id, actor_id=None,
                user_input="Make a customers table.",
            )

        assert result.iterations == 2
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].error is not None
        assert "SYSTEM_TOOL_NOT_REGISTERED" in result.tool_calls[0].error


@pytest.mark.asyncio
class TestPlanTurn:
    """Plan mode: no tools in the request, and the turn IS saved.

    Regression: plans used to be dropped instead of persisted, so a follow-up
    ("make it simpler") replayed a history that didn't contain the plan and the
    agent answered as if the conversation had never happened.
    """

    async def _run_plan(self, db_session, queue):
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        actor_id = await _make_user(db_session)
        tool = await _make_user_tool(db_session, app_id, "result = input")
        await _attach_tool(db_session, agent, tool)

        patcher, fake = patch_anthropic(queue)
        with patcher:
            events = [
                e async for e in AgentLoopService(db_session).run_streaming(
                    agent=agent, tools=[tool], app_id=app_id, actor_id=actor_id,
                    user_input="Build me a CRM.", plan_only=True,
                )
            ]
        return agent, actor_id, fake, events[-1]

    async def test_plan_turn_is_persisted_and_tagged(self, db_session: AsyncSession):
        queue = deque([_fake_response([_text_block("1. Add a Contacts table.")], stop_reason="end_turn")])
        agent, actor_id, fake, done = await self._run_plan(db_session, queue)

        assert done["type"] == "done" and done["plan_only"] is True
        assert done["response"].startswith(PLAN_PREFIX)
        assert "1. Add a Contacts table." in done["response"]

        rows = (await (await _chat_session(db_session, agent.app_id)).execute(
            select(AgentChatMessage)
            .where(AgentChatMessage.agent_id == agent.id, AgentChatMessage.user_id == actor_id)
            .order_by(AgentChatMessage.created_at)
        )).scalars().all()
        assert [r.role for r in rows] == ["user", "assistant"]
        assert rows[0].content == "Build me a CRM."
        assert rows[1].content.startswith(PLAN_PREFIX)
        # A plan executes nothing.
        assert not rows[1].tool_calls

    async def test_plan_request_carries_no_tools(self, db_session: AsyncSession):
        queue = deque([_fake_response([_text_block("1. Add a Contacts table.")], stop_reason="end_turn")])
        _agent, _actor, fake, _done = await self._run_plan(db_session, queue)

        kwargs = fake.messages_handler.calls[0]
        assert "tools" not in kwargs
        assert "tool_choice" not in kwargs
        # This agent has no inspection tool, so no app state is disclosed.
        assert "<app_state>" not in _system_text(kwargs["system"])

    async def test_planning_agent_with_inspect_schema_gets_the_live_app_state(
        self, db_session: AsyncSession,
    ):
        # Without tools the model can't inspect the app itself, so the loop runs
        # inspect_schema for it — otherwise a plan for an EXISTING app is blind.
        app_id, _ = await _seed_app_with_anthropic_key(db_session)
        agent = await _make_agent(db_session, app_id=app_id)
        actor_id = await _make_user(db_session)
        inspect = Tool(
            id=str(uuid.uuid4()), app_id=None, is_system=True,
            name="ai_builder.inspect_schema",
            description="Snapshot of the app.",
            code="# system",
            input_schema={"type": "object", "properties": {}},
        )
        db_session.add(inspect)
        await db_session.flush()
        await _attach_tool(db_session, agent, inspect)

        queue = deque([_fake_response([_text_block("1. Add a Contacts table.")], stop_reason="end_turn")])
        patcher, fake = patch_anthropic(queue)
        with patcher:
            async for _e in AgentLoopService(db_session).run_streaming(
                agent=agent, tools=[inspect], app_id=app_id, actor_id=actor_id,
                user_input="Add invoicing.", plan_only=True,
            ):
                pass

        system = _system_text(fake.messages_handler.calls[0]["system"])
        assert "<app_state>" in system
        assert '"tables"' in system      # the real handler's payload
        assert "tools" not in fake.messages_handler.calls[0]

    async def test_empty_plan_is_still_tagged(self, db_session: AsyncSession):
        # The model said nothing; the UI needs the tag to show its empty state.
        queue = deque([_fake_response([_text_block("")], stop_reason="end_turn")])
        _agent, _actor, _fake, done = await self._run_plan(db_session, queue)
        assert done["response"] == PLAN_PREFIX


def _api_status_error(status: int, message: str) -> anthropic.APIStatusError:
    """A real `anthropic.APIStatusError`, so the translation is tested against
    the SDK's own class rather than a stand-in that merely looks like it."""
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"error": {"message": message}}
    response = httpx.Response(status, request=request, json=body)
    return anthropic.APIStatusError(message, response=response, body=body)


@pytest.mark.asyncio
class TestProviderFailure:
    """A turn that dies on the provider used to lose its own transcript.

    Every system tool commits as it runs and the stream route swallows the
    exception, so the app kept the half-finished work while the conversation
    had no record of it — and the next turn re-planned against a history one
    step behind the database. These cover both halves of the fix: the turn is
    checkpointed, and the error says what actually happened.
    """

    async def _run_until_failure(self, db: AsyncSession, failure: BaseException):
        app_id, _ = await _seed_app_with_anthropic_key(db)
        agent = await _make_agent(db, app_id=app_id)
        tool = await _make_user_tool(db, app_id=app_id, code="result = 'ok'")
        await _attach_tool(db, agent, tool)
        actor_id = await _make_user(db)

        # One real tool call lands, then the provider dies on the next turn.
        queue = deque([
            _fake_response([_tool_use_block("echo_input", {"msg": "first"})], stop_reason="tool_use"),
            failure,
        ])
        patcher, _ = patch_anthropic(queue)
        svc = AgentLoopService(db)
        with patcher:
            with pytest.raises(BaseException) as exc:  # noqa: PT011 — type is the assertion
                await svc.run(
                    agent=agent, tools=[tool],
                    app_id=app_id, actor_id=actor_id,
                    user_input="Do the thing.",
                )
        return agent, exc.value

    async def _assistant_row(self, db: AsyncSession, agent: Agent) -> AgentChatMessage:
        return (await (await _chat_session(db, agent.app_id)).execute(
            select(AgentChatMessage)
            .where(AgentChatMessage.agent_id == agent.id, AgentChatMessage.role == "assistant")
        )).scalar_one()

    async def test_overloaded_is_readable_and_checkpointed(self, db_session: AsyncSession):
        agent, err = await self._run_until_failure(
            db_session, _api_status_error(529, "Overloaded"),
        )
        assert isinstance(err, PikeException)
        assert err.code == "AI_PROVIDER_OVERLOADED"
        # The old behaviour was one generic sentence for every cause.
        assert "overloaded" in err.message.lower()

        # The tool that ran is in the transcript, so a retry doesn't redo it.
        row = await self._assistant_row(db_session, agent)
        assert "echo input" in row.content
        assert row.tool_calls and row.tool_calls[0]["tool_name"] == "echo_input"

    async def test_rate_limit_and_auth_are_distinguished(self, db_session: AsyncSession):
        _agent, err = await self._run_until_failure(
            db_session, _api_status_error(429, "rate limited"),
        )
        assert err.code == "AI_PROVIDER_RATE_LIMIT"

        _agent2, err2 = await self._run_until_failure(
            db_session, _api_status_error(401, "invalid x-api-key"),
        )
        assert err2.code == "AI_PROVIDER_AUTH"

    async def test_prompt_too_long_surfaces_the_providers_own_reason(
        self, db_session: AsyncSession,
    ):
        _agent, err = await self._run_until_failure(
            db_session,
            _api_status_error(400, "prompt is too long: 250123 tokens > 200000 maximum"),
        )
        assert err.code == "AI_PROVIDER_REQUEST_REJECTED"
        # Without the detail the user can't tell a too-long prompt from an
        # outage, and the two need opposite responses.
        assert "250123 tokens" in err.message

    async def test_our_own_bug_is_not_dressed_up_as_an_outage(
        self, db_session: AsyncSession,
    ):
        """A non-provider exception must keep its type and traceback — telling
        the user to 'try again in a moment' would bury a real defect."""
        agent, err = await self._run_until_failure(db_session, ValueError("boom"))
        assert isinstance(err, ValueError)
        assert not isinstance(err, PikeException)
        # Still checkpointed: the work it did before the bug is on the record.
        row = await self._assistant_row(db_session, agent)
        assert "echo input" in row.content


@pytest.mark.asyncio
class TestClientDisconnect:
    """A browser refresh mid-build used to erase the turn that was running.

    The whole turn executes inside the SSE request's generator, so Starlette
    cancels it the moment the connection drops. Cancellation arrives as
    `CancelledError` — a `BaseException` — which `except Exception` never sees,
    so nothing was written. Meanwhile every system tool that had already run was
    committed: the user came back to a changed app and a transcript saying the
    turn had never happened, and the next turn re-planned from that.
    """

    async def _seed(self, db: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db)
        agent = await _make_agent(db, app_id=app_id)
        tool = await _make_user_tool(db, app_id=app_id, code="result = 'ok'")
        await _attach_tool(db, agent, tool)
        actor_id = await _make_user(db)
        return app_id, agent, tool, actor_id

    def _one_tool_then(self, interruption: BaseException) -> deque:
        """A turn that gets one real tool call in before the client vanishes."""
        return deque([
            _fake_response([_tool_use_block("echo_input", {"msg": "first"})], stop_reason="tool_use"),
            interruption,
        ])

    def _capture(self, monkeypatch) -> dict:
        """Stand in for the detached writer and keep what it was handed."""
        captured: dict = {}

        async def _record(facts, app_id, actor_id, user_input, result, session_id):
            captured["facts"] = facts
            captured["result"] = result
            captured["user_input"] = user_input

        monkeypatch.setattr(agent_loop_service, "_write_checkpoint_detached", _record)
        return captured

    async def _drain_checkpoints(self, before: set) -> None:
        """Wait for the writers this test spawned.

        The handler deliberately only *schedules* the write — it has no await
        left to spend (see `_checkpoint_disconnect`) — so nothing has run yet
        when the loop re-raises.
        """
        writers = set(_checkpoint_writers) - before
        assert len(writers) == 1, "the disconnect was not checkpointed at all"
        await asyncio.gather(*writers)

    async def test_a_refresh_mid_turn_records_what_already_ran(
        self, db_session: AsyncSession,
    ):
        app_id, agent, tool, actor_id = await self._seed(db_session)
        # Committed on purpose: the checkpoint is written on a session of its
        # own (the request's is being torn down under cancellation), so it can
        # only see committed rows — the production situation exactly.
        await db_session.commit()

        patcher, _ = patch_anthropic(self._one_tool_then(asyncio.CancelledError()))
        before = set(_checkpoint_writers)
        with patcher:
            with pytest.raises(asyncio.CancelledError):
                await AgentLoopService(db_session).run(
                    agent=agent, tools=[tool], app_id=app_id,
                    actor_id=actor_id, user_input="Build me a thing.",
                )
        await self._drain_checkpoints(before)

        row = (await (await _chat_session(db_session, app_id)).execute(
            select(AgentChatMessage).where(
                AgentChatMessage.agent_id == agent.id,
                AgentChatMessage.role == "assistant",
            )
        )).scalar_one()
        # The tool that ran is on the record, so the reloaded page shows it and
        # a continue doesn't redo it.
        assert "echo input" in row.content
        assert row.tool_calls and row.tool_calls[0]["tool_name"] == "echo_input"

    async def test_the_record_reads_as_an_interruption_not_a_provider_failure(
        self, db_session: AsyncSession, monkeypatch,
    ):
        """History is replayed to the model as text, so this wording is what the
        next turn acts on. Told the provider failed, it retries the call it
        already made; told it was interrupted, it picks up the build."""
        app_id, agent, tool, actor_id = await self._seed(db_session)
        captured = self._capture(monkeypatch)

        patcher, _ = patch_anthropic(self._one_tool_then(asyncio.CancelledError()))
        before = set(_checkpoint_writers)
        with patcher:
            with pytest.raises(asyncio.CancelledError):
                await AgentLoopService(db_session).run(
                    agent=agent, tools=[tool], app_id=app_id,
                    actor_id=actor_id, user_input="Build me a thing.",
                )
        await self._drain_checkpoints(before)

        result = captured["result"]
        assert result.status == "interrupted"
        assert result.pause_reason == "disconnected"
        assert result.done_items, "the done-list is what the next turn skips redoing"
        assert "refreshed" in result.response_text
        assert "model failed" not in result.response_text
        # The user's own message is persisted alongside it, or the transcript
        # shows a reply to nothing.
        assert captured["user_input"] == "Build me a thing."

    async def test_the_snapshot_crosses_over_not_the_orm_agent(
        self, db_session: AsyncSession, monkeypatch,
    ):
        """The writer runs on its own session. Handing it the live `Agent` would
        put an instance of the dying request's session into another one, whose
        first attribute read is a lazy reload — the MissingGreenlet this loop has
        already been bitten by twice."""
        app_id, agent, tool, actor_id = await self._seed(db_session)
        captured = self._capture(monkeypatch)

        patcher, _ = patch_anthropic(self._one_tool_then(asyncio.CancelledError()))
        before = set(_checkpoint_writers)
        with patcher:
            with pytest.raises(asyncio.CancelledError):
                await AgentLoopService(db_session).run(
                    agent=agent, tools=[tool], app_id=app_id,
                    actor_id=actor_id, user_input="Build me a thing.",
                )
        await self._drain_checkpoints(before)

        assert not isinstance(captured["facts"], Agent)
        assert captured["facts"].id == agent.id

    async def test_closing_the_stream_is_checkpointed_too(
        self, db_session: AsyncSession, monkeypatch,
    ):
        """Not every disconnect arrives as a cancellation. When the generator is
        parked on a `yield` the client's departure closes it with `GeneratorExit`
        instead — the same loss, so the same checkpoint. It is also why the
        handler may not await: awaiting under `GeneratorExit` turns into
        "async generator ignored GeneratorExit" and the record is lost again.
        """
        app_id, agent, tool, actor_id = await self._seed(db_session)
        captured = self._capture(monkeypatch)

        patcher, _ = patch_anthropic(self._one_tool_then(asyncio.CancelledError()))
        gen = AgentLoopService(db_session).run_streaming(
            agent=agent, tools=[tool], app_id=app_id,
            actor_id=actor_id, user_input="Build me a thing.",
        )
        before = set(_checkpoint_writers)
        with patcher:
            await gen.__anext__()   # parks on the post-turn token tick
            await gen.aclose()
        await self._drain_checkpoints(before)

        assert captured["result"].pause_reason == "disconnected"

    async def test_cancellation_is_not_swallowed(
        self, db_session: AsyncSession, monkeypatch,
    ):
        """Checkpointing must not turn a cancellation into a normal return —
        the request is over, and a loop that kept going would keep calling the
        provider for a client that is no longer listening."""
        app_id, agent, tool, actor_id = await self._seed(db_session)
        self._capture(monkeypatch)

        patcher, fake = patch_anthropic(self._one_tool_then(asyncio.CancelledError()))
        before = set(_checkpoint_writers)
        with patcher:
            with pytest.raises(asyncio.CancelledError):
                await AgentLoopService(db_session).run(
                    agent=agent, tools=[tool], app_id=app_id,
                    actor_id=actor_id, user_input="Build me a thing.",
                )
        await self._drain_checkpoints(before)
        assert len(fake.messages_handler.calls) == 2, "the loop kept going after the disconnect"


@pytest.mark.asyncio
class TestSessionExpiry:
    """A recovery rollback inside a tool used to kill the whole turn.

    `db.rollback()` expires every ORM instance in the session (`expire_on_commit`
    is False everywhere, but that flag does not cover rollback). The loop then
    read `agent.model` on the next hop, which became a lazy reload -- implicit
    IO inside an AsyncSession, i.e. MissingGreenlet.

    What made it so hard to see: the rollbacks that trigger it are recovery
    paths that swallow their error and carry on (a failed workflow enqueue, a
    failed default view), so the tool call still reported success. The turn
    died one hop later on an unrelated-looking line, long after the tools had
    committed their work -- which is why the app gained tables and records
    while the chat showed only "The agent stream failed unexpectedly".
    """

    async def _seed(self, db: AsyncSession):
        app_id, _ = await _seed_app_with_anthropic_key(db)
        agent = await _make_agent(db, app_id=app_id)
        tool = await _make_user_tool(db, app_id=app_id, code="result = 'ok'")
        await _attach_tool(db, agent, tool)
        actor_id = await _make_user(db)
        return app_id, agent, tool, actor_id

    @staticmethod
    def _expire_after_each_tool(svc: AgentLoopService, db: AsyncSession, agent: Agent):
        """Leave `agent` in exactly the state a rollback leaves it in.

        `session.expire()` rather than a real `rollback()` so the assertion is
        about the expiry alone -- a rollback would also discard the seed rows
        this test depends on, and fail for a reason that isn't the bug.
        """
        original = svc._execute_tool

        async def _wrapped(**kwargs):
            invocation = await original(**kwargs)
            db.expire(agent)
            return invocation

        svc._execute_tool = _wrapped

    async def test_turn_survives_an_expired_agent(self, db_session: AsyncSession):
        app_id, agent, tool, actor_id = await self._seed(db_session)
        agent_id = agent.id          # the row is expired by the time we assert
        queue = deque([
            _fake_response([_tool_use_block("echo_input", {"msg": "x"})], stop_reason="tool_use"),
            _fake_response([_text_block("All done.")], stop_reason="end_turn"),
        ])
        patcher, _ = patch_anthropic(queue)
        svc = AgentLoopService(db_session)
        self._expire_after_each_tool(svc, db_session, agent)

        with patcher:
            result = await svc.run(
                agent=agent, tools=[tool], app_id=app_id,
                actor_id=actor_id, user_input="Do the thing.",
            )

        # Before the fix this raised MissingGreenlet from `agent.model`.
        assert result.status == "complete"
        assert result.response_text == "All done."

        # The second half of the bug: `_persist_and_audit` read `agent.id`, so
        # even the checkpoint write failed. The transcript must exist.
        row = (await (await _chat_session(db_session, app_id)).execute(
            select(AgentChatMessage).where(
                AgentChatMessage.agent_id == agent_id,
                AgentChatMessage.role == "assistant",
            )
        )).scalar_one()
        assert row.content == "All done."
        assert row.tool_calls and row.tool_calls[0]["tool_name"] == "echo_input"

    async def test_snapshot_survives_expiry_but_the_orm_row_does_not(
        self, db_session: AsyncSession,
    ):
        """The snapshot answers from memory; the ORM row still cannot."""
        _app_id, agent, _tool, _actor = await self._seed(db_session)
        agent_id, agent_model = agent.id, agent.model     # read while still live

        svc = AgentLoopService(db_session)
        svc._facts = _agent_facts(agent)
        db_session.expire(agent)

        facts = svc._facts_for(agent)
        assert facts.id == agent_id
        assert facts.model == agent_model

        # And the thing the loop used to do instead, to show the bug is real
        # rather than hypothetical: touching the expired row wants IO.
        with pytest.raises(MissingGreenlet):
            _ = agent.model
