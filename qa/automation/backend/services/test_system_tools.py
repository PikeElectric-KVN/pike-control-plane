"""The AI builder's system-tool handlers — `app/system_tools/`.

Why this file is not in `modules/`
----------------------------------
The rest of this tier is organised one file per `app/api/routes/*.py`, because
a route is the boundary the product actually has: something outside the process
sends a request and gets an answer. These handlers have no route. They are
dispatched by name out of a registry by `AgentLoopService`, with the model
choosing both the name and the arguments, and the only HTTP surface in front of
them (`POST /apps/{id}/ai/chat`) needs a live Anthropic key to reach them at
all — so this tier cannot drive them through a route even in principle.

What it can do is call `registry.dispatch`, which is the same entry the agent
loop uses, with the same four arguments. That is what these tests do.

What is worth testing here
--------------------------
The handlers are the AI builder's entire write surface: every table, field,
form, report, dashboard and lookup the model creates is created by one of these
functions. Their arguments come from a language model, which means malformed
input is not an edge case — it is the expected traffic. A handler that accepts
a half-specified request and writes something approximating it leaves the user
with an app they did not ask for and no error to explain it, so the contract
being asserted is narrow and consistent: **refuse, by name, with the parameter
that was missing or wrong.** The message matters because it goes back to the
model as a tool result, and a vague one makes the model retry blindly.

The registry tests come first because they are the only ones that fail when a
handler is *added* and half-wired: a seeded tool with no handler is a tool the
model will happily call and get a dispatch error from.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401 — importing registers every @register handler
from app.core.errors import NotFoundError, ValidationError
from app.models.form import Form, FormField
from app.models.org import Org
from app.models.user import User
from app.schemas.app import AppCreate
from app.services.app_service import AppService
from app.system_tools import builder_handlers, registry

# No module-level `pytest.mark.asyncio`: `asyncio_mode = "auto"` already runs
# the coroutines, and marking the sync parsing tests below warns on every run.


# ── Helpers ───────────────────────────────────────────────────────────────────


async def _seed_app(db: AsyncSession) -> tuple[str, str]:
    """A real org + app, provisioned the way the product provisions them.

    `AppService.create_app` is used rather than inserting the rows directly
    because it also creates the org's Postgres schema — without it any handler
    that issues DDL fails on a schema that does not exist, which would read as
    a handler bug rather than as a test that skipped the setup.

    Returns `(app_id, actor_id)`.
    """
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"SysTool Org {uid}", slug=f"systool-{uid}")
    user = User(
        id=str(uuid.uuid4()),
        email=f"systool-{uid}@example.com",
        hashed_password="x",
        full_name="Sys User",
    )
    db.add_all([org, user])
    await db.flush()
    app_row = await AppService(db).create_app(
        org.id, AppCreate(name=f"SysTool App {uid}"), creator_user_id=user.id
    )
    return app_row.id, user.id


@pytest.fixture
async def seeded(db_session: AsyncSession) -> tuple[str, str]:
    return await _seed_app(db_session)


async def _call(db: AsyncSession, tool: str, app_id: str, actor_id: str, **input_data):
    """Dispatch exactly the way `AgentLoopService` does."""
    return await registry.dispatch(
        tool_name=f"ai_builder.{tool}",
        db=db,
        app_id=app_id,
        actor_id=actor_id,
        input_data=input_data,
    )


def _node(node_id: str, node_type: str, **extra) -> dict:
    """One React-Flow node in the shape `WorkflowNodeIn` parses.

    Spelled out here because a dict that misses `id` or `node_type` is
    rejected during parsing with a pydantic message, which would let a test
    looking for a *semantic* refusal pass for the wrong reason.
    """
    return {"id": node_id, "node_type": node_type, "action_config": {}, **extra}


async def _refuses(db, tool, app_id, actor_id, *, mentions: list[str], **input_data) -> str:
    """Assert the handler refuses, and that the message names what was wrong.

    The message is the only thing the model gets back, so "it raised" is not
    the whole contract — a refusal that does not name the parameter sends the
    model round the same loop again. Returns the message so a caller can make
    a further assertion on it.
    """
    with pytest.raises(ValidationError) as exc:
        await _call(db, tool, app_id, actor_id, **input_data)
    message = str(exc.value)
    for token in mentions:
        assert token in message, (
            f"ai_builder.{tool} refused, but its message does not mention "
            f"{token!r} — the model is told something is wrong without being "
            f"told what. Got: {message}"
        )
    return message


# ── The registry ──────────────────────────────────────────────────────────────


def test_every_seeded_tool_has_a_handler():
    """A seed with no handler is worse than a missing tool: the model is told
    the capability exists, calls it, and gets a dispatch failure it cannot
    diagnose or route around."""
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    seeded_names = {t["name"] for t in SYSTEM_TOOLS}
    registered = set(registry.registered_names())
    assert seeded_names - registered == set(), (
        f"seeded with no handler: {sorted(seeded_names - registered)}"
    )


def test_every_handler_is_seeded():
    """And the reverse — a handler nobody seeded is dead code the model can
    never reach, which is usually a half-finished wiring job rather than a
    deliberate choice."""
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    seeded_names = {t["name"] for t in SYSTEM_TOOLS}
    registered = set(registry.registered_names())
    assert registered - seeded_names == set(), (
        f"registered but unreachable: {sorted(registered - seeded_names)}"
    )


def test_the_seeded_builder_model_is_the_smart_tier_model():
    """`builder_model.choices_for` offers `ANTHROPIC_SMART` as this agent's
    default and `get_override` discards any stored value not in that list. So
    if the seeded model drifts from it, the picker shows a "current" entry that
    is not what the agent sends, and the seeded value can never be chosen back
    once someone overrides it. They were already out of step once.
    """
    from app.llm.provider import ANTHROPIC_SMART
    from app.system_tools.builder_tool_seeds import SYSTEM_APP_BUILDER_AGENT_MODEL

    assert SYSTEM_APP_BUILDER_AGENT_MODEL == ANTHROPIC_SMART, (
        f"seeded model {SYSTEM_APP_BUILDER_AGENT_MODEL!r} != "
        f"ANTHROPIC_SMART {ANTHROPIC_SMART!r} — update both in the same change"
    )


def test_the_documented_builder_capabilities_are_all_registered():
    """The named subset the AI-builder docs and prompts promise. Separate from
    the two tests above so that deleting a handler *and* its seed together —
    which keeps both sets equal — still fails here."""
    expected = {
        "ai_builder.inspect_schema",
        "ai_builder.list_tables",
        "ai_builder.get_table_fields",
        "ai_builder.create_table_with_fields",
        "ai_builder.add_field",
        "ai_builder.update_field",
        "ai_builder.delete_field",
        "ai_builder.delete_table",
        "ai_builder.create_form",
        "ai_builder.update_form_layout",
        "ai_builder.create_report",
        "ai_builder.update_report",
        "ai_builder.create_dashboard",
        "ai_builder.add_dashboard_widget",
        "ai_builder.remove_dashboard_widget",
        "ai_builder.create_workflow",
        "ai_builder.save_workflow_steps",
        "ai_builder.add_workflow_trigger",
        "ai_builder.update_workflow",
        "ai_builder.create_lookup",
        "ai_builder.create_relationship",
        "ai_builder.create_saved_view",
        "ai_builder.create_validation_rule",
        "ai_builder.insert_records",
        "ai_builder.import_records_from_csv",
        "ai_builder.update_app_icon",
        "ai_builder.update_dashboard_icon",
    }
    missing = expected - set(registry.registered_names())
    assert not missing, f"documented builder tools missing from the registry: {sorted(missing)}"


# ── Inspection: what the model sees before it writes anything ─────────────────


async def test_inspect_schema_on_an_empty_app_returns_empty_lists_not_an_error(
    db_session, seeded
):
    """The model calls this first, on an app that by definition has nothing in
    it yet. Raising here would make "build me an app" fail on its first turn."""
    app_id, actor_id = seeded
    result = await _call(db_session, "inspect_schema", app_id, actor_id)
    for key in ("tables", "forms", "reports", "dashboards", "workflows"):
        assert result.get(key) == [], f"{key} should be an empty list on a new app, got {result.get(key)!r}"


async def test_list_tables_returns_one_flat_list(db_session, seeded):
    """One key, always present. There is no owned/shared split to report:
    tables belong to the org, so every table the app can see is equally the
    app's to read and to alter. The old split made the model treat half the
    org's tables as off-limits to change."""
    app_id, actor_id = seeded
    result = await _call(db_session, "list_tables", app_id, actor_id)
    assert result == {"tables": []}


