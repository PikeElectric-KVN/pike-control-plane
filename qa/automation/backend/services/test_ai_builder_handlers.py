"""What the AI builder's handlers actually build — `app/system_tools/builder_handlers.py`.

`test_system_tools.py` next to this file asserts the other half: that a
half-specified call is refused. This file assumes the call is well-formed and
asks whether the thing the user asked for exists afterwards.

Why the assertions are on the database and not the return value
---------------------------------------------------------------
Every handler returns a summary dict which goes straight back to the model as
a tool result, and the model reports it to the user: "I've created a Customers
table with 4 columns." That sentence is generated from the return value, so a
handler that returns a convincing dict without writing anything produces a
build that the model narrates as a success and the user finds empty. The return
value is therefore the *least* trustworthy thing to assert on, and these tests
go to `information_schema`, the metadata tables, and the physical rows instead.

Why it runs against a real database
-----------------------------------
Half of these handlers issue DDL. `create_table_with_fields` runs CREATE TABLE
in the app's own schema, `add_field` runs ALTER TABLE, `create_relationship`
adds a foreign key and an index. None of that has an observable result against
a mock, and the failures that matter here — a column type that does not round
trip, an index that is never created, a drop that leaves the metadata row
behind — only exist at the database.

Scope
-----
One pass over every builder capability the product promises, asserting the
primary artefact of each. It is deliberately one test per capability rather
than an exhaustive matrix: the matrix for Postgres column types already exists
in `modules/test_fields.py`, where it belongs, and repeating it here would mean
maintaining it twice.
"""
from __future__ import annotations

import base64
import uuid

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401 — importing registers every @register handler
from app.core.errors import ValidationError
from app.models.agent import Agent
from app.models.agent_tool import AgentTool
from app.models.app import App
from app.models.data_grid import DataGrid
from app.models.field import Field
from app.models.form import Form, FormField
from app.models.lookup import Lookup
from app.models.org import Org
from app.models.relationship import TableRelationship
from app.models.report import Dashboard, Report
from app.models.saved_view import TableSavedView
from app.models.table import Table
from app.models.table_validation_rule import TableValidationRule
from app.models.tool import Tool
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStep, WorkflowTrigger
from app.schemas.app import AppCreate
from app.services.app_service import AppService
from app.system_tools import registry

pytestmark = pytest.mark.asyncio


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
async def seeded(db_session: AsyncSession) -> tuple[str, str]:
    """A real org + app with its Postgres schema provisioned.

    `AppService.create_app` rather than raw inserts, because every DDL handler
    below writes into the org's schema and would otherwise fail on a schema
    that was never created.
    """
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Builder Org {uid}", slug=f"builder-{uid}")
    user = User(
        id=str(uuid.uuid4()),
        email=f"builder-{uid}@example.com",
        hashed_password="x",
        full_name="Builder User",
    )
    db_session.add_all([org, user])
    await db_session.flush()
    app_row = await AppService(db_session).create_app(
        org.id, AppCreate(name=f"Builder App {uid}"), creator_user_id=user.id
    )
    return app_row.id, user.id


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _call(db: AsyncSession, tool: str, app_id: str, actor_id: str, **input_data):
    """Dispatch through the registry — the same entry `AgentLoopService` uses."""
    return await registry.dispatch(
        tool_name=f"ai_builder.{tool}",
        db=db,
        app_id=app_id,
        actor_id=actor_id,
        input_data=input_data,
    )


async def _table_row(db: AsyncSession, app_id: str, name: str) -> Table:
    row = (
        await db.execute(
            # Scoped by org, not by app: a table has no owning app. The name is
            # a sufficient handle because it is unique per org — see
            # `TableService.create_table`.
            select(Table).where(
                Table.org_id == select(App.org_id).where(App.id == app_id).scalar_subquery(),
                Table.name == name,
            )
        )
    ).scalar_one_or_none()
    assert row is not None, f"no metadata row for table {name!r}"
    return row


async def _columns(db: AsyncSession, table: Table) -> dict[str, str]:
    """The physical column names and types, straight out of the catalogue.

    `physical_table_name` is schema-qualified; splitting it is how the query
    below scopes to the right schema, since two apps can hold a table of the
    same name.
    """
    schema, _, phys = table.physical_table_name.rpartition(".")
    rows = await db.execute(
        text(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = :s AND table_name = :t"
        ),
        {"s": schema, "t": phys},
    )
    return {c: t for c, t in rows}


async def _indexes(db: AsyncSession, table: Table) -> str:
    schema, _, phys = table.physical_table_name.rpartition(".")
    rows = await db.execute(
        text("SELECT indexdef FROM pg_indexes WHERE schemaname = :s AND tablename = :t"),
        {"s": schema, "t": phys},
    )
    return "\n".join(r[0] for r in rows)


async def _row_count(db: AsyncSession, table: Table) -> int:
    return (
        await db.execute(text(f"SELECT count(*) FROM {table.physical_table_name}"))
    ).scalar_one()


async def _a_table(db: AsyncSession, app_id: str, actor_id: str, name: str = "Tasks") -> Table:
    await _call(
        db, "create_table_with_fields", app_id, actor_id,
        name=name,
        display_name=name.title(),
        fields=[
            {"name": "title", "field_type": "text"},
            {"name": "status", "field_type": "text"},
            {"name": "amount", "field_type": "number"},
        ],
    )
    return await _table_row(db, app_id, name)


def _widgets(dashboard: Dashboard) -> list[dict]:
    """Every widget on a page, regardless of how the layout is nested.

    The layout format has had more than one shape (flat `widgets`, tabs each
    with their own list), and a test that knows only one of them reports a
    widget as missing when the writer simply nested it differently. Walking it
    keeps these tests about whether the widget is there.
    """
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if "widget_type" in node or "type" in node and "config" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(dashboard.layout or {})
    return found


# ── Tables and fields: the DDL really runs ────────────────────────────────────


async def test_create_table_with_fields_provisions_a_real_postgres_table(
    db_session, seeded
):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    columns = await _columns(db_session, table)
    assert columns, f"{table.physical_table_name} does not exist in the database"
    assert {"title", "status", "amount"} <= set(columns)
    # The system columns are added for you — a handler that only created what
    # the model listed would produce a table with no id.
    assert {"id", "created_at", "updated_at"} <= set(columns)


async def test_create_table_keeps_the_display_name_distinct_from_the_slug(
    db_session, seeded
):
    """Two names, two jobs: `name` goes into URLs and the physical table name,
    `display_name` is what a user reads. Collapsing them was a real defect —
    `TableCreate` accepted `display_name` and the service dropped it, so the UI
    showed the slug and every AI-built app read as machine output.

    The two names here are deliberately different. A test that asks for
    `name="Tasks", display_name="Tasks"` passes whether the value was stored or
    re-derived from the slug, which is the one thing it needs to tell apart.
    """
    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="work_orders", display_name="Work Orders",
        fields=[{"name": "title", "field_type": "text"}],
    )
    table = await _table_row(db_session, app_id, "work_orders")
    assert table.name == "work_orders"
    assert table.display_name == "Work Orders", (
        f"display_name was dropped — the UI will show {table.display_name!r}"
    )


async def test_a_field_gets_a_readable_label_even_when_none_is_given(
    db_session, seeded
):
    """Same defect one level down. A column called `due_date` with no label
    renders as `due_date` in every form and grid the builder produces."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "add_field", app_id, actor_id,
        table_name="Tasks", name="due_date", field_type="date",
    )
    field = (
        await db_session.execute(
            select(Field).where(Field.table_id == table.id, Field.name == "due_date")
        )
    ).scalar_one()
    assert field.label, "a field with no label renders as its slug"
    assert field.label != "due_date", f"label was left as the raw slug: {field.label!r}"


async def test_add_field_issues_a_real_alter_table(db_session, seeded):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "add_field", app_id, actor_id,
        table_name="Tasks", name="due_date", field_type="date", is_indexed=True,
    )
    assert "due_date" in await _columns(db_session, table)
    assert "due_date" in await _indexes(db_session, table), (
        "is_indexed was accepted but no index was created — the column is there "
        "and every query over it is a sequential scan"
    )


async def test_update_field_renames_the_physical_column(db_session, seeded):
    """A rename that updates the metadata and not the column leaves every read
    of that field pointing at a column that no longer exists."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "update_field", app_id, actor_id,
        table_name="Tasks", field_name="status", new_name="state",
    )
    columns = await _columns(db_session, table)
    assert "state" in columns and "status" not in columns


async def test_delete_field_drops_the_column_and_the_metadata_together(
    db_session, seeded
):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "delete_field", app_id, actor_id,
        table_name="Tasks", field_name="amount",
    )
    assert "amount" not in await _columns(db_session, table)
    remaining = (
        await db_session.execute(
            select(Field).where(Field.table_id == table.id, Field.name == "amount")
        )
    ).scalar_one_or_none()
    assert remaining is None, "the column is gone but its metadata row survived"


async def test_delete_table_drops_the_physical_table(db_session, seeded):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    physical = table.physical_table_name
    await _call(db_session, "delete_table", app_id, actor_id, table_name="Tasks")

    schema, _, phys = physical.rpartition(".")
    still_there = (
        await db_session.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = :s AND table_name = :t"
            ),
            {"s": schema, "t": phys},
        )
    ).scalar_one_or_none()
    assert still_there is None, f"{physical} survived delete_table"


async def test_a_table_can_be_named_back_the_way_it_was_announced(db_session, seeded):
    """The slug and the display name are both valid handles for a table.

    `create_table_with_fields` answers with both, and the tool specs ask the
    model for the "display name" — so a model that created `work_orders` /
    "Work Orders" and then said `table_name="Work Orders"` was told the table
    did not exist, one tool call after making it. Every schema tool resolves
    through the same lookup, so `add_field` here stands for all of them.
    """
    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="work_orders", display_name="Work Orders",
        fields=[{"name": "title", "field_type": "text"}],
    )
    await _call(
        db_session, "add_field", app_id, actor_id,
        table_name="Work Orders", name="due_date", field_type="date",
    )
    table = await _table_row(db_session, app_id, "work_orders")
    assert "due_date" in await _columns(db_session, table)


async def test_a_created_table_survives_the_next_tool_failing(db_session, seeded):
    """A schema tool publishes before it answers, because the answer is a promise.

    `AgentLoopService._execute_tool` rolls the whole session back whenever any
    tool raises, and `insert_records` does the same on a bad row — and the
    builder prompt has the model seed rows immediately after creating a table.
    A `create_table_with_fields` that only flushed therefore had its table
    erased by the next failure, long after the model had told the user it was
    created. That is the "it says it created the table, then says the table
    does not exist" report.

    `recover_sessions` is exactly what the loop calls, so this is the real
    rollback rather than an imitation of one.
    """
    from app.db.routing import recover_sessions

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    # Read both off the instance first: the rollback expires it, and re-reading
    # an expired attribute is a lazy load the test would then be asserting on.
    table_id, physical = table.id, table.physical_table_name

    await recover_sessions(db_session)

    schema, _, phys = physical.rpartition(".")
    assert (
        await db_session.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = :s AND table_name = :t"
            ),
            {"s": schema, "t": phys},
        )
    ).scalar_one_or_none() is not None, f"{physical} was rolled away after being announced"
    assert (
        await db_session.execute(select(Table.id).where(Table.id == table_id))
    ).scalar_one_or_none() is not None, "the physical table is there but its metadata row is not"


