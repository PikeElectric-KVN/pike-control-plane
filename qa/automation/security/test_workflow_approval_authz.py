"""Regression: workflow-approval decisions must be authorization-gated.

Background. `approve` / `reject` / `get_approval` on `/workflow-approvals/{id}`
depended only on `get_current_user`, and `resume_after_approval` checked only
`status == 'pending'`. Any authenticated user who obtained an approval id could
read or decide another tenant's approval, firing its downstream workflow steps.

The fix adds `_authorize_approval`, which loads the approval and requires the
caller be either its designated `approver_user_id` OR a member of the approval's
`app_id` (mirroring the visibility rule in `list_my_approvals`). This test drives
that helper directly against a real DB with real memberships.
"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.routes.workflow_approvals import _authorize_approval
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError
from app.models.org import Org
from app.models.user import User
from app.models.workflow import Workflow, WorkflowRun
from app.models.workflow_approval import WorkflowApproval
from app.schemas.app import AppCreate
from app.services.app_service import AppService

pytestmark = pytest.mark.security


@pytest_asyncio.fixture(autouse=True)
async def _drop_leaked_app_schemas():
    yield
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            rows = await conn.execute(
                text("SELECT schema_name FROM information_schema.schemata WHERE schema_name ~ '^app_'")
            )
            for (name,) in rows.fetchall():
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    finally:
        await engine.dispose()


async def _make_user(db: AsyncSession, prefix: str = "u") -> User:
    uid = uuid.uuid4().hex[:10]
    user = User(
        id=str(uuid.uuid4()), email=f"{prefix}-{uid}@example.com",
        hashed_password="x", full_name=f"{prefix} {uid}",
    )
    db.add(user)
    await db.flush()
    return user


async def _make_app(db: AsyncSession):
    """Create Org + creator + App (creator is seeded as an Admin app-member)."""
    creator = await _make_user(db, "creator")
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    db.add(org)
    await db.flush()
    app = await AppService(db).create_app(org.id, AppCreate(name=f"App {uid}"), creator_user_id=creator.id)
    return app, org.id, creator.id


async def _make_approval(
    db: AsyncSession, app_id: str, *, approver_user_id: str | None
) -> WorkflowApproval:
    wf = Workflow(
        id=str(uuid.uuid4()), app_id=app_id, name=f"WF {uuid.uuid4().hex[:6]}",
        trigger_type="manual", trigger_config={},
    )
    db.add(wf)
    await db.flush()
    run = WorkflowRun(
        id=str(uuid.uuid4()), workflow_id=wf.id, triggered_at=datetime.utcnow(),
        trigger_type="manual", status="pending_approval",
    )
    db.add(run)
    await db.flush()
    approval = WorkflowApproval(
        id=str(uuid.uuid4()), workflow_id=wf.id, run_id=run.id, step_id=str(uuid.uuid4()),
        app_id=app_id, approver_user_id=approver_user_id, status="pending",
    )
    db.add(approval)
    await db.flush()
    return approval


class TestWorkflowApprovalAuthz:
    async def test_designated_approver_is_authorized(self, db_session: AsyncSession):
        app, _, creator_id = await _make_app(db_session)
        approver = await _make_user(db_session, "approver")
        approval = await _make_approval(db_session, app.id, approver_user_id=approver.id)
        got = await _authorize_approval(approval.id, db_session, approver)
        assert got.id == approval.id

    async def test_app_member_is_authorized(self, db_session: AsyncSession):
        # The creator is an Admin app-member; approval assigned to someone else.
        app, _, creator_id = await _make_app(db_session)
        creator = await db_session.get(User, creator_id)
        other = await _make_user(db_session, "approver")
        approval = await _make_approval(db_session, app.id, approver_user_id=other.id)
        got = await _authorize_approval(approval.id, db_session, creator)
        assert got.id == approval.id

    async def test_any_member_when_approver_unset(self, db_session: AsyncSession):
        # approver_user_id=None means "any app member"; a member may act.
        app, _, creator_id = await _make_app(db_session)
        creator = await db_session.get(User, creator_id)
        approval = await _make_approval(db_session, app.id, approver_user_id=None)
        got = await _authorize_approval(approval.id, db_session, creator)
        assert got.id == approval.id

    async def test_non_member_non_approver_is_forbidden(self, db_session: AsyncSession):
        # An outsider (different tenant) with a valid approval id must be denied.
        app, _, _ = await _make_app(db_session)
        outsider = await _make_user(db_session, "outsider")
        approval = await _make_approval(db_session, app.id, approver_user_id="someone-else")
        with pytest.raises(ForbiddenError):
            await _authorize_approval(approval.id, db_session, outsider)

    async def test_non_member_denied_even_when_approver_unset(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        outsider = await _make_user(db_session, "outsider")
        approval = await _make_approval(db_session, app.id, approver_user_id=None)
        with pytest.raises(ForbiddenError):
            await _authorize_approval(approval.id, db_session, outsider)

    async def test_cross_tenant_member_is_forbidden(self, db_session: AsyncSession):
        # A member of a DIFFERENT app cannot act on this app's approval.
        app_a, _, _ = await _make_app(db_session)
        app_b, _, creator_b = await _make_app(db_session)
        member_b = await db_session.get(User, creator_b)
        approval = await _make_approval(db_session, app_a.id, approver_user_id="someone-else")
        with pytest.raises(ForbiddenError):
            await _authorize_approval(approval.id, db_session, member_b)

    async def test_unknown_approval_raises_not_found(self, db_session: AsyncSession):
        user = await _make_user(db_session, "u")
        with pytest.raises(NotFoundError):
            await _authorize_approval(str(uuid.uuid4()), db_session, user)