async def test_get_table_fields_requires_a_table_name(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "get_table_fields", app_id, actor_id, mentions=["table_name"])


async def test_get_table_fields_on_an_unknown_table_is_not_found(db_session, seeded):
    """`NotFoundError`, not `ValidationError`: the argument was well-formed and
    the model's mistake was factual, so the message it gets back should send it
    to `list_tables` rather than to a different argument shape."""
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError) as exc:
        await _call(db_session, "get_table_fields", app_id, actor_id, table_name="nope")
    assert "nope" in str(exc.value)


# ── Tables and fields ─────────────────────────────────────────────────────────


async def test_create_table_requires_a_name(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_table_with_fields", app_id, actor_id,
        mentions=["name"], fields=[{"name": "title", "field_type": "text"}],
    )


async def test_add_field_requires_the_table_the_name_and_the_type(db_session, seeded):
    """All three in one message rather than one per round trip — the model
    re-sends the whole call, so telling it about one missing argument at a time
    costs a turn each."""
    app_id, actor_id = seeded
    message = await _refuses(
        db_session, "add_field", app_id, actor_id,
        mentions=["table_name", "name", "field_type"], table_name="Tasks",
    )
    assert "add_field" in message, "the message should name the tool that refused"


async def test_add_field_to_an_unknown_table_is_not_found(db_session, seeded):
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(
            db_session, "add_field", app_id, actor_id,
            table_name="ghost", name="title", field_type="text",
        )