# ── Inspection reflects what was built ────────────────────────────────────────


async def test_inspect_schema_reports_what_the_builder_created(db_session, seeded):
    """The model calls this between turns to decide what to do next. If it does
    not reflect the previous turn's writes, the model re-creates things that
    already exist."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _call(
        db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Intake"
    )

    result = await _call(db_session, "inspect_schema", app_id, actor_id)
    assert any("Tasks" in str(t) for t in result["tables"]), result["tables"]
    assert any("Intake" in str(f) for f in result["forms"]), result["forms"]
    assert any("Ops" in str(d) for d in result["dashboards"]), result["dashboards"]


async def test_list_tables_and_get_table_fields_agree_with_the_schema(
    db_session, seeded
):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)

    listing = await _call(db_session, "list_tables", app_id, actor_id)
    assert any("Tasks" in str(t) for t in listing["tables"]), listing

    fields = await _call(
        db_session, "get_table_fields", app_id, actor_id, table_name="Tasks"
    )
    names = {f["name"] for f in (fields["fields"] if isinstance(fields, dict) else fields)}
    assert {"title", "status", "amount"} <= names, names


# ── Forms ─────────────────────────────────────────────────────────────────────


async def test_create_form_attaches_every_non_system_field(db_session, seeded):
    """And only those. A form carrying `id`, `created_at` and `updated_at` asks
    the user to fill in three columns the database owns."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Intake"
    )

    form = (await db_session.execute(select(Form).where(Form.app_id == app_id))).scalar_one()
    rows = (
        await db_session.execute(select(FormField).where(FormField.form_id == form.id))
    ).scalars().all()
    field_ids = {r.field_id for r in rows}
    fields = (
        await db_session.execute(select(Field).where(Field.id.in_(field_ids)))
    ).scalars().all()
    attached = {f.name for f in fields}
    assert {"title", "status", "amount"} <= attached
    assert not ({"id", "created_at", "updated_at"} & attached), (
        f"system columns were put on the form: {attached}"
    )


async def test_update_form_layout_can_make_a_form_public(db_session, seeded):
    """`is_public` is the difference between a form behind login and one the
    whole internet can submit, so it is asserted on the stored row rather than
    on the handler's reply."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Intake"
    )
    await _call(
        db_session, "update_form_layout", app_id, actor_id,
        form_name="Intake", is_public=True,
    )
    await db_session.commit()

    form = (await db_session.execute(select(Form).where(Form.app_id == app_id))).scalar_one()
    await db_session.refresh(form)
    assert form.is_public is True


# ── Reports ───────────────────────────────────────────────────────────────────


async def test_a_table_report_records_its_type_and_its_source(db_session, seeded):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_report", app_id, actor_id,
        name="All Tasks", report_type="table", table_name="Tasks",
    )
    report = (
        await db_session.execute(select(Report).where(Report.app_id == app_id))
    ).scalar_one()
    assert report.report_type == "table"
    assert report.table_id == table.id


async def test_a_chart_report_stores_the_column_it_groups_by(db_session, seeded):
    """`group_by` is what makes a chart a chart; a chart stored without it
    renders as a single bar and the handler had nothing to refuse."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_report", app_id, actor_id,
        name="By Status", report_type="chart", chart_type="bar",
        table_name="Tasks", config={"group_by": "status"},
    )
    report = (
        await db_session.execute(select(Report).where(Report.app_id == app_id))
    ).scalar_one()
    assert report.config.get("group_by") == "status"
    assert report.config.get("chart_type") == "bar", (
        "chart_type is folded into config — the renderer reads it from there"
    )


async def test_update_report_merges_config_rather_than_replacing_it(db_session, seeded):
    """The model sends only what it is changing. A handler that assigned the
    partial config would silently drop `group_by` every time somebody asked to
    rename a chart."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_report", app_id, actor_id,
        name="By Status", report_type="chart", chart_type="bar",
        table_name="Tasks", config={"group_by": "status"},
    )
    await _call(
        db_session, "update_report", app_id, actor_id,
        report_name="By Status", new_name="Status Breakdown",
        config={"stacked": True},
    )
    await db_session.commit()

    report = (
        await db_session.execute(select(Report).where(Report.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(report)
    assert report.name == "Status Breakdown"
    assert report.config.get("stacked") is True
    assert report.config.get("group_by") == "status", (
        "the merge dropped config the caller did not mention"
    )


# ── Dashboards and widgets ────────────────────────────────────────────────────


async def test_create_dashboard_persists_a_page(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_dashboard", app_id, actor_id,
        name="Ops", description="Day to day",
    )
    page = (
        await db_session.execute(select(Dashboard).where(Dashboard.app_id == app_id))
    ).scalar_one()
    assert page.name == "Ops"


async def test_a_count_widget_lands_in_the_layout_pointing_at_its_table(
    db_session, seeded
):
    """A count tile counts rows in a table, so it carries a table id rather
    than a report id — the one widget type whose `source_name` resolves to
    something other than a report."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Ops", widget_type="count",
        source_name="Tasks", title="Open Tasks",
    )
    await db_session.commit()

    page = (
        await db_session.execute(select(Dashboard).where(Dashboard.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(page)
    blob = str(page.layout)
    assert "Open Tasks" in blob, f"the widget is not in the layout: {page.layout}"
    assert table.id in blob, "the count widget does not say which table to count"


async def test_a_data_grid_widget_provisions_the_grid_it_needs(db_session, seeded):
    """A data_grid widget renders a `DataGrid` row, which the model is not
    asked to create first. Without the auto-provision the page renders an empty
    frame and nothing says why."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Ops", widget_type="data_grid", source_name="Tasks",
    )
    grids = (
        await db_session.execute(select(DataGrid).where(DataGrid.app_id == app_id))
    ).scalars().all()
    assert len(grids) == 1, f"expected one auto-created grid, got {len(grids)}"


async def test_remove_dashboard_widget_takes_it_back_out(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Ops", widget_type="count",
        source_name="Tasks", title="Open Tasks",
    )
    await _call(
        db_session, "remove_dashboard_widget", app_id, actor_id,
        dashboard_name="Ops", title="Open Tasks",
    )
    await db_session.commit()

    page = (
        await db_session.execute(select(Dashboard).where(Dashboard.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(page)
    assert "Open Tasks" not in str(page.layout)


async def test_update_dashboard_icon_stores_the_icon_on_the_page(db_session, seeded):
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _call(
        db_session, "update_dashboard_icon", app_id, actor_id,
        dashboard_name="Ops", icon="Briefcase", icon_color="#6C63FF",
    )
    await db_session.commit()

    page = (
        await db_session.execute(select(Dashboard).where(Dashboard.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(page)
    blob = str(page.layout) + str(getattr(page, "icon", ""))
    assert "Briefcase" in blob, "the icon was not stored anywhere the page can read"


# ── Workflows ─────────────────────────────────────────────────────────────────


async def _steps(db: AsyncSession, workflow_id: str) -> list[WorkflowStep]:
    """The workflow's steps, not counting its trigger.

    A trigger is stored as a `workflow_steps` row too, with
    `node_type == "trigger"`. Counting it as a step makes a stepless workflow
    look like it has one, which is exactly the state these tests are trying to
    catch — the handler's own persistence guard excludes it for the same
    reason.
    """
    rows = await db.execute(
        select(WorkflowStep).where(
            WorkflowStep.workflow_id == workflow_id,
            WorkflowStep.node_type != "trigger",
        )
    )
    return list(rows.scalars().all())


def _node(node_id: str, action_type: str, **extra) -> dict:
    return {
        "id": node_id,
        "node_type": "action",
        "action_type": action_type,
        "action_config": {},
        **extra,
    }


async def test_create_workflow_persists_both_its_steps_and_its_trigger(
    db_session, seeded
):
    """Two rows, two tables, one call. A workflow with steps and no trigger is
    never fired; one with a trigger and no steps fires and does nothing. Both
    halves are checked because either alone looks like success."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="On New Task", trigger_type="record_created", table_name="Tasks",
        nodes=[_node("n1", "update_record")],
    )
    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    steps = await _steps(db_session, workflow.id)
    triggers = (
        await db_session.execute(
            select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow.id)
        )
    ).scalars().all()
    assert steps, "the workflow was saved with no steps"
    assert triggers, "the workflow was saved with no trigger — it will never fire"


async def test_save_workflow_steps_replaces_the_graph_rather_than_appending(
    db_session, seeded
):
    """The model sends the whole graph each time it edits one node. Appending
    would double the workflow on every revision."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="manual",
        nodes=[_node("n1", "update_record"), _node("n2", "update_record")],
    )
    await _call(
        db_session, "save_workflow_steps", app_id, actor_id,
        workflow_name="Flow", nodes=[_node("only", "update_record")],
    )
    await db_session.commit()

    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    steps = await _steps(db_session, workflow.id)
    assert len(steps) == 1, f"expected the graph to be replaced, got {len(steps)} steps"


async def test_add_workflow_trigger_adds_a_second_way_to_fire(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="manual", nodes=[_node("n1", "update_record")],
    )
    await _call(
        db_session, "add_workflow_trigger", app_id, actor_id,
        workflow_name="Flow", trigger_type="record_created", table_name="Tasks",
    )
    await db_session.commit()

    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    triggers = (
        await db_session.execute(
            select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow.id)
        )
    ).scalars().all()
    assert len(triggers) >= 2, f"the second trigger was not added: {len(triggers)}"


async def test_update_workflow_edits_its_metadata(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="manual", nodes=[_node("n1", "update_record")],
    )
    await _call(
        db_session, "update_workflow", app_id, actor_id,
        workflow_name="Flow", new_name="Renamed Flow", is_active=False,
    )
    await db_session.commit()

    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(workflow)
    assert workflow.name == "Renamed Flow"
    assert workflow.is_active is False


async def test_run_workflow_executes_it_and_reports_the_run(db_session, seeded):
    """The handler that lets the model test its own build. It returns the run
    rather than just acknowledging the request, because the model uses the
    outcome to decide whether to fix the workflow it just wrote."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="manual",
        nodes=[_node("n1", "create_record",
                     action_config={"table_name": "Tasks", "values": {"title": "made"}})],
    )
    result = await _call(db_session, "run_workflow", app_id, actor_id, workflow_name="Flow")
    assert result, "run_workflow returned nothing — the model cannot tell if it worked"
    assert "run_id" in str(result) or "status" in str(result), result


# ── Lookups, relationships, views, rules ──────────────────────────────────────


async def test_a_static_lookup_keeps_its_options(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_lookup", app_id, actor_id,
        name="Statuses", lookup_type="static",
        options=[{"value": "open", "label": "Open"}, {"value": "done", "label": "Done"}],
    )
    lookup = (
        await db_session.execute(
            select(Lookup).where(Lookup.app_id == app_id, Lookup.name == "Statuses")
        )
    ).scalar_one()
    assert lookup.lookup_type == "static"
    assert len(lookup.options or []) == 2


