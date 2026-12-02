"""Unit tests for the workflow create_record / update_record actions.

Specifically guards against the bug where a workflow step passes a string
value (the literal output of `{{token}}` template rendering) for a numeric
or boolean column. Without coercion, asyncpg rejects the insert. These
tests drive the actions end-to-end against a real provisioned Postgres
table so the type-coercion path is exercised, not stubbed.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app import App
from app.models.org import Org
from app.schemas.field import FieldCreate
from app.schemas.table import TableCreate
from app.services.field_service import FieldService
from app.services.table_service import TableService
from app.workflow.actions.record_action import create_record, update_record


async def _seed_app_with_typed_table(db: AsyncSession) -> tuple[str, str, AsyncSession]:
    """Provision a real Org + App + Table('Orders') with mixed-type fields.

    Returns (table_id, physical_table_name, data_session). The Table goes
    through TableService → ProvisioningService so a real Postgres table is
    created in the org's schema — which is what the workflow action needs in
    order to exercise the coercion path against information_schema column
    types.

    The third element is the org's DATA-plane session, and callers must read
    the physical table through it rather than through `db`. `db` is the
    control session: post-split the org's schema is on its shard, so a
    `SELECT … FROM {physical}` issued on `db` looks in the wrong database and
    raises `InvalidSchemaName`. It is the same session the action itself
    writes through — `data_db` memoizes on `db.info` — so a read sees the
    action's uncommitted insert exactly as it did when both planes were one
    database.
    """
    from app.db.routing import data_db

    schema_name = f"org_wf_{uuid.uuid4().hex[:8]}"
    org = Org(
        id=str(uuid.uuid4()),
        name="Workflow Org",
        slug=f"wf-{uuid.uuid4().hex[:8]}",
        db_schema=schema_name,
    )
    db.add(org)
    await db.flush()
    app_row = App(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="Workflow App",
        status="draft",
    )
    db.add(app_row)
    await db.flush()
    await db.commit()
    # TableService DDLs into the ORG's schema; in production it's provisioned
    # alongside the Org row. Do the same explicitly for tests — on the org's
    # SHARD, which is where `ProvisioningService` will look for it. Creating it
    # on `db` would put the schema in the control database and leave the
    # CREATE TABLE below with nowhere to go.
    #
    # After the commit above, not before: `data_db` resolves the shard by
    # reading the `orgs` row, so the row has to be visible first.
    data = await data_db(db, org.id)
    await data.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema_name}"'))
    await data.commit()

    table_service = TableService(db)
    table = await table_service.create_table(
        app_id=app_row.id, org_id=org.id,
        data=TableCreate(name="Orders", display_name="Orders"),
        actor_id="system",
    )
    await db.commit()

    # NOTE: `field_type="integer"` is intentionally NOT used here — the
    # provisioning service has no INTEGER mapping today, so an `integer`
    # field would silently be created as VARCHAR(4096). The columns below
    # are the ones with real typed physical columns (FLOAT / NUMERIC /
    # BOOLEAN / DATE), which are where the workflow coercion bug bites.
    field_service = FieldService(db)
    await field_service.create_field(
        table_id=table.id,
        data=FieldCreate(name="price", label="Price", field_type="number"),
        actor_id="system",
    )
    await field_service.create_field(
        table_id=table.id,
        data=FieldCreate(name="amount", label="Amount", field_type="currency"),
        actor_id="system",
    )
    await field_service.create_field(
        table_id=table.id,
        data=FieldCreate(name="paid", label="Paid", field_type="boolean"),
        actor_id="system",
    )
    await field_service.create_field(
        table_id=table.id,
        data=FieldCreate(name="due_date", label="Due Date", field_type="date"),
        actor_id="system",
    )
    await field_service.create_field(
        table_id=table.id,
        data=FieldCreate(name="notes", label="Notes", field_type="text"),
        actor_id="system",
    )
    await db.commit()
    return table.id, table.physical_table_name, data


@pytest.mark.asyncio
class TestWorkflowRecordAction:

    async def test_create_record_coerces_string_numerics(self, db_session: AsyncSession):
        """The bug: a workflow step passes string values (the literal output
        of {{token}} rendering) for typed columns. Pre-fix, create_record
        sent the strings straight to asyncpg and the INSERT was rejected
        with `expected float, got str`. After routing through RecordService,
        each value is coerced against the physical column type."""
        from decimal import Decimal
        from datetime import date

        table_id, physical, data = await _seed_app_with_typed_table(db_session)
        context: dict = {}
        result = await create_record(
            action_config={
                "table_id": table_id,
                "fields": {
                    "price": "19.99",        # string for FLOAT column
                    "amount": "1250.50",     # string for NUMERIC(18,2) column
                    "paid": "true",          # string for BOOLEAN column
                    "due_date": "2026-05-25",  # string for DATE column
                    "notes": "Rush order",
                },
            },
            record={},
            context=context,
            db=db_session,
        )
        record_id = context.get("created_record_id")
        assert record_id, "create_record must set context['created_record_id']"
        assert "Inserted row id=" in result["logs"]

        row = (await data.execute(
            text(f'SELECT price, amount, paid, due_date, notes FROM {physical} WHERE id = :id'),
            {"id": record_id},
        )).fetchone()
        assert row is not None, "row was never inserted"
        price, amount, paid, due_date, notes = row
        assert price == pytest.approx(19.99) and isinstance(price, float)
        assert amount == Decimal("1250.50")
        assert paid is True
        assert due_date == date(2026, 5, 25)
        assert notes == "Rush order"

    async def test_create_record_coerces_token_rendered_numerics(self, db_session: AsyncSession):
        """The same coercion must apply when the value comes from a
        {{token}} rendered against the trigger record — that's the real
        production case where the bug surfaces (template render always
        returns a string, the column is numeric)."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)
        context: dict = {}
        # In the workflow engine, the trigger record IS the `record` arg —
        # so {{trigger.amount}} resolves to record["amount"], not a nested
        # record["trigger"]["amount"]. See app.workflow.template.render.
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {
                    "price": "{{trigger.amount}}",
                    "paid": "{{trigger.is_paid}}",
                },
            },
            record={"amount": 12.50, "is_paid": True},
            context=context,
            db=db_session,
        )
        record_id = context["created_record_id"]
        row = (await data.execute(
            text(f'SELECT price, paid FROM {physical} WHERE id = :id'),
            {"id": record_id},
        )).fetchone()
        assert row is not None
        assert row[0] == pytest.approx(12.50)
        assert row[1] is True

    async def test_update_record_coerces_string_numerics(self, db_session: AsyncSession):
        """update_record had the same bug — string templates rendered into
        a numeric column. Same fix, same regression guard."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)

        # Seed a row via create_record so we have something to update.
        ctx: dict = {}
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {"price": "1.00", "paid": "false"},
            },
            record={}, context=ctx, db=db_session,
        )
        record_id = ctx["created_record_id"]

        await update_record(
            action_config={
                "table_id": table_id,
                "record_id_field": record_id,  # literal UUID, no template
                "fields": {
                    "price": "250.75",
                    "paid": "true",
                },
            },
            record={}, context={}, db=db_session,
        )
        row = (await data.execute(
            text(f'SELECT price, paid FROM {physical} WHERE id = :id'),
            {"id": record_id},
        )).fetchone()
        assert row[0] == pytest.approx(250.75)
        assert row[1] is True

    async def test_create_record_rejects_garbage_numeric_as_null(self, db_session: AsyncSession):
        """RecordService coerces unparseable values to NULL rather than
        raising — that's existing behavior across API/form/import paths.
        The workflow action inherits the same semantics."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)
        ctx: dict = {}
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {"price": "not-a-number", "notes": "still inserts"},
            },
            record={}, context=ctx, db=db_session,
        )
        row = (await data.execute(
            text(f'SELECT price, notes FROM {physical} WHERE id = :id'),
            {"id": ctx["created_record_id"]},
        )).fetchone()
        assert row[0] is None  # garbage coerced to NULL, not a TypeError
        assert row[1] == "still inserts"

    async def test_create_record_missing_table_id_raises(self, db_session: AsyncSession):
        """Defensive guard preserved across the refactor."""
        with pytest.raises(ValueError) as exc:
            await create_record(
                action_config={},  # no table_id
                record={}, context={}, db=db_session,
            )
        assert "table_id" in str(exc.value)

    async def test_update_record_unresolved_id_raises(self, db_session: AsyncSession):
        """If the {{token}} never resolves, we must raise — not blindly
        UPDATE every row in the table."""
        table_id, _, data = await _seed_app_with_typed_table(db_session)
        with pytest.raises(ValueError) as exc:
            await update_record(
                action_config={
                    "table_id": table_id,
                    "record_id_field": "{{trigger.missing_id}}",
                    "fields": {"notes": "hi"},
                },
                record={}, context={}, db=db_session,
            )
        assert "record id" in str(exc.value).lower()

    # ── Unresolved-template → NULL behavior ─────────────────────────────

    async def test_create_record_unresolved_template_inserts_null(self, db_session: AsyncSession):
        """The reported bug: when the Test button runs with no record,
        `{{trigger.pole_id}}` used to be inserted as the LITERAL string
        '{{trigger.pole_id}}'. Now it must insert NULL so the user sees
        missing data, not a garbage template-shaped value."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)
        ctx: dict = {}
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {
                    # nothing in `record` resolves these:
                    "notes": "{{trigger.pole_id}}",
                    "price": "{{trigger.amount}}",
                    # …but a literal value alongside still inserts cleanly:
                    "paid": "true",
                },
            },
            record={},  # empty — the exact "Test button before our fix" scenario
            context=ctx,
            db=db_session,
        )
        record_id = ctx["created_record_id"]
        row = (await data.execute(
            text(f'SELECT notes, price, paid FROM {physical} WHERE id = :id'),
            {"id": record_id},
        )).fetchone()
        assert row is not None
        assert row[0] is None, "unresolved template must NOT be stored as literal text"
        assert row[1] is None, "unresolved template on numeric column → NULL"
        assert row[2] is True, "literal values alongside unresolved templates still insert"

    async def test_create_record_partial_template_still_nulls(self, db_session: AsyncSession):
        """Even when only part of a template fails to resolve, the whole
        rendered value is suspect — NULL is safer than half-baked text."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)
        ctx: dict = {}
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {
                    "notes": "Order for {{trigger.customer_name}} (id {{trigger.id}})",
                },
            },
            record={"customer_name": "Acme"},  # `id` is missing → still unresolved
            context=ctx, db=db_session,
        )
        row = (await data.execute(
            text(f'SELECT notes FROM {physical} WHERE id = :id'),
            {"id": ctx["created_record_id"]},
        )).fetchone()
        assert row[0] is None

    async def test_update_record_unresolved_template_writes_null(self, db_session: AsyncSession):
        """Same NULL-on-unresolved policy applies to update_record."""
        table_id, physical, data = await _seed_app_with_typed_table(db_session)

        # Seed a row with real values so we can see them getting nulled out.
        ctx: dict = {}
        await create_record(
            action_config={
                "table_id": table_id,
                "fields": {"notes": "original", "price": "5.00"},
            },
            record={}, context=ctx, db=db_session,
        )
        record_id = ctx["created_record_id"]

        await update_record(
            action_config={
                "table_id": table_id,
                "record_id_field": record_id,
                "fields": {
                    "notes": "{{trigger.replacement_notes}}",  # unresolved
                    "price": "999.99",  # literal still applies
                },
            },
            record={}, context={}, db=db_session,
        )
        row = (await data.execute(
            text(f'SELECT notes, price FROM {physical} WHERE id = :id'),
            {"id": record_id},
        )).fetchone()
        assert row[0] is None, "unresolved template overrides existing value with NULL"
        assert row[1] == pytest.approx(999.99)
