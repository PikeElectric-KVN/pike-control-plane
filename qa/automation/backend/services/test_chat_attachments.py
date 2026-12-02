"""Chat attachments stay with the conversation — `app/services/chat_attachments.py`.

A chat request carries its files for one turn and history is saved as text, so
the turn after an attachment (approve a plan, "now import the Lines sheet")
reached an App Builder that could no longer see the file, and
`import_records_from_csv` said it "was not uploaded on this turn". These tests
run two real loop turns against a fake model and assert on what the second
turn sends and what its tools can read.
"""
from __future__ import annotations

import base64
from collections import deque
from datetime import datetime, timedelta

from sqlalchemy import select, update

from app.models.agent_chat_message import AgentChatMessage
from app.models.chat_attachment import ChatAttachment
from app.services import chat_attachments
from app.services.agent_loop_service import AgentLoopService
from app.services.agent_service import AgentService
from app.system_tools import registry
from app.system_tools.builder_handlers import _find_attachment

from ..planes import data_for_app
from .test_agent_loop import (
    _fake_response, _make_user, _seed_app_with_anthropic_key, _text_block, patch_anthropic,
)
from .test_agent_shared_history import _make_app_builder

_CSV = "sku,qty\nA-1,3\nB-2,5\n"


def _att(name: str, body: bytes | str, mime: str) -> dict:
    raw = body.encode() if isinstance(body, str) else body
    return {"name": name, "type": mime, "data": base64.b64encode(raw).decode()}


def _all_text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))


async def _turn(db, agent, app_id, actor_id, text, attachments=None, session_id="s-1"):
    """One loop turn with the history a real invoke would replay; returns the
    request the model received."""
    prior = await AgentService(db).list_history(
        agent.id, actor_id, session_id=session_id, app_id=app_id,
    )
    patcher, fake = patch_anthropic(deque([_fake_response([_text_block("ok")], "end_turn")]))
    with patcher:
        await AgentLoopService(db).run(
            agent=agent, tools=[], app_id=app_id, actor_id=actor_id, user_input=text,
            attachments=attachments, prior_history=prior, session_id=session_id,
        )
    return fake.messages_handler.calls[-1]


async def _setup(db):
    app_id, _ = await _seed_app_with_anthropic_key(db)
    agent = await _make_app_builder(db)
    actor_id = await _make_user(db)
    return app_id, agent, actor_id


async def test_a_file_attached_on_the_plan_turn_reaches_the_build_turn(db_session):
    app_id, agent, actor_id = await _setup(db_session)

    await _turn(db_session, agent, app_id, actor_id, "plan an app from this",
                [_att("orders.csv", _CSV, "text/csv")])

    data = await data_for_app(db_session, app_id)
    saved = (await data.execute(select(AgentChatMessage.content).where(
        AgentChatMessage.app_id == app_id, AgentChatMessage.role == "user",
    ))).scalars().one()
    row = (await db_session.execute(
        select(ChatAttachment).where(ChatAttachment.app_id == app_id)
    )).scalars().one()
    assert saved.startswith("plan an app from this")
    assert f"[Attached file: orders.csv — file_id: {row.id}]" in saved

    request = await _turn(db_session, agent, app_id, actor_id, "Build exactly this plan")

    first_user = request["messages"][0]
    assert first_user["role"] == "user"
    assert "A-1" in _all_text(first_user["content"]), "the earlier CSV is re-sent where it was attached"
    assert request["messages"][-1]["content"] == "Build exactly this plan"

    # And the tools of the build turn can still read the raw file by name.
    att = _find_attachment("orders.csv")
    assert att is not None and att.get("earlier") is True
    assert base64.b64decode(att["data"]).decode() == _CSV
    assert _find_attachment(None) is att, "the only spreadsheet in the conversation"


async def test_a_file_attached_now_wins_over_an_earlier_one(db_session):
    app_id, agent, actor_id = await _setup(db_session)
    await _turn(db_session, agent, app_id, actor_id, "first", [_att("orders.csv", _CSV, "text/csv")])
    await _turn(db_session, agent, app_id, actor_id, "second",
                [_att("orders.csv", "sku,qty\nZ-9,1\n", "text/csv")])

    att = _find_attachment(None)
    assert att is not None and not att.get("earlier")
    assert "Z-9" in base64.b64decode(att["data"]).decode()
    assert "Z-9" in base64.b64decode(_find_attachment("orders.csv")["data"]).decode()