async def test_a_sql_lookup_keeps_its_query(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_lookup", app_id, actor_id,
        name="Owners", lookup_type="sql", sql_query="SELECT id, full_name FROM users",
    )
    lookup = (
        await db_session.execute(
            select(Lookup).where(Lookup.app_id == app_id, Lookup.name == "Owners")
        )
    ).scalar_one()
    assert lookup.sql_query and "users" in lookup.sql_query


async def test_a_one_to_many_relationship_creates_a_real_foreign_key(
    db_session, seeded
):
    """Three artefacts, and the metadata row is the least important: without
    the FK column the child rows have nowhere to record their parent, and
    without the index every parent-side read scans the child table."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id, name="Customers")
    await _a_table(db_session, app_id, actor_id, name="Orders")
    await _call(
        db_session, "create_relationship", app_id, actor_id,
        from_table="Customers", to_table="Orders", relationship_type="one_to_many",
    )
    await db_session.commit()

    child = await _table_row(db_session, app_id, "Orders")
    columns = await _columns(db_session, child)
    fk = [c for c in columns if c.endswith("_id") and c != "id"]
    assert fk, f"no foreign-key column on the child table: {sorted(columns)}"

    indexes = await _indexes(db_session, child)
    assert any(c in indexes for c in fk), (
        f"the FK column {fk} has no index — every join over it is a scan"
    )

    rel = (
        await db_session.execute(
            select(TableRelationship).where(TableRelationship.app_id == app_id)
        )
    ).scalar_one()
    assert rel.relationship_type == "one_to_many"


async def test_a_kanban_saved_view_persists(db_session, seeded):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_saved_view", app_id, actor_id,
        table_name="Tasks", name="Board", view_type="kanban",
        filters={"group_by": "status"},
    )
    view = (
        await db_session.execute(
            select(TableSavedView).where(TableSavedView.table_id == table.id)
        )
    ).scalar_one()
    assert view.name == "Board"
    # `view_type` is not a column — it lives inside `config` alongside the
    # filters and sort, which is where the grid reads it from.
    assert view.config.get("view_type") == "kanban", view.config


async def test_a_validation_rule_persists_with_its_message(db_session, seeded):
    """The message is the half users see. A rule stored without one fires and
    shows an empty error."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_validation_rule", app_id, actor_id,
        table_name="Tasks", name="Title required", rule_type="required",
        field_name="title", error_message="Title is required",
    )
    rule = (
        await db_session.execute(
            select(TableValidationRule).where(TableValidationRule.table_id == table.id)
        )
    ).scalar_one()
    assert rule.rule_type == "required"
    assert rule.error_message == "Title is required"


# ── Records ───────────────────────────────────────────────────────────────────


async def test_insert_records_writes_physical_rows(db_session, seeded):
    """Seed data the model writes while building. The rows have to be in the
    table, not in a staging structure — the user looks at the grid next."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "insert_records", app_id, actor_id,
        table_name="Tasks",
        records=[
            {"title": "first", "status": "open", "amount": 1},
            {"title": "second", "status": "done", "amount": 2},
        ],
    )
    assert await _row_count(db_session, table) == 2


async def _unique_coded_table(db: AsyncSession, app_id: str, actor_id: str) -> Table:
    """A table whose `code` carries a real Postgres unique constraint.

    The point is a failure that happens in the DATABASE rather than in
    validation: only that aborts the surrounding transaction, which is the
    condition both tests below are about.
    """
    await _call(
        db, "create_table_with_fields", app_id, actor_id,
        name="Codes", display_name="Codes",
        fields=[{"name": "code", "field_type": "text", "is_unique": True}],
    )
    return await _table_row(db, app_id, "Codes")


async def test_one_bad_record_does_not_poison_the_rest_of_the_batch(
    db_session, seeded
):
    """A duplicate in the middle must cost one row, not the whole call.

    Postgres aborts the entire transaction on a failed statement, so before
    `_recover` the second A took the connection down and the perfectly good B
    after it came back "current transaction is aborted" — `insert_records`
    reported two failures and the model was told its own data was wrong.
    """
    app_id, actor_id = seeded
    table = await _unique_coded_table(db_session, app_id, actor_id)

    result = await _call(
        db_session, "insert_records", app_id, actor_id,
        table_name="Codes",
        records=[{"code": "A"}, {"code": "A"}, {"code": "B"}],
    )

    assert result["inserted"] == 2, result
    assert result["failed"] == 1, result
    # The row AFTER the failure is the one that regresses, so name it directly
    # rather than trusting the count alone.
    codes = (
        await db_session.execute(
            text(f"SELECT code FROM {table.physical_table_name} ORDER BY code")
        )
    ).scalars().all()
    assert codes == ["A", "B"]


async def test_a_failed_record_leaves_the_session_usable_for_the_next_tool(
    db_session, seeded
):
    """The expensive half of the bug: the damage outlived the call.

    A poisoned session made every LATER tool in the agent's turn fail on
    `current transaction is aborted`, and the turn finally died when the route
    tried to persist the user's own chat message — surfacing as "The agent
    stream failed unexpectedly" with nothing in the traceback pointing back
    here. So the assertion that matters is that an unrelated tool still works.
    """
    app_id, actor_id = seeded
    await _unique_coded_table(db_session, app_id, actor_id)
    await _call(
        db_session, "insert_records", app_id, actor_id,
        table_name="Codes", records=[{"code": "A"}, {"code": "A"}],
    )

    schema = await _call(db_session, "inspect_schema", app_id, actor_id)
    assert any(t["name"] == "Codes" for t in schema["tables"]), schema

    # And a WRITE, not just a read — rollback leaves a session that can still
    # select long before it can still commit.
    await _call(
        db_session, "insert_records", app_id, actor_id,
        table_name="Codes", records=[{"code": "C"}],
    )


async def test_import_records_from_csv_provisions_a_table_and_fills_it(
    db_session, seeded
):
    """The attachment path: a user drops a CSV into the chat and gets a table.
    The attachment is published through the same contextvar the agent loop
    sets, because that is the only way a handler can see it."""
    app_id, actor_id = seeded
    csv = "name,email\nAda,ada@example.com\nAlan,alan@example.com\n"
    registry.set_current_attachments([{
        "name": "people.csv",
        "type": "text/csv",
        "data": base64.b64encode(csv.encode()).decode(),
    }])
    try:
        await _call(
            db_session, "import_records_from_csv", app_id, actor_id,
            attachment_name="people.csv", table_name="People",
        )
    finally:
        registry.set_current_attachments(None)

    table = await _table_row(db_session, app_id, "People")
    assert {"name", "email"} <= set(await _columns(db_session, table))
    assert await _row_count(db_session, table) == 2


async def test_a_numeric_csv_column_imports_as_a_number_not_as_text(
    db_session, seeded
):
    """Inference picks `integer` for a column of digits, and the import then
    has to bind the values as integers. Passing the original strings into an
    integer column raises on the first row, which showed up as an import that
    created an empty table."""
    app_id, actor_id = seeded
    csv = "name,score\nAda,99\nAlan,42\n"
    registry.set_current_attachments([{
        "name": "scores.csv",
        "type": "text/csv",
        "data": base64.b64encode(csv.encode()).decode(),
    }])
    try:
        await _call(
            db_session, "import_records_from_csv", app_id, actor_id,
            attachment_name="scores.csv", table_name="Scores",
        )
    finally:
        registry.set_current_attachments(None)

    table = await _table_row(db_session, app_id, "Scores")
    columns = await _columns(db_session, table)
    assert columns.get("score") in ("integer", "bigint", "smallint"), (
        f"score imported as {columns.get('score')!r} — the inference said integer"
    )
    assert await _row_count(db_session, table) == 2


# ── Agents, tools, branding ───────────────────────────────────────────────────


async def test_create_tool_persists_an_app_scoped_tool(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "create_tool", app_id, actor_id,
        name="lookup_postcode", description="Resolve a postcode",
        code="def run(input_data):\n    return {'ok': True}\n",
        input_schema={"type": "object", "properties": {}},
    )
    tool = (
        await db_session.execute(
            select(Tool).where(Tool.app_id == app_id, Tool.name == "lookup_postcode")
        )
    ).scalar_one()
    assert tool.is_system is False, "an app tool must not be registered as a system tool"


async def test_create_agent_attaches_the_tools_it_names(db_session, seeded):
    """The agent is useless without them, and the model names tools by name
    rather than id — so the resolution is the part that breaks."""
    app_id, actor_id = seeded
    await _call(
        db_session, "create_tool", app_id, actor_id,
        name="lookup_postcode", description="Resolve a postcode",
        code="def run(input_data):\n    return {'ok': True}\n",
    )
    await _call(
        db_session, "create_agent", app_id, actor_id,
        name="Support Bot", system_prompt="Help the user.",
        tool_names=["lookup_postcode"],
    )
    agent = (
        await db_session.execute(
            select(Agent).where(Agent.app_id == app_id, Agent.name == "Support Bot")
        )
    ).scalar_one()
    attached = (
        await db_session.execute(
            select(AgentTool).where(AgentTool.agent_id == agent.id)
        )
    ).scalars().all()
    assert attached, "the agent was created with none of the tools it asked for"


async def test_update_app_icon_sets_the_icon_and_its_colour(db_session, seeded):
    app_id, actor_id = seeded
    await _call(
        db_session, "update_app_icon", app_id, actor_id,
        icon="Briefcase", icon_color="#6C63FF",
    )
    await db_session.commit()

    app_row = (await db_session.execute(select(App).where(App.id == app_id))).scalar_one()
    await db_session.refresh(app_row)
    assert app_row.icon == "Briefcase"
    assert (app_row.icon_color or "").lower() == "#6c63ff"


# ── Dispatch ──────────────────────────────────────────────────────────────────


async def test_dispatch_routes_a_tool_name_to_its_handler(db_session, seeded):
    """The seam between the model's output and this code. Everything above
    goes through it, but this asserts the routing itself: an unknown name has
    to come back as a handled error, because the model will invent one."""
    app_id, actor_id = seeded
    result = await _call(db_session, "list_tables", app_id, actor_id)
    assert isinstance(result, dict)

    from app.core.errors import PikeException

    with pytest.raises(PikeException):
        await registry.dispatch(
            tool_name="ai_builder.no_such_tool",
            db=db_session, app_id=app_id, actor_id=actor_id, input_data={},
        )


# ── The app-wide audit ────────────────────────────────────────────────────────
#
# `audit_app` is the one handler whose RETURN VALUE is the artefact. Every other
# tool here is judged by what it wrote to the database; this one exists purely to
# tell the model what is still wrong, so the dict it returns IS the product.
# These tests therefore build a broken shape through the real handlers and assert
# that the audit names it.
#
# Each test asserts its own `kind` is present rather than that the finding list
# equals something exact: a half-built app trips several checks at once, and
# pinning the whole list would make every test a transcription of the others.


def _kinds(result: dict) -> set[str]:
    return {f["kind"] for f in result["findings"]}


def _of_kind(result: dict, kind: str) -> list[dict]:
    return [f for f in result["findings"] if f["kind"] == kind]


async def _audit(db: AsyncSession, app_id: str, actor_id: str) -> dict:
    await db.commit()
    return await _call(db, "audit_app", app_id, actor_id)


async def _a_reachable_table(db: AsyncSession, app_id: str, actor_id: str, name="Tasks"):
    """A table with a page that shows it — the minimum shape the audit calls
    sound, so a test about one check is not also tripping the others."""
    table = await _a_table(db, app_id, actor_id, name=name)
    await _call(db, "create_dashboard", app_id, actor_id, name=f"{name} Page")
    await _call(
        db, "add_dashboard_widget", app_id, actor_id,
        dashboard_name=f"{name} Page", widget_type="data_grid", source_name=name,
    )
    return table


async def test_a_table_no_page_shows_is_a_blocker(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)

    result = await _audit(db_session, app_id, actor_id)

    assert result["ready"] is False
    assert "table_unreachable" in _kinds(result)
    assert _of_kind(result, "table_unreachable")[0]["resource"]["name"] == "Tasks"


async def test_a_table_reached_through_a_widget_is_not_reported(db_session, seeded):
    """The check has to follow indirection. A widget names a data grid and the
    grid names the table; a version of this that looked only for the table's own
    id would call every properly built table unreachable."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)

    result = await _audit(db_session, app_id, actor_id)

    assert "table_unreachable" not in _kinds(result)