# ── CSV import: the two pure helpers that decide the schema ───────────────────
#
# `import_records_from_csv` provisions a table from a file the user dropped into
# the chat, so these two functions decide the column names and types of a table
# nobody reviewed first. They are pure, so they are tested directly rather than
# through a file upload.


@pytest.mark.parametrize(
    "samples,expected",
    [
        (["1", "2", "3"], "integer"),
        (["1.5", "2", "3.14"], "number"),
        (["true", "false", "yes"], "boolean"),
        (["2024-01-01", "2024-02-15"], "date"),
        (["a@b.com", "c@d.org"], "email"),
        (["hello", "world"], "text"),
        # All-empty has no evidence either way; text is the only type that can
        # hold whatever shows up in the rows that were not sampled.
        (["", "  ", ""], "text"),
    ],
)
def test_csv_type_inference(samples, expected):
    assert builder_handlers._infer_csv_type(samples) == expected


def test_a_column_of_bare_ones_and_zeroes_is_an_integer_not_a_boolean():
    """`0` and `1` are in the boolean vocabulary, but a column of them is far
    more often a count or a flag-as-number. The inference only commits to
    boolean on seeing a textual one, which is the distinction worth pinning:
    guessing boolean here would silently discard every value above 1."""
    assert builder_handlers._infer_csv_type(["0", "1", "1", "0"]) == "integer"
    assert builder_handlers._infer_csv_type(["0", "1", "true"]) == "boolean"


