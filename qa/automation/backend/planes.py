"""Test-side access to the data plane.

Once a table moves to a shard, a test that asserts on it has the same routing
problem the product code has — and gets the same answer when it guesses wrong.
A control session no longer has `workflow_runs` or `agent_chat_messages` at
all, so an assertion issued on one raises `UndefinedTable` rather than
returning zero rows. That is the split working; it just means the assertions
have to say which plane they mean.

Two helpers, because tests reach the data plane two different ways:

`data_for_app` is for a test holding a CONTROL session (the `db_session`
fixture) that drove the service layer directly. It returns the very session the
service just wrote through — `data_db_for_app` memoizes one data session per
shard on `Session.info` — so the assertion sees the uncommitted rows, exactly
as it did when both planes were one session.

`shard_session` is for a test that went through HTTP. There the request's
sessions are closed and its data is committed, so the assertion needs a fresh
connection to the right shard, resolved through `shard_for_org` rather than
hardcoded.

Both collapse to the control database in a single-database deployment, so a
test written against them runs unchanged in either topology.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession


async def data_for_app(control: AsyncSession, app_id: str) -> AsyncSession:
    """The data session the service layer used for `app_id`, from a control one."""
    from app.db.routing import data_db_for_app

    return await data_db_for_app(control, app_id)


async def commit_all(control: AsyncSession) -> None:
    """Commit both planes in the order `get_db` does — data first, control after.

    A test that seeds a moved table and then drives an HTTP route has to make
    the seed visible to a *different* session, and `control.commit()` alone no
    longer does that: the row is on a data session memoized beside the control
    one, and nothing commits it implicitly. Same ordering as the request path,
    for the same reason — the control row must never be published ahead of the
    data it points at.
    """
    from app.db.routing import commit_data_sessions

    await commit_data_sessions(control)
    await control.commit()


async def data_for_org(control: AsyncSession, org_id: str) -> AsyncSession:
    """Same, keyed on the org — for rows with no app to resolve from."""
    from app.db.routing import data_db

    return await data_db(control, org_id)


@asynccontextmanager
async def shard_session(org_id: str):
    """A fresh session on the shard holding `org_id`, for post-HTTP assertions.

    Fresh on purpose: every assertion made after a request is about what that
    request COMMITTED, and a session held open across it would answer from its
    own older snapshot.
    """
    from app.db import session as _session
    from app.db.routing import sessionmaker_for_shard, shard_for_org

    async with _session.AsyncSessionLocal() as control:
        shard_id = await shard_for_org(control, org_id)
    async with sessionmaker_for_shard(shard_id)() as db:
        yield db


async def org_of_app(app_id: str) -> str:
    """`apps.org_id` from a fresh control session — the id `shard_session` needs."""
    from sqlalchemy import text

    from app.db import session as _session

    async with _session.AsyncSessionLocal() as control:
        return (await control.execute(
            text("SELECT org_id FROM apps WHERE id = :a"), {"a": app_id}
        )).scalar_one()


@asynccontextmanager
async def shard_for_app(app_id: str):
    """`shard_session` for the org that owns `app_id` — the common case in
    route-level tests, where the app id is what the URL carried."""
    async with shard_session(await org_of_app(app_id)) as db:
        yield db