async def test_a_page_with_no_widgets_is_a_blocker(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Empty")

    result = await _audit(db_session, app_id, actor_id)

    assert result["ready"] is False
    empty = _of_kind(result, "empty_page")
    assert [f["resource"]["name"] for f in empty] == ["Empty"]


async def test_a_page_of_only_tiles_is_a_warning_not_a_blocker(db_session, seeded):
    """A KPI-only page is a real page — it just has nothing to drill into. It
    must not stop the build, or the stop condition becomes noise the model
    learns to work around."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Numbers")
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Numbers", widget_type="count",
        source_name="Tasks", title="Open Tasks",
    )

    result = await _audit(db_session, app_id, actor_id)

    tiles = _of_kind(result, "page_is_only_tiles")
    assert tiles, _kinds(result)
    assert tiles[0]["severity"] == "warning"
    assert tiles[0]["resource"]["name"] == "Numbers"


async def test_a_chart_whose_column_was_renamed_is_a_blocker(db_session, seeded):
    """`create_report` validates `group_by` against the table, so this state can
    only arise afterwards: the field is renamed and the chart silently stops
    grouping. That drift is invisible in the builder and is the case the audit
    exists for."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_report", app_id, actor_id,
        name="By Status", report_type="chart", chart_type="bar",
        table_name="Tasks", config={"group_by": "status"},
    )
    await _call(
        db_session, "update_field", app_id, actor_id,
        table_name="Tasks", field_name="status", new_name="state",
    )

    result = await _audit(db_session, app_id, actor_id)

    broken = _of_kind(result, "chart_binding_broken")
    assert broken, _kinds(result)
    assert broken[0]["severity"] == "blocker"
    assert "status" in broken[0]["message"], broken[0]["message"]


async def test_a_chart_on_a_live_column_is_not_reported(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_report", app_id, actor_id,
        name="By Status", report_type="chart", chart_type="bar",
        table_name="Tasks", config={"group_by": "status"},
    )

    result = await _audit(db_session, app_id, actor_id)

    assert "chart_binding_broken" not in _kinds(result)


async def test_a_workflow_whose_steps_were_deleted_is_a_blocker(db_session, seeded):
    """`create_workflow` refuses an empty `nodes` list, so the builder cannot
    produce this — but the workflow editor can, and an import can. A workflow
    with a trigger and no steps fires and does nothing, which looks like success
    from every screen in the product."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="record_created", table_name="Tasks",
        nodes=[_node("n1", "update_record")],
    )
    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    await db_session.execute(
        delete(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id)
    )

    result = await _audit(db_session, app_id, actor_id)

    assert "workflow_without_steps" in _kinds(result)


async def test_a_workflow_whose_trigger_was_deleted_is_a_blocker(db_session, seeded):
    """Record dispatch and the scheduler read `workflow_triggers` and nothing
    else, so a workflow without a row there never fires however complete the
    graph looks."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="record_created", table_name="Tasks",
        nodes=[_node("n1", "update_record")],
    )
    workflow = (
        await db_session.execute(select(Workflow).where(Workflow.app_id == app_id))
    ).scalar_one()
    await db_session.execute(
        delete(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow.id)
    )

    result = await _audit(db_session, app_id, actor_id)

    assert "workflow_without_trigger" in _kinds(result)


async def test_a_complete_workflow_is_not_reported(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Flow", trigger_type="record_created", table_name="Tasks",
        nodes=[_node("n1", "update_record")],
    )

    result = await _audit(db_session, app_id, actor_id)

    assert not (
        {"workflow_without_steps", "workflow_without_trigger"} & _kinds(result)
    )


async def test_a_lookup_bound_to_nothing_is_a_blocker(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_lookup", app_id, actor_id,
        name="Statuses", lookup_type="static",
        options=[{"value": "open", "label": "Open"}],
    )

    result = await _audit(db_session, app_id, actor_id)

    unbound = _of_kind(result, "lookup_unbound")
    assert unbound, _kinds(result)
    assert unbound[0]["resource"]["name"] == "Statuses"


async def test_a_lookup_a_form_field_uses_is_not_reported(db_session, seeded):
    """A form field keeps its lookup in `lookup_id`, while a lookup-typed table
    field keeps the same id in `formula` — the column is reused per field type.
    Reading only one of the two makes half the bound lookups look unused."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    created = await _call(
        db_session, "create_lookup", app_id, actor_id,
        name="Statuses", lookup_type="static",
        options=[{"value": "open", "label": "Open"}],
    )
    await _call(
        db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Intake"
    )
    await _call(
        db_session, "update_form_field", app_id, actor_id,
        form_name="Intake", field_name="status",
        field_type_override="lookup", lookup_id=created["lookup_id"],
    )

    result = await _audit(db_session, app_id, actor_id)

    assert "lookup_unbound" not in _kinds(result)


async def test_a_parent_table_with_no_record_page_is_a_blocker(db_session, seeded):
    """Direction is not symmetric: `one_to_many` puts the parent on
    `from_table_id`. Reading the wrong end inverts the check and reports the
    child, which is the one table that does not need a record page."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id, name="Customers")
    await _a_reachable_table(db_session, app_id, actor_id, name="Orders")
    await _call(
        db_session, "create_relationship", app_id, actor_id,
        from_table="Customers", to_table="Orders", relationship_type="one_to_many",
    )

    result = await _audit(db_session, app_id, actor_id)

    parents = _of_kind(result, "parent_without_record_page")
    assert [f["resource"]["name"] for f in parents] == ["Customers"], (
        f"expected the parent only, got {[f['resource']['name'] for f in parents]}"
    )


async def test_a_bare_app_is_warned_about_its_icon_and_theme(db_session, seeded):
    app_id, actor_id = seeded

    result = await _audit(db_session, app_id, actor_id)

    kinds = _kinds(result)
    assert {"default_app_icon", "no_app_theme"} <= kinds, kinds
    for kind in ("default_app_icon", "no_app_theme"):
        assert _of_kind(result, kind)[0]["severity"] == "warning"


async def test_a_sound_app_is_ready_even_with_warnings_outstanding(db_session, seeded):
    """`ready` is the whole contract with the system prompt. It tracks blockers
    alone, so a warning can never stop a build — if it could, the model would
    learn to finish past the stop condition rather than at it."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)

    result = await _audit(db_session, app_id, actor_id)

    assert result["blockers"] == 0, [f["kind"] for f in result["findings"]]
    assert result["ready"] is True
    assert result["warnings"] > 0, "expected the icon/theme warnings to still stand"


async def test_every_finding_names_a_resource_and_the_call_that_fixes_it(
    db_session, seeded
):
    """The fix line is what makes the audit actionable rather than a complaint:
    the model is told which tool call resolves each finding. A finding without
    one sends it back to guessing, which is what the prompt prose already did."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")

    result = await _audit(db_session, app_id, actor_id)

    assert result["findings"]
    for finding in result["findings"]:
        assert finding["severity"] in ("blocker", "warning"), finding
        assert finding["kind"], finding
        assert finding["resource"]["type"], finding
        assert finding["message"].strip(), finding
        assert finding["fix"].strip(), finding


async def test_blockers_sort_ahead_of_warnings_and_the_counts_agree(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)

    result = await _audit(db_session, app_id, actor_id)

    severities = [f["severity"] for f in result["findings"]]
    assert severities == sorted(severities, key=lambda s: 0 if s == "blocker" else 1)
    assert result["blockers"] == severities.count("blocker")
    assert result["warnings"] == severities.count("warning")
    assert result["ready"] is (result["blockers"] == 0)


# ── The published portal's app-level theme ────────────────────────────────────
#
# `theme` is the one portal setting whose value has to agree with a list that
# lives in the frontend — the palettes the renderer actually has CSS for. The
# parity between the two is asserted in test_system_tools.py; what is asserted
# here is that the handler refuses anything outside the list, because the
# failure mode of accepting it is silent: the theme stores, the settings card
# shows it selected, and the portal renders in whatever it rendered in before.


async def test_configure_portal_stores_a_theme_on_the_app(db_session, seeded):
    app_id, actor_id = seeded

    await _call(db_session, "configure_portal", app_id, actor_id, theme="midnight")

    app = (await db_session.execute(select(App).where(App.id == app_id))).scalar_one()
    await db_session.refresh(app)
    assert (app.config or {})["portal"]["theme"] == "midnight"


async def test_configure_portal_refuses_a_theme_the_portal_cannot_render(
    db_session, seeded
):
    """A palette with no CSS behind it renders the portal unstyled rather than
    themed, and nothing on the way in would say so."""
    app_id, actor_id = seeded

    with pytest.raises(ValidationError) as exc:
        await _call(db_session, "configure_portal", app_id, actor_id, theme="neon")

    assert "theme" in str(exc.value)


async def test_setting_a_theme_leaves_the_rest_of_the_portal_config_alone(
    db_session, seeded
):
    """`app.config` is one JSON column holding every app-level setting, so a
    handler that assigns rather than merges silently drops whatever it was not
    asked about — the navigation style, the home page, the offline flag."""
    app_id, actor_id = seeded
    await _call(
        db_session, "configure_portal", app_id, actor_id,
        nav_mode="tabs", show_search=False,
    )

    await _call(db_session, "configure_portal", app_id, actor_id, theme="sage")

    app = (await db_session.execute(select(App).where(App.id == app_id))).scalar_one()
    await db_session.refresh(app)
    portal = (app.config or {})["portal"]
    assert portal["theme"] == "sage"
    assert portal["nav_mode"] == "tabs"
    assert portal["show_search"] is False