@pytest.mark.parametrize(
    "header,expected",
    [
        ("First Name", "first_name"),
        ("Email-Address!", "email_address"),
        # A leading digit is not a legal identifier start, so it gets a prefix
        # rather than being dropped — dropping it would collide "1st" with "st".
        ("123count", "col_123count"),
        # A header that is nothing but punctuation still has to produce a
        # usable column, because the CSV has a column there either way.
        ("", "column"),
        ("   ", "column"),
        ("!!!", "column"),
    ],
)
def test_csv_header_slugs(header, expected):
    assert builder_handlers._slugify_column(header) == expected


def test_a_very_long_header_is_truncated_to_a_legal_identifier():
    """Postgres truncates identifiers over 63 bytes itself, silently — two long
    headers that differ only past the cut would become the same column. Cutting
    at 60 here keeps the truncation visible on this side of the boundary."""
    assert len(builder_handlers._slugify_column("x" * 200)) == 60


# ── Forms ─────────────────────────────────────────────────────────────────────


async def test_create_form_requires_the_table_and_the_name(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "create_form", app_id, actor_id, mentions=["table_name", "name"])


async def test_create_form_against_an_unknown_table_is_not_found(db_session, seeded):
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(db_session, "create_form", app_id, actor_id, table_name="ghost", name="Intake")


async def test_create_form_without_a_field_list_attaches_the_tables_own_fields(
    db_session, seeded
):
    """A `Form` row with no `FormField` rows renders as a blank page — the user
    asked for a form and got an empty box. When the model does not say which
    fields it wants, every non-system column is attached, so the default
    outcome is a usable form rather than an empty one.

    Asserted on the rows, not on the handler's source: the previous version of
    this test grepped `create_form` for the string "add_form_field", which
    passed for any refactor that kept the name and failed for any that didn't,
    regardless of whether a form came out usable.
    """
    app_id, actor_id = seeded
    await _call(
        db_session, "create_table_with_fields", app_id, actor_id,
        name="Tasks",
        fields=[
            {"name": "title", "field_type": "text"},
            {"name": "done", "field_type": "boolean"},
        ],
    )
    await _call(db_session, "create_form", app_id, actor_id, table_name="Tasks", name="Intake")

    form = (
        await db_session.execute(select(Form).where(Form.app_id == app_id))
    ).scalar_one()
    attached = (
        await db_session.execute(select(FormField).where(FormField.form_id == form.id))
    ).scalars().all()
    assert len(attached) >= 2, (
        "a form created without an explicit field list must still carry the "
        f"table's own fields; got {len(attached)}"
    )
    assert len({f.display_order for f in attached}) == len(attached), (
        "form fields need distinct display_order values or the renderer's sort "
        "is arbitrary"
    )


async def test_update_form_layout_requires_the_form_name(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "update_form_layout", app_id, actor_id, mentions=["form_name"])


async def test_update_form_layout_on_an_unknown_form_is_not_found(db_session, seeded):
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(db_session, "update_form_layout", app_id, actor_id, form_name="ghost")


# ── Validation rules ──────────────────────────────────────────────────────────


async def test_create_validation_rule_requires_its_four_arguments(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_validation_rule", app_id, actor_id,
        mentions=["table_name", "name", "rule_type", "error_message"],
        table_name="Tasks",
    )


async def test_create_validation_rule_rejects_an_unknown_rule_type(db_session, seeded):
    """And lists the types it will take. A rule stored with a type nothing
    evaluates is a rule that silently never fires — the record saves, the
    constraint the user asked for does not exist, and nothing says so."""
    app_id, actor_id = seeded
    message = await _refuses(
        db_session, "create_validation_rule", app_id, actor_id,
        mentions=["rule_type"],
        table_name="Tasks", name="r", rule_type="telepathy", error_message="no",
    )
    assert "[" in message or "'" in message, (
        "the refusal should enumerate the accepted rule types, not just say the "
        f"given one is wrong: {message}"
    )


