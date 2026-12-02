"""An AI build must leave a restore point behind.

Regenerating a page overwrites its html/css/js in place. Checkpoints existed but
were written only by an explicit user click, so in practice none were ever taken
— the dev database held zero rows — and a refine that came back worse than what
it replaced had nothing to roll back to. These tests pin the automatic snapshot
that closes that, and the three cases where NOT writing one is the correct
answer: a first build has nothing to lose, an unattributable build would store a
row no list query can reach, and a snapshot failure must never sink the build it
was protecting.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.models.ai_checkpoint import AICheckpoint
from app.models.app import App
from app.models.org import Org
from app.models.user import User
from app.services import ai_checkpoint_service as acs

RES = "res-cp-1"

PAGE = {"html": "<p>v1</p>", "css": "p{}", "js": "var v=1;"}


@pytest_asyncio.fixture
async def scope(db_session):
    """A real org/app/user. `ai_checkpoints` carries FKs to apps and users, and
    `record_auto` swallows failures by design — so seeding fakes would make every
    assertion here pass against a row that was never written."""
    suffix = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name="CP Org", slug=f"cp-org-{suffix}")
    user = User(
        id=str(uuid.uuid4()), email=f"cp-{suffix}@example.com",
        hashed_password="x", full_name="CP Tester",
    )
    db_session.add_all([org, user])
    await db_session.flush()
    app = App(id=str(uuid.uuid4()), org_id=org.id, name="CP App")
    db_session.add(app)
    await db_session.flush()
    return {"app_id": app.id, "user_id": user.id}


async def _rows(db, resource_id: str = RES) -> list[AICheckpoint]:
    r = await db.execute(
        select(AICheckpoint)
        .where(AICheckpoint.resource_id == resource_id)
        .order_by(AICheckpoint.created_at.asc())
    )
    return list(r.scalars().all())


@pytest.mark.asyncio
async def test_build_leaves_a_restore_point(db_session, scope):
    cp = await acs.record_auto(
        db_session, app_id=scope['app_id'], user_id=scope['user_id'], resource_type="section",
        resource_id=RES, prompt="make it sortable", content=PAGE,
    )
    assert cp is not None
    assert cp.content == PAGE
    assert cp.label == 'Before: "make it sortable"'
    assert len(await _rows(db_session)) == 1


@pytest.mark.asyncio
async def test_snapshot_is_a_copy_not_a_reference(db_session, scope):
    """The caller hands over the live ORM dict and then mutates it (carrying the
    chat transcript forward). A stored reference would let that rewrite history."""
    live = {"html": "<p>original</p>", "css": "", "js": ""}
    cp = await acs.record_auto(
        db_session, app_id=scope['app_id'], user_id=scope['user_id'], resource_type="section",
        resource_id="res-copy", prompt="p", content=live,
    )
    live["html"] = "<p>MUTATED AFTER SNAPSHOT</p>"
    assert cp.content["html"] == "<p>original</p>"


@pytest.mark.asyncio
async def test_first_build_records_nothing(db_session, scope):
    """No prior code — a checkpoint of an empty page is noise in a capped list."""
    for empty in (None, {}, {"html": "", "css": "", "js": ""}, {"chat_history": [1]}):
        assert await acs.record_auto(
            db_session, app_id=scope['app_id'], user_id=scope['user_id'], resource_type="section",
            resource_id="res-empty", prompt="build it", content=empty,
        ) is None
    assert await _rows(db_session, "res-empty") == []


@pytest.mark.asyncio
async def test_unattributable_build_records_nothing(db_session, scope):
    """`user_id` is part of the lookup key, so a row saved without one could
    never be listed — storage with no recovery value."""
    assert await acs.record_auto(
        db_session, app_id=scope['app_id'], user_id=None, resource_type="section",
        resource_id="res-noactor", prompt="p", content=PAGE,
    ) is None


@pytest.mark.asyncio
async def test_oldest_are_evicted_at_the_cap(db_session, scope):
    for i in range(acs.MAX_CHECKPOINTS + 5):
        await acs.record_auto(
            db_session, app_id=scope['app_id'], user_id=scope['user_id'], resource_type="section",
            resource_id="res-fifo", prompt=f"build {i}", content={"html": f"<p>{i}</p>"},
        )
    rows = await _rows(db_session, "res-fifo")
    assert len(rows) == acs.MAX_CHECKPOINTS
    # The survivors are the most recent ones; the early builds aged out.
    assert rows[-1].content["html"] == f"<p>{acs.MAX_CHECKPOINTS + 4}</p>"
    assert all(r.content["html"] != "<p>0</p>" for r in rows)


@pytest.mark.asyncio
async def test_a_failed_snapshot_does_not_sink_the_build(db_session, scope, monkeypatch):
    """Losing an undo step is bad; losing the page the user asked for is worse."""
    async def boom(*a, **k):
        raise RuntimeError("db exploded")

    monkeypatch.setattr(acs, "record", boom)
    assert await acs.record_auto(
        db_session, app_id=scope['app_id'], user_id=scope['user_id'], resource_type="section",
        resource_id=RES, prompt="p", content=PAGE,
    ) is None


def test_label_is_phrased_as_the_state_being_replaced():
    assert acs.label_for("add a filter row") == 'Before: "add a filter row"'
    assert acs.label_for("  spaced   out  ") == 'Before: "spaced out"'
    assert acs.label_for(None) == "Before AI build"
    long = acs.label_for("x" * 500)
    assert len(long) < 120 and long.endswith('…"')