async def test_a_theme_is_what_clears_the_no_app_theme_warning(db_session, seeded):
    """The audit's warning and the setting that answers it have to name the
    same key, or the model is told to fix something it has already fixed."""
    app_id, actor_id = seeded
    before = await _audit(db_session, app_id, actor_id)
    assert "no_app_theme" in _kinds(before)

    await _call(db_session, "configure_portal", app_id, actor_id, theme="forest")

    after = await _audit(db_session, app_id, actor_id)
    assert "no_app_theme" not in _kinds(after)


# ── Hub navigation: hidden detail pages, link buttons, Back ────────────────────
#
# The portal lists every page that is not `layout.hidden`, so an app whose
# builder can't hide pages shows end users a tab per detail screen. What is
# asserted is the stored layout — the flag and the resolved ids the portal and
# LinkWidget read — not the tool's summary of it.


async def _page(db: AsyncSession, app_id: str, name: str) -> Dashboard:
    page = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == name)
    )).scalar_one()
    await db.refresh(page)
    return page


def _page_widgets(page: Dashboard) -> list[dict]:
    return [
        cell["widget"]
        for tab in (page.layout or {}).get("tabs", [])
        for row in tab.get("rows", [])
        for cell in row.get("cells", [])
        if cell.get("widget")
    ]


async def _hub(db: AsyncSession, app_id: str, actor_id: str) -> None:
    """A Home page with a button to a hidden 'Tasks Page', home set, no built-in
    nav — the shape the system prompt asks for."""
    await _a_reachable_table(db, app_id, actor_id)
    await _call(db, "create_dashboard", app_id, actor_id, name="Home")
    await _call(
        db, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Home", widget_type="link", col_span=1,
        config={"target_page": "Tasks Page"},
    )
    await _call(
        db, "configure_portal", app_id, actor_id,
        home_page="Home", nav_mode="none", hide_pages=["Tasks Page"],
    )


async def test_create_dashboard_can_hide_a_page_from_navigation(db_session, seeded):
    app_id, actor_id = seeded

    await _call(db_session, "create_dashboard", app_id, actor_id, name="Detail", hidden=True)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Listed")

    assert (await _page(db_session, app_id, "Detail")).layout.get("hidden") is True
    assert "hidden" not in ((await _page(db_session, app_id, "Listed")).layout or {})
    schema = await _call(db_session, "inspect_schema", app_id, actor_id)
    flags = {d["name"]: d.get("hidden", False) for d in schema["dashboards"]}
    assert flags == {"Detail": True, "Listed": False}


async def test_configure_portal_hides_and_shows_pages(db_session, seeded):
    app_id, actor_id = seeded
    for name in ("A", "B"):
        await _call(db_session, "create_dashboard", app_id, actor_id, name=name)

    result = await _call(
        db_session, "configure_portal", app_id, actor_id, hide_pages=["A", "B"],
    )
    assert result["hidden_pages"] == ["A", "B"]
    assert "publish" in result["hint"]
    assert (await _page(db_session, app_id, "A")).layout.get("hidden") is True

    await _call(db_session, "configure_portal", app_id, actor_id, show_pages=["A"])
    assert "hidden" not in ((await _page(db_session, app_id, "A")).layout or {})
    assert (await _page(db_session, app_id, "B")).layout.get("hidden") is True


async def test_configure_portal_refuses_an_unknown_or_contradictory_page(db_session, seeded):
    """Both fail before anything is written, so a typo can't half-apply."""
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="A")

    with pytest.raises(Exception) as exc:
        await _call(db_session, "configure_portal", app_id, actor_id, hide_pages=["A", "Nope"])
    assert "Nope" in str(exc.value)
    assert "hidden" not in ((await _page(db_session, app_id, "A")).layout or {})

    with pytest.raises(ValidationError):
        await _call(
            db_session, "configure_portal", app_id, actor_id,
            hide_pages=["A"], show_pages=["A"],
        )


async def test_a_link_button_takes_its_target_page_by_name(db_session, seeded):
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Home")
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Leave Requests")
    target = await _page(db_session, app_id, "Leave Requests")

    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Home", widget_type="link",
        config={"target_page": "Leave Requests"},
    )

    [link] = _page_widgets(await _page(db_session, app_id, "Home"))
    assert link["config"]["link_type"] == "page"
    assert link["config"]["target_dashboard_id"] == target.id
    assert link["config"]["button_label"] == "Leave Requests"
    assert "target_page" not in link["config"]


async def test_a_link_button_with_nowhere_to_go_is_refused(db_session, seeded):
    """It would render as a live button that does nothing on click."""
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Home")

    with pytest.raises(ValidationError) as exc:
        await _call(
            db_session, "add_dashboard_widget", app_id, actor_id,
            dashboard_name="Home", widget_type="link",
        )
    assert "target_page" in str(exc.value)


async def test_a_back_button_goes_above_what_is_already_on_the_page(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Home")

    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Tasks Page", widget_type="link", position="top",
        config={"link_type": "back", "target_page": "Home"},
    )

    first, second = _page_widgets(await _page(db_session, app_id, "Tasks Page"))
    assert first["type"] == "link" and second["type"] == "data_grid"
    assert first["config"]["link_type"] == "back"
    assert first["config"]["button_label"] == "Back"
    assert first["config"]["target_dashboard_id"] == (await _page(db_session, app_id, "Home")).id


async def test_link_buttons_can_be_found_and_cleared_in_one_call(db_session, seeded):
    """Buttons have no title, so title/source_name could never reach them —
    which left a page's button menu impossible to remove through the builder.
    The rest of the page stays, and the row they shared closes up."""
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Home")
    for _ in range(2):
        await _call(
            db_session, "add_dashboard_widget", app_id, actor_id,
            dashboard_name="Home", widget_type="link", col_span=1,
            config={"target_page": "Tasks Page"},
        )
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Tasks Page", widget_type="link", position="top",
        config={"link_type": "back"},
    )

    result = await _call(
        db_session, "remove_dashboard_widget", app_id, actor_id,
        dashboard_name="Home", widget_type="link", all_matches=True,
    )
    assert result["removed_count"] == 2
    assert _page_widgets(await _page(db_session, app_id, "Home")) == []

    # `title` reaches a button by its label.
    await _call(
        db_session, "remove_dashboard_widget", app_id, actor_id,
        dashboard_name="Tasks Page", widget_type="link", title="Back",
    )
    assert [w["type"] for w in _page_widgets(await _page(db_session, app_id, "Tasks Page"))] == [
        "data_grid"
    ]


async def test_a_hidden_page_nothing_links_to_is_a_blocker(db_session, seeded):
    app_id, actor_id = seeded
    await _a_reachable_table(db_session, app_id, actor_id)
    await _call(
        db_session, "configure_portal", app_id, actor_id, hide_pages=["Tasks Page"],
    )

    result = await _audit(db_session, app_id, actor_id)

    stranded = _of_kind(result, "page_unreachable")
    assert [f["resource"]["name"] for f in stranded] == ["Tasks Page"]
    assert stranded[0]["severity"] == "blocker"
    assert "show_pages" in stranded[0]["fix"]


async def test_a_hub_reaches_its_pages_and_asks_for_back_buttons(db_session, seeded):
    """With nav_mode 'none' the only way in is the home page's buttons. The hub
    itself is not a dead end for having no grid of its own, and the page behind
    the button is reachable — but has no way back until it gets a Back button."""
    app_id, actor_id = seeded
    await _hub(db_session, app_id, actor_id)

    result = await _audit(db_session, app_id, actor_id)
    kinds = _kinds(result)
    assert "page_unreachable" not in kinds, result["findings"]
    assert "page_is_only_tiles" not in kinds
    assert [f["resource"]["name"] for f in _of_kind(result, "page_without_back_button")] == [
        "Tasks Page"
    ]

    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Tasks Page", widget_type="link", position="top",
        config={"link_type": "back", "target_page": "Home"},
    )
    after = await _audit(db_session, app_id, actor_id)
    assert "page_without_back_button" not in _kinds(after)


async def test_with_no_built_in_nav_an_unlinked_page_is_unreachable(db_session, seeded):
    """nav_mode 'none' takes even a NON-hidden page out of reach if no button
    opens it."""
    app_id, actor_id = seeded
    await _hub(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Orphan")

    result = await _audit(db_session, app_id, actor_id)

    assert [f["resource"]["name"] for f in _of_kind(result, "page_unreachable")] == ["Orphan"]


# ── Roles and row security: the restriction really applies ────────────────────
#
# Assertions go through `PermissionService` / `RecordService` as a member of the
# role — what a signed-in user gets — because the first HRMS build "created"
# three roles whose rules were all lost and whose members were refused every
# table, and every step of that reported success to the model.


async def _member(db: AsyncSession, app_id: str, role_name: str, email: str) -> str:
    from app.models.app_membership import AppMembership
    from app.models.role import Role

    role = (await db.execute(
        select(Role).where(Role.app_id == app_id, Role.name == role_name)
    )).scalar_one()
    user = User(id=str(uuid.uuid4()), email=email, hashed_password="x", full_name=email)
    db.add(user)
    await db.flush()
    db.add(AppMembership(app_id=app_id, user_id=user.id, role_id=role.id))
    await db.flush()
    return user.id


async def test_a_custom_role_can_use_what_its_base_role_could(db_session, seeded):
    """`base_role` used to be dropped on the floor, leaving a role with no
    grants: its members were refused every table."""
    from app.services.permission_service import PermissionService

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_custom_role", app_id, actor_id, name="Manager", base_role="Contributor")
    user_id = await _member(db_session, app_id, "Manager", f"m-{uuid.uuid4().hex[:6]}@example.com")

    perm = PermissionService(db_session)
    assert await perm.check_permission(user_id, app_id, "record", "view", table.id)
    assert await perm.check_permission(user_id, app_id, "record", "edit", table.id)


async def test_set_field_permission_hides_the_field_from_the_role(db_session, seeded):
    from app.services.permission_service import PermissionService

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_custom_role", app_id, actor_id, name="Employee", base_role="Contributor")
    await _call(
        db_session, "set_field_permission", app_id, actor_id,
        role_name="Employee", table_name="Tasks", field_name="amount", hidden=True,
    )
    user_id = await _member(db_session, app_id, "Employee", f"e-{uuid.uuid4().hex[:6]}@example.com")

    hidden = await PermissionService(db_session).build_hidden_columns(user_id, app_id, table.id)
    assert hidden == {"amount"}


async def test_a_row_filter_through_a_linked_table_shows_only_the_users_rows(
    db_session, seeded,
):
    """The HRMS shape: requests point at a person, the person carries the
    login email. Matched case-insensitively — the people list is typed by
    hand, the login email is not."""
    from app.models.relationship import TableRelationship
    from app.services.permission_service import PermissionService
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    uid = uuid.uuid4().hex[:6]
    alice = f"alice-{uid}@example.com"
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="people", display_name="People",
        fields=[{"name": "full_name", "field_type": "text"}, {"name": "email", "field_type": "text"}],
    )
    await _a_table(db_session, app_id, actor_id, name="requests")
    await _call(
        db_session, "create_relationship", app_id, actor_id,
        from_table="people", to_table="requests", relationship_type="one_to_many",
    )
    fk = (await db_session.execute(
        select(TableRelationship.fk_column_name).where(TableRelationship.app_id == app_id)
    )).scalar_one()
    await _call(
        db_session, "insert_records", app_id, actor_id, table_name="people",
        records=[
            {"full_name": "Alice", "email": alice},
            {"full_name": "Bob", "email": f"bob-{uid}@example.com"},
        ],
    )
    people = await _table_row(db_session, app_id, "people")
    ids = dict((await db_session.execute(
        text(f"SELECT full_name, id FROM {people.physical_table_name}")
    )).all())
    await _call(
        db_session, "insert_records", app_id, actor_id, table_name="requests",
        records=[
            {"title": "alice-1", fk: ids["Alice"]},
            {"title": "alice-2", fk: ids["Alice"]},
            {"title": "bob-1", fk: ids["Bob"]},
        ],
    )
    await _call(db_session, "create_custom_role", app_id, actor_id, name="Employee", base_role="Contributor")
    await _call(
        db_session, "set_row_security_filter", app_id, actor_id,
        role_name="Employee", table_name="requests",
        conditions=[{
            "field": fk, "op": "in_related",
            "related": {
                "table_name": "people",
                "conditions": [{"field": "email", "op": "eq", "value": "{{current_user_email}}"}],
            },
        }],
    )
    user_id = await _member(db_session, app_id, "Employee", alice.upper())

    requests = await _table_row(db_session, app_id, "requests")
    rls = await PermissionService(db_session).build_rls_where(user_id, app_id, requests.id)
    assert rls is not None, "the filter was stored but builds no restriction"
    rows, _ = await RecordService(db_session, acting_app_id=app_id).list_records(
        requests.id, limit=50, rls_where=rls,
    )
    assert sorted(r["title"] for r in rows) == ["alice-1", "alice-2"]

    # The same restriction on the other read paths: report data (which every
    # chart and KPI tile aggregates) and AI-chat SQL, where the filter has to
    # apply BEFORE the aggregate — the old wrap filtered the result instead.
    from app.models.report import Report
    from app.services.ai_chat_service import AIChatService
    from app.services.report_service import ReportService

    report = Report(app_id=app_id, name="All requests", report_type="table", table_id=requests.id, config={})
    db_session.add(report)
    await db_session.commit()  # the guarded SELECT reads on its own connection
    data = await ReportService(db_session).get_report_data(report, rls_where=rls)
    assert data.total == 2

    _, counted = await AIChatService(db_session).run_guarded_select(
        f"SELECT count(*) FROM {requests.physical_table_name}", app_id, user_id,
    )
    assert counted[0][0] == 2
    _, joined = await AIChatService(db_session).run_guarded_select(
        f"SELECT p.full_name, count(r.id) FROM {people.physical_table_name} p "
        f"JOIN {requests.physical_table_name} r ON r.{fk} = p.id GROUP BY 1",
        app_id, user_id,
    )
    assert [tuple(r) for r in joined] == [("Alice", 2)]