# ── Reports ───────────────────────────────────────────────────────────────────


async def test_create_report_requires_a_name_and_a_type(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "create_report", app_id, actor_id, mentions=["name", "report_type"])


async def test_a_chart_subtype_is_not_a_report_type(db_session, seeded):
    """`bar` is a `chart_type`, not a `report_type` — an easy confusion for the
    model because both appear in the same argument list. Accepting it would
    create a report of a type no renderer handles, which shows up as a blank
    tile on a dashboard rather than as an error."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_report", app_id, actor_id,
        mentions=["report_type"], name="Sales", report_type="bar",
    )


async def test_a_chart_report_requires_something_to_group_by(db_session, seeded):
    """A chart with no `group_by` has one bar. The handler refuses rather than
    rendering the degenerate case, because the model can supply the column."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_report", app_id, actor_id,
        mentions=["group_by"],
        name="Chart", report_type="chart", chart_type="bar", table_name="Tasks",
    )


async def test_a_chart_report_requires_a_source_table(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_report", app_id, actor_id,
        mentions=["table_name"],
        name="Chart", report_type="chart", chart_type="bar",
        config={"group_by": "status"},
    )


async def test_a_map_report_requires_both_coordinate_fields(db_session, seeded):
    """One of the two is not enough and is the likelier mistake: a map with a
    latitude and no longitude plots every point on a meridian."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_report", app_id, actor_id,
        mentions=["lat_field", "lng_field"],
        name="Map", report_type="map", table_name="Tasks",
        config={"lat_field": "lat"},
    )


# ── Dashboards and widgets ────────────────────────────────────────────────────


async def test_create_dashboard_requires_a_name(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "create_dashboard", app_id, actor_id, mentions=["name"])


async def test_add_dashboard_widget_requires_the_dashboard_and_the_widget_type(
    db_session, seeded
):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "add_dashboard_widget", app_id, actor_id,
        mentions=["dashboard_name", "widget_type"],
    )


@pytest.mark.parametrize("col_span", [0, 5, -1, 99])
async def test_add_dashboard_widget_rejects_a_col_span_off_the_grid(
    db_session, seeded, col_span
):
    """The dashboard grid is four columns wide. A widget claiming five breaks
    the packer's row arithmetic and overlaps whatever follows it, so the span
    is checked before anything is written rather than clamped quietly."""
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _refuses(
        db_session, "add_dashboard_widget", app_id, actor_id,
        mentions=["col_span"],
        dashboard_name="Ops", widget_type="count", col_span=col_span,
    )


async def test_add_dashboard_widget_rejects_a_non_numeric_col_span(db_session, seeded):
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _refuses(
        db_session, "add_dashboard_widget", app_id, actor_id,
        mentions=["col_span"],
        dashboard_name="Ops", widget_type="count", col_span="wide",
    )


async def test_add_dashboard_widget_to_an_unknown_dashboard_is_not_found(db_session, seeded):
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(
            db_session, "add_dashboard_widget", app_id, actor_id,
            dashboard_name="ghost", widget_type="count",
        )


async def test_remove_dashboard_widget_requires_the_dashboard(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "remove_dashboard_widget", app_id, actor_id, mentions=["dashboard_name"]
    )


async def test_remove_dashboard_widget_needs_something_to_identify_the_widget(
    db_session, seeded
):
    """Naming only the dashboard would make "remove the widget" ambiguous on
    any dashboard with more than one — and the destructive reading of an
    ambiguous delete is the wrong default."""
    app_id, actor_id = seeded
    await _call(db_session, "create_dashboard", app_id, actor_id, name="Ops")
    await _refuses(
        db_session, "remove_dashboard_widget", app_id, actor_id,
        mentions=["title", "source_name"], dashboard_name="Ops",
    )


# ── Lookups ───────────────────────────────────────────────────────────────────


async def test_create_lookup_requires_a_name_and_a_type(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(db_session, "create_lookup", app_id, actor_id, mentions=["name", "lookup_type"])


async def test_create_lookup_rejects_an_unknown_type(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_lookup", app_id, actor_id,
        mentions=["lookup_type", "static", "sql"],
        name="Statuses", lookup_type="magic",
    )


async def test_a_static_lookup_requires_its_options(db_session, seeded):
    """A static lookup with no options renders as an empty dropdown — the field
    exists, the user cannot pick anything, and the form cannot be submitted."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_lookup", app_id, actor_id,
        mentions=["options"], name="Statuses", lookup_type="static",
    )


