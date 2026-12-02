"""Regression: report lookup-match columns must not be SQL-injectable.

Background. `ReportService.get_report_data` builds `"{col}" = ANY(:pk)` clauses
from user-supplied `lookup_matches[].col` for table-based reports, reachable via
`GET /reports/{id}/data` with only `report:view` permission. The column name is
interpolated straight into the SQL identifier, so an unvalidated `col` such as
`x" = '' OR 1=1 OR "x` (or one carrying a subquery) breaks out of the identifier
and executes attacker SQL against the tenant's data.

The fix validates `col` with `record_service._validate_col` (the same `_COL_RE`
guard the record list path uses) and skips the offending clause instead of
interpolating it. This test drives the real service over a real physical table.
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.models.org import Org
from app.models.user import User
from app.schemas.app import AppCreate
from app.schemas.field import FieldCreate
from app.schemas.report import ReportCreate
from app.schemas.table import TableCreate
from app.services.app_service import AppService
from app.services.field_service import FieldService
from app.services.record_service import RecordService
from app.services.report_service import ReportService
from app.services.table_service import TableService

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


async def _seeded_report(db: AsyncSession):
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Org {uid}", slug=f"org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"u-{uid}@example.com", hashed_password="x", full_name="U")
    db.add(org)
    db.add(user)
    await db.flush()
    app = await AppService(db).create_app(org.id, AppCreate(name=f"App {uid}"), creator_user_id=user.id)
    table = await TableService(db).create_table(app.id, org.id, TableCreate(name="Tickets"), actor_id=user.id)
    await FieldService(db).create_field(
        table.id, FieldCreate(name="status", field_type="text"), actor_id=user.id)
    rsvc = RecordService(db)
    for status in ("Open", "Closed"):
        await rsvc.create_record(table.id, {"status": status}, actor_id=user.id)
    report = await ReportService(db).create_report(
        app.id, ReportCreate(name="R", report_type="table", table_id=table.id), actor_id=user.id)
    return report


# Genuine breakout vectors: the col is interpolated as `"{col}"`, so injection
# requires a double-quote to close the identifier. `_validate_col` rejects any
# name containing `"` (or a null byte), so each of these is dropped, not run.
_BREAKOUT_COLS = [
    'status" = \'\' OR 1=1 OR "status',          # boolean-injection breakout
    'status") OR (SELECT 1)=(SELECT 1) --',      # comment-terminated breakout
    'status"; DROP TABLE users; --',             # stacked statement attempt
    'status" = ANY(:x) UNION SELECT * FROM users --',
]


class TestReportLookupInjection:
    @pytest.mark.parametrize("bad_col", _BREAKOUT_COLS, ids=lambda p: p[:30])
    async def test_injectable_lookup_col_is_skipped_not_executed(
        self, db_session: AsyncSession, bad_col: str
    ):
        """A malicious lookup column is dropped from the query rather than
        interpolated — the report still returns its rows, no error, no injection."""
        report = await _seeded_report(db_session)
        data = await ReportService(db_session).get_report_data(
            report, lookup_matches=[{"col": bad_col, "values": ["Open"]}]
        )
        # The injectable clause was skipped, so no filtering happened and both
        # rows come back — critically, the query did not error or execute the
        # injected SQL.
        assert data.total == 2
        assert {r["status"] for r in data.rows} == {"Open", "Closed"}

    async def test_quote_free_payload_cannot_execute_injected_sql(self, db_session: AsyncSession):
        """A payload without a double-quote (e.g. `status'); DELETE FROM apps; --`)
        passes the guard but is safely wrapped as a quoted identifier, so it can
        only ever name a (nonexistent) column — never break out to run DML.

        We assert the injected DELETE did not run: the seeded app row survives.
        The query itself may raise "column does not exist"; that's fine — the
        security property is that no injected statement executes."""
        report = await _seeded_report(db_session)
        app_id = report.app_id
        payload = "status'); DELETE FROM apps; --"
        try:
            await ReportService(db_session).get_report_data(
                report, lookup_matches=[{"col": payload, "values": ["Open"]}]
            )
        except Exception:
            # A bogus-but-quoted identifier raises "column does not exist" — the
            # session is now poisoned, so roll back before re-querying.
            await db_session.rollback()
        # The app the report belongs to still exists — the DELETE never fired.
        still_there = await db_session.scalar(
            text("SELECT COUNT(*) FROM apps WHERE id = :id"), {"id": app_id}
        )
        assert still_there == 1

    async def test_valid_lookup_col_still_filters(self, db_session: AsyncSession):
        """A legitimate column name still builds its clause and narrows rows."""
        report = await _seeded_report(db_session)
        data = await ReportService(db_session).get_report_data(
            report, lookup_matches=[{"col": "status", "values": ["Open"]}]
        )
        assert data.total == 1
        assert data.rows[0]["status"] == "Open"