async def test_set_role_access_denies_a_table_and_hides_a_page(db_session, seeded):
    """Rows and fields could be narrowed but a role could never be kept off a
    whole table or page — staff kept edit rights on every reference list."""
    from app.services.permission_service import PermissionService

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Payroll")
    page = (await db_session.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == "Payroll")
    )).scalar_one()
    await _call(db_session, "create_custom_role", app_id, actor_id, name="Employee", base_role="Contributor")
    await _call(
        db_session, "set_role_access", app_id, actor_id, role_name="Employee",
        rules=[
            {"table_name": "Tasks", "actions": ["create", "edit", "delete"], "allowed": False},
            {"page_name": "Payroll", "actions": ["view"], "allowed": False},
        ],
    )
    user_id = await _member(db_session, app_id, "Employee", f"e-{uuid.uuid4().hex[:6]}@example.com")

    perm = PermissionService(db_session)
    assert await perm.check_permission(user_id, app_id, "record", "view", table.id)
    assert not await perm.check_permission(user_id, app_id, "record", "edit", table.id)
    assert not await perm.check_permission(user_id, app_id, "dashboard", "view", page.id)
    # Everything not named keeps what the base role gave it.
    assert await perm.check_permission(user_id, app_id, "dashboard", "view")


async def test_a_row_filter_naming_a_missing_column_is_refused(db_session, seeded):
    """At query time an unknown column is skipped, which LIFTS the filter —
    so it has to be caught while the model can still correct it."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_custom_role", app_id, actor_id, name="Employee", base_role="Contributor")
    with pytest.raises(ValidationError, match="owner_email"):
        await _call(
            db_session, "set_row_security_filter", app_id, actor_id,
            role_name="Employee", table_name="Tasks",
            conditions=[{"field": "owner_email", "op": "eq", "value": "{{current_user_email}}"}],
        )


async def test_a_tools_work_survives_a_later_tool_failing(db_session, seeded):
    """The loop rolls back after a failed tool. That rollback used to reach
    every uncommitted earlier tool too — three custom roles vanished from one
    build when the next call failed, and the model reported them as created."""
    from app.models.role import Role
    from app.services.agent_loop_service import AgentLoopService, _ToolFacts

    app_id, actor_id = seeded
    tools = {
        n: _ToolFacts(id=str(uuid.uuid4()), name=f"ai_builder.{n}", is_system=True, code=None)
        for n in ("create_custom_role", "set_row_security_filter")
    }
    loop = AgentLoopService(db_session)
    created = await loop._execute_tool(
        tools,
        {"id": "t1", "name": "create_custom_role", "input": {"name": "HR Admin", "base_role": "Admin"}},
        app_id, actor_id,
    )
    assert created.error is None
    failed = await loop._execute_tool(
        tools,
        {"id": "t2", "name": "set_row_security_filter",
         "input": {"role_name": "No Such Role", "table_name": "Tasks", "conditions": []}},
        app_id, actor_id,
    )
    assert failed.error

    assert (await db_session.execute(
        select(Role.id).where(Role.app_id == app_id, Role.name == "HR Admin")
    )).scalar_one_or_none() is not None, "the earlier tool's role was rolled away"


async def test_a_table_other_tables_link_to_is_not_deleted(db_session, seeded):
    """Refused up front with the names of the linking tables, rather than
    failing inside DROP TABLE as a 500 after attachments were already gone."""
    from app.core.errors import ConflictError

    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id, name="Customers")
    await _a_table(db_session, app_id, actor_id, name="Orders")
    await _call(
        db_session, "create_relationship", app_id, actor_id,
        from_table="Customers", to_table="Orders", relationship_type="one_to_many",
    )
    with pytest.raises(ConflictError, match="Orders"):
        await _call(db_session, "delete_table", app_id, actor_id, table_name="Customers")
    assert await _table_row(db_session, app_id, "Customers")


async def test_time_values_are_stored_and_date_columns_can_be_filtered(db_session, seeded):
    """'08:55' into a TIME column failed the whole insert ('str' object has no
    attribute 'hour'); a single-column filter on a DATE ran `date LIKE`, which
    Postgres rejects — the path `query_table(filter_col=...)` takes."""
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="attendance", display_name="Attendance",
        fields=[{"name": "work_date", "field_type": "date"}, {"name": "check_in", "field_type": "time"}],
    )
    await _call(
        db_session, "insert_records", app_id, actor_id, table_name="attendance",
        records=[
            {"work_date": "2026-10-09", "check_in": "08:55"},
            {"work_date": "2026-10-10", "check_in": "9:05 AM"},
        ],
    )
    table = await _table_row(db_session, app_id, "attendance")
    assert await _row_count(db_session, table) == 2

    rows, _ = await RecordService(db_session, acting_app_id=app_id).list_records(
        table.id, filter_col="work_date", filter_val="2026-10-10",
    )
    assert [str(r["check_in"])[:5] for r in rows] == ["09:05"]


# ── Defaults: what "default user_id to me and fill name/email" builds ────────


async def _insert_blank(db: AsyncSession, table: Table, actor_id: str) -> dict:
    from app.services.record_service import RecordService

    return await RecordService(db).create_record(table.id, {}, actor_id=actor_id)


async def test_set_user_field_defaults_to_the_user_and_fills_name_and_email(db_session, seeded):
    """The one-call answer: a new row gets the user, their name and their email
    with nothing else configured — no rule, no binding, no form wiring."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)

    await _call(
        db_session, "set_user_field", app_id, actor_id,
        table_name="Tasks", field_name="user_id",
        fill={"full_name": "user_name", "email": "user_email"},
    )

    columns = await _columns(db_session, table)
    assert {"user_id", "user_name", "user_email"} <= set(columns), "target columns were not created"
    row = await _insert_blank(db_session, table, actor_id)
    user = await db_session.get(User, actor_id)
    assert row["user_id"] == actor_id
    assert row["user_name"] == user.full_name
    assert row["user_email"] == user.email


async def test_set_user_field_keeps_an_existing_text_column_as_text(db_session, seeded):
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "add_field", app_id, actor_id,
                table_name="Tasks", name="owner", field_type="text")

    await _call(db_session, "set_user_field", app_id, actor_id,
                table_name="Tasks", field_name="owner", fill={"email": "owner_email"})

    owner = (await db_session.execute(
        select(Field).where(Field.table_id == table.id, Field.name == "owner")
    )).scalar_one()
    assert owner.field_type == "text"
    assert owner.auto_populate[0]["source"] == "user"
    row = await _insert_blank(db_session, table, actor_id)
    assert row["owner_email"] == (await db_session.get(User, actor_id)).email


async def test_add_field_keeps_user_as_a_real_column_type(db_session, seeded):
    """`user` used to be flattened to text, so the picker never rendered and
    nothing could auto-fill from it."""
    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)

    await _call(db_session, "add_field", app_id, actor_id,
                table_name="Tasks", name="assignee", field_type="user",
                default_value="{{current_user}}")

    field = (await db_session.execute(
        select(Field).where(Field.table_id == table.id, Field.name == "assignee")
    )).scalar_one()
    assert field.field_type == "user"
    assert field.default_value == "{{current_user}}"


async def test_create_rule_with_apply_to_binds_and_fires(db_session, seeded):
    from app.models.rule import RuleBinding

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)

    result = await _call(
        db_session, "create_rule", app_id, actor_id,
        name="High priority status", kind="default", table_name="Tasks",
        default_set_json=[{"field": "status", "value": "Escalated"}],
        condition_json={"all": [{"field": "title", "operator": "eq", "value": "urgent"}]},
        apply_to="table",
    )

    binding = (await db_session.execute(
        select(RuleBinding).where(RuleBinding.rule_id == result["rule_id"])
    )).scalar_one()
    assert (binding.scope, binding.scope_id) == ("table", table.id)
    from app.services.record_service import RecordService
    # Rules are app-level: they fire for writes made through their own app.
    svc = RecordService(db_session, acting_app_id=app_id)
    hit = await svc.create_record(table.id, {"title": "urgent"}, actor_id=actor_id)
    miss = await svc.create_record(table.id, {"title": "calm"}, actor_id=actor_id)
    assert hit["status"] == "Escalated"
    assert not miss["status"]


async def test_create_rule_rejects_an_invented_token(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)

    with pytest.raises(Exception) as exc:
        await _call(
            db_session, "create_rule", app_id, actor_id,
            name="Bad token", kind="default", table_name="Tasks",
            default_set_json=[{"field": "status", "value": "{{logged_in_user}}"}],
        )
    assert "Unknown token" in str(getattr(exc.value, "message", exc.value))