async def test_a_sql_lookup_requires_its_query(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_lookup", app_id, actor_id,
        mentions=["sql_query"], name="Owners", lookup_type="sql",
    )


# ── Relationships ─────────────────────────────────────────────────────────────
#
# This handler issues DDL — it adds a foreign-key column to the child table and
# indexes it. A half-specified call is therefore not a no-op the model can
# retry freely: the refusals below are what stop a guess from altering the
# schema.


async def test_create_relationship_requires_both_tables_and_a_type(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_relationship", app_id, actor_id,
        mentions=["from_table", "to_table", "relationship_type"],
    )


async def test_create_relationship_rejects_an_unknown_type(db_session, seeded):
    """The type decides which side gets the FK column, so an unrecognised one
    has no sensible default to fall back on."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_relationship", app_id, actor_id,
        mentions=["relationship_type", "one_to_many"],
        from_table="Customers", to_table="Orders", relationship_type="sideways",
    )


async def test_a_table_cannot_be_related_to_itself(db_session, seeded):
    """Not a hypothetical: `create_relationship(from="Tasks", to="Tasks")` is a
    plausible reading of "link tasks to each other", and the handler would add
    a `task_id` column to `Tasks` pointing at itself."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_relationship", app_id, actor_id,
        mentions=["differ"],
        from_table="Tasks", to_table="tasks", relationship_type="one_to_many",
    )


# ── Saved views ───────────────────────────────────────────────────────────────


async def test_create_saved_view_rejects_an_unknown_view_type(db_session, seeded):
    """Each view type is a different renderer. One the frontend has never heard
    of stores cleanly and then renders as a blank page."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_saved_view", app_id, actor_id,
        mentions=["view_type", "kanban"],
        table_name="Tasks", name="Board", view_type="spreadsheet",
    )


async def test_create_saved_view_on_an_unknown_table_is_not_found(db_session, seeded):
    """A view is attached to a table by name, and the name comes from the
    model. A missing table must be a NotFound the model can act on, not a
    foreign-key error surfaced as a 500."""
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(
            db_session, "create_saved_view", app_id, actor_id,
            table_name="NoSuchTable", name="Board", view_type="kanban",
        )


# ── Workflows ─────────────────────────────────────────────────────────────────
#
# A workflow the model half-specifies is the most expensive kind of bad output
# in the builder: it is saved, it looks right in the designer, and it either
# never fires or fires and does nothing. None of that surfaces until a user
# waits for an automation that was never going to run.


async def test_create_workflow_requires_a_name_and_a_trigger(db_session, seeded):
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_workflow", app_id, actor_id, mentions=["name", "trigger_type"]
    )


async def test_a_scheduled_workflow_requires_a_cron_expression(db_session, seeded):
    """Without one there is no schedule, so the workflow is saved as scheduled
    and never runs — the failure mode is silence, not an error."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_workflow", app_id, actor_id,
        mentions=["cron_expression"],
        name="Nightly", trigger_type="scheduled",
        nodes=[_node("n1", "action")],
    )