async def test_reattaching_the_same_file_reuses_its_row(db_session):
    app_id, agent, actor_id = await _setup(db_session)
    for text in ("one", "two"):
        await _turn(db_session, agent, app_id, actor_id, text, [_att("orders.csv", _CSV, "text/csv")])
    rows = (await db_session.execute(
        select(ChatAttachment).where(ChatAttachment.app_id == app_id)
    )).scalars().all()
    assert len(rows) == 1


async def test_a_large_image_is_not_resent_but_tools_still_have_it(db_session, monkeypatch):
    monkeypatch.setattr(chat_attachments, "INLINE_BASE64_LIMIT", 10)
    app_id, agent, actor_id = await _setup(db_session)
    await _turn(db_session, agent, app_id, actor_id, "here is a photo",
                [_att("site.png", b"\x89PNG not really an image", "image/png")])
    monkeypatch.setattr("app.services.attachment_parser.INLINE_BASE64_LIMIT", 10**9)

    request = await _turn(db_session, agent, app_id, actor_id, "use the photo")

    first = request["messages"][0]["content"]
    assert not any(b.get("type") == "image" for b in first if isinstance(b, dict))
    assert "Earlier attachment site.png is not re-sent" in _all_text(first)
    assert _find_attachment("site.png") is not None


async def test_files_of_another_app_or_expired_are_not_loaded(db_session):
    app_id, agent, actor_id = await _setup(db_session)
    other_app, _ = await _seed_app_with_anthropic_key(db_session)
    await _turn(db_session, agent, app_id, actor_id, "plan", [_att("orders.csv", _CSV, "text/csv")])
    row = (await db_session.execute(
        select(ChatAttachment).where(ChatAttachment.app_id == app_id)
    )).scalars().one()
    marker = f"[Attached file: orders.csv — file_id: {row.id}]"

    assert await chat_attachments.load_for_history(db_session, other_app, [marker]) == {}
    assert row.id in await chat_attachments.load_for_history(db_session, app_id, [marker])

    # Expired rows are swept the next time anything is staged.
    await db_session.execute(update(ChatAttachment).where(ChatAttachment.id == row.id)
                             .values(created_at=datetime.utcnow() - timedelta(days=8)))
    await chat_attachments.stage(db_session, app_id, [_att("other.csv", _CSV + "x", "text/csv")])
    assert await chat_attachments.load_for_history(db_session, app_id, [marker]) == {}


async def test_html_apps_keep_their_own_staging(db_session):
    """HTML apps are split and staged by `html_app_import`; storing them here as
    well would re-send the whole file every turn."""
    app_id, _, _ = await _setup(db_session)
    note = await chat_attachments.stage(
        db_session, app_id, [_att("app.html", "<html></html>", "text/html")],
    )
    assert note == ""


def test_bare_at_prefers_this_turns_file():
    from app.system_tools.builder_handlers import _resolve_attachment_refs

    now = _att("now.png", b"now", "image/png")
    earlier = {**_att("old.png", b"old", "image/png"), "earlier": True}
    registry.set_current_attachments([now, earlier])
    assert _resolve_attachment_refs({"photo": "@"})["photo"].endswith(now["data"])

    registry.set_current_attachments([earlier])
    assert _resolve_attachment_refs({"photo": "@"})["photo"].endswith(earlier["data"])
    assert _resolve_attachment_refs({"photo": "@old.png"})["photo"].endswith(earlier["data"])


async def test_a_workflow_agent_step_keeps_no_files(db_session):
    """A workflow step runs the loop with no actor and saves no history, so
    there is no later turn to reach its files — storing them would only grow
    the table with every run."""
    app_id, agent, _ = await _setup(db_session)
    patcher, _ = patch_anthropic(deque([_fake_response([_text_block("ok")], "end_turn")]))
    with patcher:
        await AgentLoopService(db_session).run(
            agent=agent, tools=[], app_id=app_id, actor_id=None, user_input="read this",
            attachments=[_att("invoice.csv", _CSV, "text/csv")],
        )
    rows = (await db_session.execute(
        select(ChatAttachment).where(ChatAttachment.app_id == app_id)
    )).scalars().all()
    assert rows == []