async def test_bind_rule_resolves_a_column_name_and_refuses_a_missing_one(db_session, seeded):
    from app.models.rule import RuleBinding

    app_id, actor_id = seeded
    table = await _a_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Status default", kind="default", table_name="Tasks",
        default_value_template="New", apply_to="status",
    )
    await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Unbound one", kind="default", table_name="Tasks",
        default_set_json=[{"field": "title", "value": "x"}],
    )

    await _call(db_session, "bind_rule", app_id, actor_id,
                rule_name="Unbound one", scope="grid_column", field_name="title")
    with pytest.raises(Exception):
        await _call(db_session, "bind_rule", app_id, actor_id,
                    rule_name="Unbound one", scope="grid_column", field_name="nope")

    status_field = (await db_session.execute(
        select(Field).where(Field.table_id == table.id, Field.name == "title")
    )).scalar_one()
    scope_ids = (await db_session.execute(select(RuleBinding.scope_id))).scalars().all()
    assert status_field.id in scope_ids, "the column name was not resolved to the field id"


# ── Links: add_link_field is the one call for "pick X and copy its details" ──


async def test_add_link_field_to_a_table_creates_a_real_fk_and_fills(db_session, seeded):
    from app.models.relationship import TableRelationship
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    await _call(db_session, "create_table_with_fields", app_id, actor_id, name="Customers",
                fields=[{"name": "name", "field_type": "text"}, {"name": "phone", "field_type": "text"}])
    orders = await _a_table(db_session, app_id, actor_id, name="Orders")
    customers = await _table_row(db_session, app_id, "Customers")

    await _call(db_session, "add_link_field", app_id, actor_id,
                table_name="Orders", field_name="customer_id", links_to="table",
                target="Customers", show="name", fill={"phone": "customer_phone"})

    link = (await db_session.execute(
        select(Field).where(Field.table_id == orders.id, Field.name == "customer_id")
    )).scalar_one()
    assert link.related_table_id == customers.id, "the link column is not a real FK"
    assert link.link_config == {"display_field": "name"}
    rel = (await db_session.execute(
        select(TableRelationship).where(TableRelationship.to_table_id == customers.id)
    )).scalars().all()
    assert rel, "no relationship row — drill-down won't know about the link"
    svc = RecordService(db_session, acting_app_id=app_id)
    cust = await svc.create_record(customers.id, {"name": "Acme", "phone": "555"}, actor_id=actor_id)
    order = await svc.create_record(orders.id, {"customer_id": cust["id"]}, actor_id=actor_id)
    assert order["customer_phone"] == "555"


async def test_add_link_field_to_a_lookup_list(db_session, seeded):
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    orders = await _a_table(db_session, app_id, actor_id, name="Orders")
    await _call(db_session, "create_lookup", app_id, actor_id, name="Priorities", lookup_type="static",
                options=[{"value": "h", "label": "High"}, {"value": "l", "label": "Low"}])

    await _call(db_session, "add_link_field", app_id, actor_id,
                table_name="Orders", field_name="status", links_to="lookup",
                target="Priorities", fill={"label": "status_label"})

    status = (await db_session.execute(
        select(Field).where(Field.table_id == orders.id, Field.name == "status")
    )).scalar_one()
    assert status.link_config["kind"] == "lookup"
    row = await RecordService(db_session, acting_app_id=app_id).create_record(
        orders.id, {"status": "h"}, actor_id=actor_id,
    )
    assert row["status_label"] == "High"


async def test_inspect_schema_shows_links_fills_and_defaults(db_session, seeded):
    """The builder and custom-page AIs read links from the schema snapshot — so
    they send only the link column and let the server fill the rest."""
    app_id, actor_id = seeded
    await _call(db_session, "create_table_with_fields", app_id, actor_id, name="Customers",
                fields=[{"name": "name", "field_type": "text"}, {"name": "phone", "field_type": "text"}])
    await _a_table(db_session, app_id, actor_id, name="Orders")
    await _call(db_session, "add_link_field", app_id, actor_id,
                table_name="Orders", field_name="customer_id", links_to="table",
                target="Customers", show="name", fill={"phone": "customer_phone"})
    await _call(db_session, "set_user_field", app_id, actor_id,
                table_name="Orders", field_name="owner", fill={"email": "owner_email"})

    snap = await _call(db_session, "inspect_schema", app_id, actor_id)

    orders = next(t for t in snap["tables"] if t["name"] == "Orders")
    by_name = {f["name"]: f for f in orders["fields"]}
    assert by_name["customer_id"]["links_to"] == "table:Customers"
    assert by_name["customer_id"]["shows"] == "name"
    assert by_name["customer_id"]["fills"] == {"phone": "customer_phone"}
    assert by_name["owner"]["links_to"] == "user"
    assert by_name["owner"]["default"] == "{{current_user}}"


# ── Regressions found while writing the user guides ───────────────────────────