async def test_a_workflow_needs_at_least_one_node(db_session, seeded):
    """A trigger with nothing behind it fires and does nothing."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_workflow", app_id, actor_id,
        mentions=["nodes"], name="Empty", trigger_type="record_created", nodes=[],
    )


async def test_a_manual_workflow_needs_nodes_too(db_session, seeded):
    """Worth its own test: `manual` is the one trigger where "nothing happens
    until somebody asks" is the point, which makes it the trigger where an
    empty body is easiest to wave through."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_workflow", app_id, actor_id,
        mentions=["nodes"], name="Manual", trigger_type="manual", nodes=[],
    )


async def test_a_workflow_of_nothing_but_end_nodes_is_refused(db_session, seeded):
    """The `nodes` list is non-empty, so the check above passes — and the
    workflow still does nothing. This is the shape a model produces when it
    knows it needs nodes but has not decided what they are."""
    app_id, actor_id = seeded
    await _refuses(
        db_session, "create_workflow", app_id, actor_id,
        mentions=["end"],
        name="Pointless", trigger_type="manual",
        nodes=[_node("n1", "end"), _node("n2", "end")],
    )


async def test_save_workflow_steps_on_an_unknown_workflow_is_not_found(db_session, seeded):
    app_id, actor_id = seeded
    with pytest.raises(NotFoundError):
        await _call(
            db_session, "save_workflow_steps", app_id, actor_id,
            workflow_name="ghost", nodes=[_node("n1", "end")],
        )


async def test_switching_a_workflow_to_scheduled_requires_a_cron_expression(
    db_session, seeded
):
    """The same gap as creation, down the edit path — a workflow that was
    valid as `manual` must not become a scheduled one with no schedule."""
    app_id, actor_id = seeded
    await _call(
        db_session, "create_workflow", app_id, actor_id,
        name="Switchable", trigger_type="manual",
        nodes=[_node("n1", "action", action_type="create_record")],
    )
    await _refuses(
        db_session, "update_workflow", app_id, actor_id,
        mentions=["cron_expression"],
        workflow_name="Switchable", trigger_type="scheduled",
    )


def test_the_portal_themes_match_the_ones_the_frontend_can_render():
    """`_PORTAL_THEMES` gates what the AI builder may store in
    `app.config.portal.theme`; `frontend/src/lib/themes.ts` is the list the
    portal actually has CSS for and the settings card actually offers.

    A name on only one side fails silently in both directions. Backend-only:
    the agent sets a theme, the handler accepts it, the settings card shows
    nothing selected and the portal renders in whatever it rendered in before.
    Frontend-only: an owner picks a palette by hand that the agent can never
    choose and `configure_portal` refuses to set.

    Parsed rather than imported — there is no Node in this tier, and the point
    is to read the file the browser ships, not a copy of it.
    """
    import re
    from pathlib import Path

    from app.system_tools.builder_handlers import _PORTAL_THEMES

    source = Path(__file__).resolve().parents[4] / "frontend/src/lib/themes.ts"
    if not source.exists():  # a backend-only checkout has nothing to compare
        pytest.skip(f"{source} is not present")

    text = source.read_text(encoding="utf-8")
    frontend = set(re.findall(r"value:\s*'([a-z]+)'", text))
    assert frontend, f"no theme values parsed out of {source} — did its shape change?"

    assert frontend == set(_PORTAL_THEMES), (
        f"only in themes.ts: {sorted(frontend - set(_PORTAL_THEMES))}; "
        f"only in _PORTAL_THEMES: {sorted(set(_PORTAL_THEMES) - frontend)}"
    )


def test_the_configure_portal_seed_offers_exactly_those_themes():
    """The seed's enum is what the model sees. An enum wider than the handler's
    list hands it values that are refused on the way back; narrower, and a
    palette the product ships can never be chosen by the builder at all."""
    from app.system_tools.builder_handlers import _PORTAL_THEMES
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    seed = next(t for t in SYSTEM_TOOLS if t["name"] == "ai_builder.configure_portal")
    enum = seed["input_schema"]["properties"]["theme"]["enum"]

    assert enum == list(_PORTAL_THEMES)
