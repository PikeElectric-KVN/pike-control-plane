"""Service: `app/services/revert_service.py` — reverting an app to a version.

The behaviour defended here is scope. A version snapshot now contains every
table in the org, because tables have no owning app — so the old "delete what
the app owns, then recreate it from the snapshot" would, taken literally,
delete every other app's tables on the way past. Revert therefore reconciles
tables by id and never deletes one.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import Org
from app.models.table import Table
from app.models.user import User
from app.schemas.app import AppCreate
from app.schemas.field import FieldCreate
from app.schemas.table import TableCreate
from app.services.app_service import AppService
from app.services.field_service import FieldService
from app.services.publishing_service import PublishingService
from app.services.revert_service import RevertService
from app.services.table_service import TableService

pytestmark = pytest.mark.asyncio


async def _org_user(db: AsyncSession) -> tuple[str, str]:
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"u-{uid}@example.com",
                hashed_password="x", full_name="U")
    db.add(org)
    db.add(user)
    await db.flush()
    return org.id, user.id


async def test_revert_leaves_tables_the_snapshot_does_not_mention(db_session):
    """A table added after the published version — by this app or any other in
    the org — survives the revert. Nothing records which app depends on a
    table, so "not in the snapshot" can never be read as "safe to drop"."""
    org_id, user_id = await _org_user(db_session)
    app = await AppService(db_session).create_app(
        org_id, AppCreate(name=f"App {uuid.uuid4().hex[:6]}"), creator_user_id=user_id)
    published = await TableService(db_session).create_table(
        app.id, org_id, TableCreate(name="Widgets"), actor_id=user_id)
    await FieldService(db_session).create_field(
        published.id, FieldCreate(name="title", field_type="text"), actor_id=user_id)
    version = await PublishingService(db_session).publish(app.id, actor_id=user_id)

    later = await TableService(db_session).create_table(
        app.id, org_id, TableCreate(name="Later"), actor_id=user_id)
    later_id, later_physical = later.id, later.physical_table_name
    await db_session.execute(
        text(f"INSERT INTO {later_physical} (id) VALUES (:id)"), {"id": "keep-me"})

    await RevertService(db_session).revert_to_version(
        app.id, version.version_number, actor_id=user_id)
    await db_session.flush()

    survivor = (await db_session.execute(
        select(Table).where(Table.id == later_id)
    )).scalar_one_or_none()
    assert survivor is not None, "revert deleted a table the snapshot never mentioned"
    rows = (await db_session.execute(text(f"SELECT id FROM {later_physical}"))).fetchall()
    assert [r[0] for r in rows] == ["keep-me"]


async def test_revert_reconciles_a_snapshot_table_in_place(db_session):
    """The snapshot's own tables keep their ids. They are updated, not dropped
    and recreated, so every form, grid and relation pointing at them still
    resolves after the revert."""
    org_id, user_id = await _org_user(db_session)
    app = await AppService(db_session).create_app(
        org_id, AppCreate(name=f"App {uuid.uuid4().hex[:6]}"), creator_user_id=user_id)
    table = await TableService(db_session).create_table(
        app.id, org_id, TableCreate(name="Widgets"), actor_id=user_id)
    await FieldService(db_session).create_field(
        table.id, FieldCreate(name="title", field_type="text"), actor_id=user_id)
    table_id, physical = table.id, table.physical_table_name
    version = await PublishingService(db_session).publish(app.id, actor_id=user_id)

    await db_session.execute(
        text(f"INSERT INTO {physical} (id, title) VALUES ('r1', 'kept')"))

    await RevertService(db_session).revert_to_version(
        app.id, version.version_number, actor_id=user_id)
    await db_session.flush()

    reverted = (await db_session.execute(
        select(Table).where(Table.id == table_id)
    )).scalar_one()
    assert reverted.physical_table_name == physical
    rows = (await db_session.execute(text(f"SELECT title FROM {physical}"))).fetchall()
    assert [r[0] for r in rows] == ["kept"], "revert took the table's rows with it"