async def test_a_kanban_with_card_fields_keeps_its_own_name(db_session, seeded):
    """The `secondary_fields` loop once reused the variable holding the report
    name, so a board came out named after its last card field."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    result = await _call(
        db_session, "create_report", app_id, actor_id,
        name="Task Board", report_type="kanban", table_name="Tasks",
        config={"column_field": "status", "title_field": "title", "secondary_fields": ["amount"]},
    )

    assert result["report_name"] == "Task Board"
    report = await db_session.get(Report, result["report_id"])
    assert report.name == "Task Board"
    assert report.config["secondary_fields"] == ["amount"]


async def test_a_timesheet_report_records_its_table_in_the_config(db_session, seeded):
    """The timesheet widget and builder read `config.table_id`; without it the
    grid lists its rows but never loads an hour."""
    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="Hours", fields=[
            {"name": "work_date", "field_type": "date"},
            {"name": "hours", "field_type": "number"},
            {"name": "notes", "field_type": "text"},
        ],
    )
    table = await _table_row(db_session, app_id, "Hours")
    result = await _call(
        db_session, "create_report", app_id, actor_id,
        name="Weekly Hours", report_type="timesheet", table_name="Hours",
        config={"date_field": "work_date", "hours_field": "hours", "row_field": "notes"},
    )

    report = await db_session.get(Report, result["report_id"])
    assert report.table_id == table.id
    assert report.config["table_id"] == table.id


async def test_count_widget_filters_land_where_the_tile_reads_them(db_session, seeded):
    """The tool documents `filters`, but the KPI renderer reads `count_filters`;
    stored under the documented key the tile showed the unfiltered count."""
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    flt = [{"col": "status", "op": "eq", "value": "Open"}]
    await _call(
        db_session, "add_dashboard_widget", app_id, actor_id,
        dashboard_name="Ops", widget_type="count", source_name="Tasks",
        title="Open Tasks", config={"filters": flt},
    )
    await db_session.commit()

    page = (
        await db_session.execute(select(Dashboard).where(Dashboard.app_id == app_id))
    ).scalar_one()
    await db_session.refresh(page)
    tile = next(w for w in _widgets(page) if w.get("title") == "Open Tasks")
    assert tile["config"].get("count_filters") == flt, tile["config"]
    assert "filters" not in tile["config"]


async def test_count_widget_filters_must_name_a_column(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    with pytest.raises(ValidationError):
        await _call(
            db_session, "add_dashboard_widget", app_id, actor_id,
            dashboard_name="Ops", widget_type="count", source_name="Tasks",
            title="Bad", config={"filters": [{"op": "eq", "value": "Open"}]},
        )


# ── Formula rules (the App Builder's "Line Total" rule showed empty) ──────────


async def _lines_table(db, app_id, actor_id) -> Table:
    await _call(
        db, "create_table_with_fields", app_id, actor_id,
        name="Lines", fields=[
            {"name": "qty", "field_type": "number"},
            {"name": "unit_cost", "field_type": "number"},
            {"name": "line_total", "field_type": "number"},
        ],
    )
    return await _table_row(db, app_id, "Lines")


async def test_a_one_column_formula_rule_is_a_field_assignment_on_the_table(db_session, seeded):
    """`formula_expression` + `apply_to=<column>` was saved as a single
    expression bound to the grid column by field id: the Rules editor showed it
    empty, saving it there wiped it, and the evaluator never matched the
    binding. It is now a field assignment bound to the table."""
    from app.models.rule import Rule, RuleBinding
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    table = await _lines_table(db_session, app_id, actor_id)
    result = await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Line Total", kind="formula", table_name="Lines",
        formula_expression="ROUND({qty} * {unit_cost}, 2)", apply_to="line_total",
    )

    rule = await db_session.get(Rule, result["rule_id"])
    assert rule.formula_set_json == [{"field": "line_total", "expression": "ROUND({qty} * {unit_cost}, 2)"}]
    assert not rule.formula_expression
    binding = (await db_session.execute(
        select(RuleBinding).where(RuleBinding.rule_id == rule.id)
    )).scalar_one()
    assert (binding.scope, binding.scope_id) == ("table", table.id)

    svc = RecordService(db_session, acting_app_id=app_id)
    await svc.create_record(table.id, {"qty": 3, "unit_cost": 2.5}, actor_id=actor_id)
    rows, _ = await svc.list_records(table.id, offset=0, limit=10)
    assert float(rows[0]["line_total"]) == 7.5


async def test_formula_rule_assignments_must_name_real_columns(db_session, seeded):
    app_id, actor_id = seeded
    await _lines_table(db_session, app_id, actor_id)
    with pytest.raises(Exception, match="not found"):
        await _call(
            db_session, "create_rule", app_id, actor_id,
            name="Bad", kind="formula", table_name="Lines",
            formula_set_json=[{"field": "no_such_column", "expression": "{qty} * 2"}],
        )


async def test_a_grid_column_formula_binding_by_field_id_is_applied(db_session, seeded):
    """Rules bound to a grid column by field id (as the App Builder used to)
    were ignored by the formula evaluator, which matched names only."""
    from app.models.field import Field
    from app.schemas.rule import RuleCreate
    from app.services.record_service import RecordService
    from app.services.rule_service import RuleService

    app_id, actor_id = seeded
    table = await _lines_table(db_session, app_id, actor_id)
    col = (await db_session.execute(
        select(Field).where(Field.table_id == table.id, Field.name == "line_total")
    )).scalar_one()
    rule = await RuleService(db_session).create_rule(
        app_id,
        RuleCreate(name="Legacy total", kind="formula", formula_expression="{qty} * {unit_cost}", table_id=table.id),
        actor_id=actor_id,
    )
    await RuleService(db_session).create_binding(
        rule_id=rule.id, scope="grid_column", scope_id=col.id, params=None, strict=True,
    )

    svc = RecordService(db_session, acting_app_id=app_id)
    await svc.create_record(table.id, {"qty": 4, "unit_cost": 5}, actor_id=actor_id)
    rows, _ = await svc.list_records(table.id, offset=0, limit=10)
    assert float(rows[0]["line_total"]) == 20


async def test_get_table_fields_reports_what_computes_each_column(db_session, seeded):
    """The App Builder must see which source wins before it touches a formula."""
    app_id, actor_id = seeded
    await _lines_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Line Total", kind="formula", table_name="Lines",
        formula_set_json=[{"field": "line_total", "expression": "{qty} * {unit_cost}"}],
    )
    out = await _call(db_session, "get_table_fields", app_id, actor_id, table_name="Lines")

    col = next(f for f in out["fields"] if f["name"] == "line_total")
    assert col["computed_by"]["rule"] == "Line Total"
    assert col["computed_by"]["expression"] == "{qty} * {unit_cost}"
    assert out["formula_rules"][0]["computes"] == ["line_total"]
    assert "formula_precedence" in out


async def test_update_rule_changes_a_formula_in_place(db_session, seeded):
    from app.models.rule import Rule

    app_id, actor_id = seeded
    await _lines_table(db_session, app_id, actor_id)
    await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Line Total", kind="formula", table_name="Lines",
        formula_set_json=[{"field": "line_total", "expression": "{qty} * 2"}],
    )
    await _call(
        db_session, "update_rule", app_id, actor_id, rule_name="Line Total",
        formula_set_json=[{"field": "line_total", "expression": "{qty} * {unit_cost}"}],
    )
    rules = (await db_session.execute(select(Rule).where(Rule.app_id == app_id))).scalars().all()
    assert len(rules) == 1
    assert rules[0].formula_set_json == [{"field": "line_total", "expression": "{qty} * {unit_cost}"}]


async def test_formulas_without_curly_brackets_are_refused_with_a_hint(db_session, seeded):
    """`quantity * unit_cost` saved cleanly and failed on every row in the
    published app with "unknown name: 'quantity'"."""
    app_id, actor_id = seeded
    await _lines_table(db_session, app_id, actor_id)
    with pytest.raises(ValidationError, match=r"without curly brackets.*\{qty\}"):
        await _call(
            db_session, "create_rule", app_id, actor_id,
            name="Bare", kind="formula", table_name="Lines",
            formula_set_json=[{"field": "line_total", "expression": "qty * unit_cost"}],
        )
    with pytest.raises(ValidationError, match="not a column"):
        await _call(
            db_session, "create_rule", app_id, actor_id,
            name="Wrong name", kind="formula", table_name="Lines",
            formula_set_json=[{"field": "line_total", "expression": "{quantity} * {unit_cost}"}],
        )


async def test_audit_flags_formula_errors_and_overrides(db_session, seeded):
    from app.models.field import Field
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    table = await _lines_table(db_session, app_id, actor_id)
    await RecordService(db_session, acting_app_id=app_id).create_record(
        table.id, {"qty": 2, "unit_cost": 3}, actor_id=actor_id,
    )
    # A legacy column formula written without curly brackets (saved before the check).
    db_session.add(Field(id=str(uuid.uuid4()), table_id=table.id, name="bad_total",
                         field_type="formula", formula="qty * unit_cost", display_order=99))
    await db_session.flush()

    result = await _audit(db_session, app_id, actor_id)
    errs = _of_kind(result, "formula_errors")
    assert errs and "bad_total" in errs[0]["message"] and errs[0]["severity"] == "blocker"


# ── Excel workbooks: every sheet, not just the active one ─────────────────────


def _workbook(sheets: dict[str, list[list]], active: str | None = None) -> bytes:
    import io as _io
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    if active:
        wb.active = list(sheets).index(active)
    buf = _io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_BOOK = {
    "Employees": [["name", "dept"], ["Ada", "Ops"], ["Alan", "IT"]],
    "Notes": [],
    "Departments": [["dept", "manager"], ["Ops", "Grace"], ["IT", "Linus"], ["HR", "Mary"]],
}


async def test_the_builder_sees_every_sheet_of_a_workbook():
    """Only `wb.active` was read, so every other sheet was silently ignored."""
    from app.services.attachment_parser import parse_spreadsheet

    text_block = parse_spreadsheet("people.xlsx", _XLSX, _workbook(_BOOK, active="Departments"))
    assert "2 sheets" in text_block  # the empty 'Notes' sheet is skipped
    assert "Sheet 'Employees'" in text_block and "Sheet 'Departments'" in text_block
    assert "Ada" in text_block and "Linus" in text_block


async def test_import_refuses_to_guess_a_sheet_and_imports_the_one_named(db_session, seeded):
    app_id, actor_id = seeded
    registry.set_current_attachments([{
        "name": "people.xlsx", "type": _XLSX,
        "data": base64.b64encode(_workbook(_BOOK)).decode(),
    }])
    try:
        with pytest.raises(ValidationError, match="Employees, Departments"):
            await _call(db_session, "import_records_from_csv", app_id, actor_id, attachment_name="people.xlsx")
        await _call(
            db_session, "import_records_from_csv", app_id, actor_id,
            attachment_name="people.xlsx", sheet_name="Departments",
        )
        await _call(
            db_session, "import_records_from_csv", app_id, actor_id,
            attachment_name="people.xlsx", sheet_name="employees", table_name="Staff",
        )
    finally:
        registry.set_current_attachments(None)

    depts = await _table_row(db_session, app_id, "Departments")  # named after the sheet
    assert {"dept", "manager"} <= set(await _columns(db_session, depts))
    assert await _row_count(db_session, depts) == 3
    staff = await _table_row(db_session, app_id, "Staff")
    assert await _row_count(db_session, staff) == 2


# ── Formula rules are per app; formula columns are shared; links fill in place ─


async def test_a_formula_rule_applies_only_in_its_own_app(db_session, seeded):
    """The column's own formula applies in every app; a formula rule only in
    the app that made it (like default and validation rules)."""
    from app.schemas.app import AppCreate
    from app.services.app_service import AppService
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    org_id = (await db_session.get(App, app_id)).org_id
    other = await AppService(db_session).create_app(org_id, AppCreate(name=f"Other {uuid.uuid4().hex[:6]}"), creator_user_id=actor_id)
    table = await _lines_table(db_session, app_id, actor_id)
    await _call(
        db_session, "add_field", app_id, actor_id, table_name="Lines",
        name="shared_total", field_type="formula", formula="{qty} * {unit_cost}", result_format="number",
    )
    await _call(
        db_session, "create_rule", app_id, actor_id,
        name="Line Total", kind="formula", table_name="Lines",
        formula_set_json=[{"field": "line_total", "expression": "{qty} * {unit_cost} * 2"}],
    )
    await RecordService(db_session, acting_app_id=app_id).create_record(
        table.id, {"qty": 2, "unit_cost": 5}, actor_id=actor_id,
    )

    mine, _ = await RecordService(db_session, acting_app_id=app_id).list_records(table.id, offset=0, limit=5)
    theirs, _ = await RecordService(db_session, acting_app_id=other.id).list_records(table.id, offset=0, limit=5)
    assert float(mine[0]["shared_total"]) == 10 and float(theirs[0]["shared_total"]) == 10
    assert float(mine[0]["line_total"]) == 20
    assert theirs[0]["line_total"] in (None, "")  # the rule is not the other app's

    seen_by_other = await _call(db_session, "get_table_fields", other.id, actor_id, table_name="Lines")
    rule = seen_by_other["formula_rules"][0]
    assert rule["computes"] == [] and "another app" in rule["not_applied_because"]


async def test_add_field_creates_a_formula_column(db_session, seeded):
    from app.models.field import Field

    app_id, actor_id = seeded
    table = await _lines_table(db_session, app_id, actor_id)
    await _call(
        db_session, "add_field", app_id, actor_id, table_name="Lines",
        name="total", field_type="formula", formula="ROUND({qty} * {unit_cost}, 2)", result_format="currency",
    )
    f = (await db_session.execute(select(Field).where(Field.table_id == table.id, Field.name == "total"))).scalar_one()
    assert (f.field_type, f.formula, f.result_format) == ("formula", "ROUND({qty} * {unit_cost}, 2)", "currency")
    with pytest.raises(ValidationError, match="needs `formula`"):
        await _call(db_session, "add_field", app_id, actor_id, table_name="Lines", name="t2", field_type="formula")


async def test_link_records_fills_links_in_place_and_reports_misses(db_session, seeded):
    """Linking imported sheets used to delete and re-insert every row."""
    from app.services.record_service import RecordService

    app_id, actor_id = seeded
    await _call(db_session, "create_table_with_fields", app_id, actor_id, name="Vendors", fields=[
        {"name": "vendor_code", "field_type": "text"}, {"name": "vendor_name", "field_type": "text"}])
    await _call(db_session, "create_table_with_fields", app_id, actor_id, name="Parts", fields=[
        {"name": "part_no", "field_type": "text"}, {"name": "vendor_code", "field_type": "text"}])
    await _call(db_session, "insert_records", app_id, actor_id, table_name="Vendors", records=[
        {"vendor_code": "V1", "vendor_name": "Rush"}, {"vendor_code": "V2", "vendor_name": "Carter"}])
    await _call(db_session, "insert_records", app_id, actor_id, table_name="Parts", records=[
        {"part_no": "P1", "vendor_code": "V1"}, {"part_no": "P2", "vendor_code": "V2"},
        {"part_no": "P3", "vendor_code": " V1 "}, {"part_no": "P4", "vendor_code": "V9"}])
    await _call(db_session, "create_relationship", app_id, actor_id,
                from_table="Parts", to_table="Vendors", relationship_type="many_to_one")
    parts = await _table_row(db_session, app_id, "Parts")
    vendors = await _table_row(db_session, app_id, "Vendors")
    svc = RecordService(db_session, acting_app_id=app_id)
    before = {r["part_no"]: r["id"] for r in (await svc.list_records(parts.id, offset=0, limit=10))[0]}

    out = await _call(db_session, "link_records", app_id, actor_id,
                      table_name="Parts", link_field="vendor_id", match_column="vendor_code")

    assert out["linked_rows"] == 3 and out["unmatched_values"] == ["V9"] and out["rows_still_unlinked"] == 1
    v_ids = {r["vendor_code"]: r["id"] for r in (await svc.list_records(vendors.id, offset=0, limit=10))[0]}
    after = {r["part_no"]: r for r in (await svc.list_records(parts.id, offset=0, limit=10))[0]}
    assert {k: v["id"] for k, v in after.items()} == before  # same rows, not re-inserted
    assert str(after["P1"]["vendor_id"]) == v_ids["V1"] and str(after["P3"]["vendor_id"]) == v_ids["V1"]
    assert str(after["P2"]["vendor_id"]) == v_ids["V2"] and after["P4"]["vendor_id"] is None


async def test_update_form_layout_sets_where_related_grids_show(db_session, seeded):
    app_id, actor_id = seeded
    await _a_table(db_session, app_id, actor_id)
    await _call(db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Task")
    out = await _call(db_session, "update_form_layout", app_id, actor_id, form_name="Task", related_layout="tabs")
    assert out["related_layout"] == "tabs"
    form = (await db_session.execute(select(Form).where(Form.app_id == app_id, Form.name == "Task"))).scalar_one()
    assert form.layout_config == {"related": "tabs"}
    with pytest.raises(ValidationError):
        await _call(db_session, "update_form_layout", app_id, actor_id, form_name="Task", related_layout="sideways")
