"""App Builder system-tool handlers.

Each handler wraps the same service-layer calls the legacy monolithic
[`ai_builder_service.build_app`](app/services/ai_builder_service.py) makes
today, but exposed as individual tools the agent can call iteratively.

Strict scope rule: `app_id` always comes from the caller (the agent loop,
which receives it from the invoke URL's path param). Handlers MUST NOT read
`app_id` out of `input_data` — Claude has no way to redirect a tool at a
different app.

MVP set shipped in PR 2:
  • ai_builder.inspect_schema
  • ai_builder.list_tables
  • ai_builder.get_table_fields
  • ai_builder.create_table_with_fields
  • ai_builder.add_field

Remaining tools (form, report, dashboard, workflow, relationship, lookup,
update_field, delete_field, rename_table, insert_records) are scaffolded as
follow-up work — the registry pattern makes adding each one a 20-line change.
"""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PikeException, ValidationError
from app.db.inspect_utils import table_column_info
from app.repositories.field_repo import FieldRepository
from app.repositories.table_repo import TableRepository
from app.repositories.validation_rule_repo import ValidationRuleRepository
from app.schemas.field import FieldCreate, FieldUpdate
from app.schemas.form import FormCreate, FormFieldCreate, FormUpdate
from app.schemas.lookup import LookupCreate
from app.schemas.relationship import RelationshipCreate
from app.schemas.report import DashboardCreate, ReportCreate, ReportUpdate
from app.schemas.table import TableCreate
from app.schemas.validation_rule import ValidationRuleCreate
from app.schemas.workflow import WorkflowCreate, WorkflowNodeIn, WorkflowUpdate
from app.schemas.agent import AgentCreate
from app.schemas.tool import ToolCreate
from app.services.agent_service import AgentService
from app.services.designer_service import DesignerService
from app.services.field_service import FieldService
from app.services.form_service import FormService
from app.services.lookup_service import LookupService
from app.services.record_service import RecordService
from app.services.report_service import ReportService
from app.services.table_service import TableService
from app.services.tool_service import ToolService
from app.services.workflow_service import WorkflowService
from app.system_tools.registry import register


async def _recover(db: AsyncSession) -> None:
    """Make the session usable again after a swallowed database error.

    For the handlers that collect per-item failures and carry on — `insert_records`
    above all, which reports `{"inserted": n, "failed": m}` rather than giving up
    on the whole batch. Postgres aborts the entire transaction on any failed
    statement, so without this the FIRST bad row makes every row after it fail
    too, and the damage outlives the call: every later tool in the agent's turn
    dies on `current transaction is aborted`, and the turn finally breaks when
    the route tries to save the user's own chat message.

    Safe here precisely because `create_record` commits each row as it goes and
    `_commit_schema` has already published any schema this turn built, so the
    rollback discards only the row that just failed.
    """
    from app.db.routing import recover_sessions

    await recover_sessions(db)


async def _commit_schema(db: AsyncSession) -> None:
    """Publish a schema change before anything else in the turn can undo it.

    The agent loop rolls the whole session back whenever a tool raises
    (`_recover_session`), and `insert_records` does the same on every bad row.
    Both are documented as safe only for callers that "commit as they go" — so a
    schema tool that merely flushed had its table or column erased by the next
    failure, several tool calls later, long after the model had told the user it
    was created. That is what "it says it created the table, then says the table
    does not exist" was.

    Both planes, data first, matching `get_db`'s order: the metadata row is
    written on the control session but the CREATE TABLE / ALTER TABLE ran on the
    org's shard (`ProvisioningService._ddl_db` routes any schema-qualified name
    there). Committing only the control side would publish a table whose columns
    do not exist yet.
    """
    from app.db.routing import commit_data_sessions

    await commit_data_sessions(db)
    await db.commit()


async def _check_duplicate_name(
    db: AsyncSession,
    model_class: type,
    name: str,
    *,
    kind: str,
    update_hint: str,
    **scope: Any,
) -> dict[str, Any] | None:
    """Return a `warning: duplicate_name` payload if a row with the same name
    already exists within `scope` (e.g. `app_id=X` or `table_id=Y`); otherwise
    None.

    create_* handlers call this BEFORE inserting and, when it returns a dict,
    hand that dict straight back to the LLM as the tool result. The LLM then
    decides whether to update the existing resource, rename, or re-send the
    call with `force_duplicate: true` to acknowledge it really wants a second
    same-named row. This is a server-side guard on top of the prompt's
    "PREFER UPDATE OVER CREATE" guidance — needed because Claude doesn't
    always call inspect_schema first.
    """
    from sqlalchemy import select as _select
    stmt = _select(model_class).where(model_class.name == name)
    for col, val in scope.items():
        stmt = stmt.where(getattr(model_class, col) == val)
    existing = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    if not existing:
        return None
    return {
        "warning": "duplicate_name",
        "existing_id": existing.id,
        "existing_name": existing.name,
        "kind": kind,
        "message": (
            f"A {kind} named '{name}' already exists in this scope "
            f"(id={existing.id}). To modify it, {update_hint}. "
            f"To intentionally create another {kind} with the same name, "
            f"re-send this call with `force_duplicate: true`."
        ),
    }


# Build-version sentinel — bump this any time create_workflow / save_workflow_steps
# semantics change. Logged at first dispatch so operators can confirm the running
# process picked up the latest handler code after a uvicorn restart.
BUILDER_HANDLERS_VERSION = "2026-05-15-workflow-coerce-python-v8"


from app.workflow.conditions import BRANCH_OPS as _BRANCH_OPS, coerce_condition  # noqa: E402


def _coerce_branch_condition(raw: Any) -> dict | None:
    """Normalize a branch's `condition` into the canonical {field, op, value}
    shape (see app/workflow/conditions.py — the engine uses the same parser).

    Agents tend to emit conditions as free-form strings ("stock_level <=
    reorder_level"); the canvas IfElseNode / SwitchNode only renders a
    structured condition. Returns None for a default branch with no condition.
    Raises ValidationError if the input can't be turned into either.
    """
    try:
        return coerce_condition(raw)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def _normalize_branches(parsed_nodes: list) -> None:
    """Mutate parsed_nodes in place: coerce every branch condition to canonical shape.

    Also enforces:
      - if_else nodes have at least 2 branches (the "yes" path with a
        condition + a default "no" path).
      - switch nodes have at least 2 branches.
      - Each branch dict has a `label` so the canvas can render the handle.
    """
    for n in parsed_nodes:
        if n.node_type not in ("if_else", "switch"):
            continue
        branches_in = n.branches or []
        if len(branches_in) < 2:
            raise ValidationError(
                f"node {n.id!r} ({n.node_type}) needs at least 2 branches "
                "(e.g. a primary path with a condition + a default fallback)."
            )
        coerced: list[dict] = []
        for i, b in enumerate(branches_in):
            if not isinstance(b, dict):
                raise ValidationError(
                    f"node {n.id!r} branches[{i}] must be a dict, got {type(b).__name__}."
                )
            label = str(b.get("label") or f"Branch {i + 1}")
            condition = _coerce_branch_condition(b.get("condition"))
            entry: dict = {"label": label, "next_step_id": b.get("next_step_id")}
            if condition is not None:
                entry["condition"] = condition
            coerced.append(entry)
        n.branches = coerced


# Canonical action_types the workflow engine has handlers for. Anything not
# in this set is silently skipped at execution time — reject upfront so the
# agent doesn't ship dead steps. For anything not in this list, the agent
# must fall back to `python` with custom code in action_config.code.
_SUPPORTED_ACTION_TYPES = frozenset({
    "send_email", "send_notification",
    "create_record", "update_record", "delete_record",
    "if_condition", "python", "webhook", "rest_api", "approval", "agent",
    "tool",
})

# node_types that legitimately carry no action_type (control-flow only).
_CONTROL_FLOW_NODE_TYPES = frozenset({
    "if_else", "switch", "loop", "parallel", "end",
})

# Every node must declare one of these types.
_SUPPORTED_NODE_TYPES = frozenset({"action"} | _CONTROL_FLOW_NODE_TYPES)


def _validate_and_normalize_workflow_nodes(parsed_nodes: list) -> None:
    """Validate + normalize node_types, action_types, and branches in place.

    The mutation behavior is critical: by the time this returns, every
    action node in `parsed_nodes` has a non-empty action_type from the
    canonical set, and every if_else/switch branch has the canonical
    {field, op, value} condition shape. save_graph and the flow-graph
    synthesizer both consume this list, so both the persisted
    workflow_steps rows AND the canvas representation end up consistent.

    Steps:
      1. Reject any node whose node_type isn't in the canonical set.
      2. For node_type='action' with MISSING action_type — coerce to
         'python' and put a TODO stub in action_config.code. This is the
         "no escape hatch but also no broken UI" path: the agent ideally
         picks a specific action_type, but if it didn't, we don't ship a
         dead step.
      3. For node_type='action' with UNSUPPORTED action_type — reject.
         (We can't safely coerce because the agent had a specific intent;
         silently switching to 'python' would surprise them.)
      4. For if_else / switch nodes: normalize each branch's `condition`
         into the canonical {field, op, value} shape via _normalize_branches.

    Mutates `parsed_nodes` in place; returns None.
    """
    _normalize_branches(parsed_nodes)
    bad: list[str] = []
    valid_actions = sorted(_SUPPORTED_ACTION_TYPES)
    for n in parsed_nodes:
        nt = (n.node_type or "").strip()
        if nt not in _SUPPORTED_NODE_TYPES:
            bad.append(
                f"node {n.id!r} uses node_type={nt!r} which isn't a real type. "
                f"Valid node_types: {sorted(_SUPPORTED_NODE_TYPES)}"
            )
            continue
        if nt in _CONTROL_FLOW_NODE_TYPES:
            continue  # control-flow nodes don't need action_type
        # node_type == 'action' below.
        at = (n.action_type or "").strip()
        if not at:
            # COERCE to python instead of rejecting — preserves the agent's
            # intent (an action node with a label) while making sure the
            # workflow_steps row + canvas both have a valid action_type.
            n.action_type = "python"
            cfg = dict(n.action_config or {})
            cfg.setdefault(
                "code",
                f"# TODO: implement this step ({n.label or n.id})\n"
                "# The agent didn't pick a specific action_type, so this was\n"
                "# auto-coerced to a python stub. Edit this code or change\n"
                "# the action_type via the canvas.\n",
            )
            n.action_config = cfg
        elif at not in _SUPPORTED_ACTION_TYPES:
            bad.append(
                f"node {n.id!r} uses action_type={at!r} which the workflow "
                f"engine has no handler for — it would be silently skipped "
                f"at run time. Use one of the built-in action_types "
                f"({valid_actions}) or fall back to 'python' with custom "
                "code in action_config.code."
            )
    if bad:
        raise ValidationError(
            "Workflow node validation failed:\n  - " + "\n  - ".join(bad)
        )


# Back-compat alias for older call-sites and the test suite's source
# inspection (which greps the handler text for "_validate_action_types").
_validate_action_types = _validate_and_normalize_workflow_nodes


# The canvas drawing builder lives with the rest of the drawing/steps sync in
# app/workflow/flow_graph.py; these names are what create_workflow /
# save_workflow_steps (and older call-sites) use.
from app.workflow.flow_graph import (  # noqa: E402
    RF_TYPE_BY_NODE_TYPE as _RF_TYPE_BY_NODE_TYPE,
    synthesize_flow_graph as _synthesize_flow_graph,
)


async def _redraw_workflow(db: AsyncSession, wf) -> None:
    """Redraw a workflow's canvas after a tool changed its steps directly.

    The builder UI renders only `flow_graph`, and its Save rebuilds every step
    from it — so a step edit that isn't redrawn is reverted the next time
    anyone saves the workflow in the editor. Every tool that edits steps
    without going through save_graph must call this before committing.
    """
    await WorkflowService(db).redraw_flow_graph(wf)


def _table_named(tables: list, table_name: str):
    """The one table a tool's `table_name` argument means, or None.

    Matches `name` OR `display_name`, because the tool specs ask the model for
    the "display name" while a table carries both: `create_table_with_fields`
    returns `{"table_name": "work_orders", "display_name": "Work Orders"}`, and a
    model that then did as it was told — passing "Work Orders" — was answered
    with "not found" for a table it had just made.

    The slug is tried first. Names are unique per org
    (`TableService.create_table` enforces it) but display names are not, so if
    one table's slug collides with another's display name the slug wins, which
    is the identifier the schema snapshot actually reports.
    """
    wanted = (table_name or "").strip().lower()
    return (
        next((t for t in tables if (t.name or "").lower() == wanted), None)
        or next((t for t in tables if (t.display_name or "").lower() == wanted), None)
    )


async def _resolve_table_id_by_name(db: AsyncSession, app_id: str, table_name: str) -> str:
    """Look up a table_id by human-readable name within the app's ORG.

    Org-wide because that is the set this app can actually use — table names are
    unique per org (`TableService.create_table` enforces it), so a name resolves
    to at most one table and there is no tie to break.
    """
    table_repo = TableRepository(db)
    tables = await table_repo.list_accessible_by_app(app_id)
    match = _table_named(tables, table_name)
    if not match:
        raise NotFoundError(f"Table '{table_name}' not found in this organization.")
    return match.id


async def _resolve_view_id_by_name(db: AsyncSession, app_id: str, view_name: str) -> str:
    """Look up a SQL View id by name within the app. Raises NotFoundError."""
    from sqlalchemy import select
    from app.models.view import View

    name = (view_name or "").strip()
    view = (await db.execute(
        select(View).where(View.app_id == app_id, View.name == name)
    )).scalar_one_or_none()
    if not view:
        raise NotFoundError(
            f"View '{view_name}' not found in this app. Create it with "
            "ai_builder.create_view first."
        )
    return view.id


async def _resolve_section_id_by_name(db: AsyncSession, app_id: str, section_name: str) -> str:
    """Look up a section_id by name within the app. Raises NotFoundError."""
    from sqlalchemy import select
    from app.models.report import Section

    name = (section_name or "").strip()
    section = (await db.execute(
        select(Section).where(Section.app_id == app_id, Section.name == name)
    )).scalar_one_or_none()
    if not section:
        raise NotFoundError(
            f"Section '{name}' not found in this app. Create it first via "
            "ai_builder.create_section."
        )
    return section.id


async def _resolve_dashboard_id_by_name(db: AsyncSession, app_id: str, page_name: str) -> str:
    """Look up a page (Dashboard) id by name within the app. Raises NotFoundError."""
    from sqlalchemy import select
    from app.models.report import Dashboard

    name = (page_name or "").strip()
    page = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == name)
    )).scalar_one_or_none()
    if not page:
        raise NotFoundError(
            f"Page '{name}' not found in this app. Create it first via "
            "ai_builder.create_dashboard (or ai_builder.create_record_page)."
        )
    return page.id


async def _resolve_workflow_id_by_name(db: AsyncSession, app_id: str, workflow_name: str) -> str:
    """Look up a Workflow id by name within the app. Raises NotFoundError.

    Names, not ids, for the same reason every other builder key takes one: the
    model has the name from the conversation and would have to invent the id.
    """
    from sqlalchemy import select
    from app.models.workflow import Workflow

    name = (workflow_name or "").strip()
    workflow = (await db.execute(
        select(Workflow).where(Workflow.app_id == app_id, Workflow.name == name)
    )).scalar_one_or_none()
    if not workflow:
        raise NotFoundError(
            f"Workflow '{name}' not found in this app. Create it first via "
            "ai_builder.create_workflow — a button with nothing behind it "
            "would fail on the first click."
        )
    return workflow.id


async def _resolve_agent_id_by_name(db: AsyncSession, app_id: str, agent_name: str) -> str:
    """Look up an Agent id by name within the app. Raises NotFoundError.

    System agents (`app_id IS NULL`) are deliberately NOT reachable here: the
    App Builder is a design-time tool and embedding it in a user's page would
    hand every end user the schema-editing toolset.
    """
    from sqlalchemy import select
    from app.models.agent import Agent

    name = (agent_name or "").strip()
    agents = (await db.execute(
        select(Agent).where(Agent.app_id == app_id)
    )).scalars().all()
    by_lower = {a.name.strip().lower(): a for a in agents}
    found = by_lower.get(name.lower())
    if not found:
        known = sorted(a.name for a in agents)
        raise NotFoundError(
            f"Agent '{name}' not found in this app. "
            + (f"Agents in this app: {known}." if known
               else "This app has no agents yet — call ai_builder.create_agent "
                    "first.")
        )
    return found.id


#: A widget polling faster than this is a mistake, not a requirement — a page
#: left open in ten tabs at `refresh_seconds: 1` is ten requests a second per
#: widget. Anything smaller is raised to the floor rather than rejected, so a
#: model guessing low still produces a working page.
_MIN_REFRESH_SECONDS = 15


async def _normalise_widget_visibility(
    db: AsyncSession, app_id: str, config: dict, *, tool: str,
) -> None:
    """Validate `visible_to_roles` and `refresh_seconds` in place.

    ⚠️ `visible_to_roles` HIDES a widget. It does NOT secure the data behind it
    — the same rows stay readable through the table, a saved view and the API.
    Table/field/row permissions are the boundary. The error text below says so,
    because an author (human or model) who believes otherwise ships a page they
    think is locked down.

    Role NAMES, like every other builder key, validated against the app's real
    roles and rewritten to their stored casing so the renderer's
    case-insensitive match never has to paper over a typo that meant a role
    that doesn't exist.
    """
    from sqlalchemy import select
    from app.models.role import Role

    raw_roles = config.get("visible_to_roles")
    if raw_roles is not None:
        if isinstance(raw_roles, str):
            raw_roles = [raw_roles]
        if not isinstance(raw_roles, list):
            raise ValidationError(
                f"{tool}: `config.visible_to_roles` must be a list of role "
                f"NAMES, not {raw_roles!r}."
            )
        wanted = [str(r).strip() for r in raw_roles if str(r).strip()]
        if not wanted:
            config.pop("visible_to_roles", None)
        else:
            roles = (await db.execute(
                select(Role).where(Role.app_id == app_id)
            )).scalars().all()
            by_lower = {r.name.strip().lower(): r.name for r in roles}
            resolved: list[str] = []
            for name in wanted:
                actual = by_lower.get(name.lower())
                if not actual:
                    raise ValidationError(
                        f"{tool}: `config.visible_to_roles` names role "
                        f"'{name}', which does not exist in this app. Real "
                        f"roles are: {sorted(by_lower.values())}. Note this "
                        "key HIDES the widget from other roles — it does NOT "
                        "secure the data. Use table and field permissions for "
                        "access control."
                    )
                if actual not in resolved:
                    resolved.append(actual)
            config["visible_to_roles"] = resolved

    if "refresh_seconds" in config and config["refresh_seconds"] is not None:
        try:
            seconds = int(config["refresh_seconds"])
        except (TypeError, ValueError):
            seconds = 0
        if seconds <= 0:
            raise ValidationError(
                f"{tool}: `config.refresh_seconds` must be a positive whole "
                f"number of seconds, not {config['refresh_seconds']!r}. Omit "
                "it for a page that doesn't re-poll."
            )
        config["refresh_seconds"] = max(_MIN_REFRESH_SECONDS, seconds)


async def _resolve_data_grid_id_by_name(db: AsyncSession, app_id: str, grid_name: str) -> str:
    """Look up a DataGrid id by name within the app. Raises NotFoundError."""
    from sqlalchemy import select
    from app.models.data_grid import DataGrid

    name = (grid_name or "").strip()
    grid = (await db.execute(
        select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == name)
    )).scalar_one_or_none()
    if not grid:
        raise NotFoundError(
            f"Data grid '{name}' not found in this app. Create it first via "
            "ai_builder.create_data_grid."
        )
    return grid.id


def _build_workflow_trigger_row(
    *,
    workflow_id: str,
    trigger_type: str,
    table_id: str | None,
    cron_expression: str | None,
    trigger_config: dict | None,
    is_active: bool,
    concurrency_policy: str,
    name: str | None,
    tool_label: str,
):
    """Validate trigger fields and build an unsaved WorkflowTrigger ORM row.

    Shared between `create_workflow` (the primary trigger paired with a new
    workflow) and `add_workflow_trigger` (additional triggers on an existing
    workflow). Validation rules mirror the trigger-builder UI:
      • `scheduled` requires `cron_expression`
      • `record_created` / `record_updated` / `record_deleted` require `table_id`
      • `concurrency_policy` must be one of allow / skip / replace
    `tool_label` is folded into error messages so the caller's tool name shows
    up in validation errors instead of a generic 'workflow trigger'.

    The caller is responsible for db.add(...) + flushing/committing; we don't
    touch the session so the helper composes inside savepoints.
    """
    from datetime import datetime as _dt
    from app.models.workflow import WorkflowTrigger
    if trigger_type == "scheduled" and not cron_expression:
        raise ValidationError(
            f"{tool_label}: scheduled triggers require `cron_expression`."
        )
    record_triggers = {"record_created", "record_updated", "record_deleted"}
    if trigger_type in record_triggers and not table_id:
        raise ValidationError(
            f"{tool_label}: trigger_type '{trigger_type}' requires a table."
        )
    if concurrency_policy not in ("allow", "skip", "replace"):
        raise ValidationError(
            f"{tool_label}: `concurrency_policy` must be 'allow', 'skip', or 'replace'."
        )
    now = _dt.utcnow()
    return WorkflowTrigger(
        workflow_id=workflow_id,
        name=name,
        trigger_type=trigger_type,
        table_id=table_id,
        trigger_config=trigger_config or {},
        cron_expression=cron_expression,
        is_active=is_active,
        concurrency_policy=concurrency_policy,
        created_at=now,
        updated_at=now,
    )


def _humanize(slug: str) -> str:
    """Turn a column slug into a sensible default UI label.

    'first_name'    → 'First Name'
    'EmailAddress'  → 'Email Address'
    'order_id'      → 'Order ID'   (acronyms preserved)
    'price_usd'     → 'Price USD'
    'url'           → 'URL'
    Returns an empty string for empty input.
    """
    import re
    s = (slug or "").strip()
    if not s:
        return ""
    # Split camelCase / PascalCase: insert spaces before capitals that follow
    # a lowercase letter or precede a lowercase letter.
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", s)
    parts = re.split(r"[_\-\s]+", s)
    acronyms = {"id", "url", "uuid", "ip", "uri", "api", "sku", "qr",
                "usd", "eur", "gbp", "po", "cc", "vat", "sla", "kpi"}
    out: list[str] = []
    for p in parts:
        if not p:
            continue
        if p.lower() in acronyms:
            out.append(p.upper())
        else:
            out.append(p[:1].upper() + p[1:].lower() if p.isalpha() else p.capitalize())
    return " ".join(out)


async def _resolve_org_id(db: AsyncSession, app_id: str) -> str:
    result = await db.execute(
        text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id}
    )
    row = result.fetchone()
    if not row:
        raise NotFoundError(f"App {app_id} not found")
    return row[0]


# ── Inspection tools (read-only) ───────────────────────────────────────────


@register("ai_builder.inspect_schema")
async def inspect_schema(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Return a complete structured snapshot of the current app's entire schema:
    tables, fields, forms, reports, dashboards, custom pages, sections,
    workflows, saved views, lookups, tools and agents. Use this BEFORE any create_* call so
    you can detect existing resources by name and reach for the matching
    update_* / add_* tool instead of recreating a duplicate. To LIST sections
    or custom pages, read the `sections` / `custom_pages` arrays here; to change
    one, call update_section / update_custom_page with its name.

    Returns:
      {
        "tables":     [{id, name, physical_table_name,
                        fields: [{name, field_type, is_system}]}],
        "relationships": [{id, from_table_id, to_table_id, relationship_type,
                           fk_column_name}],
        "forms":      [{id, name, table_id, tabs: [{id, label}],
                        attachments: [{data_grid_id, relationship_id, tab_index,
                                       label}]}],
        "data_grids": [{id, name, table_id}],
        "reports":    [{id, name, report_type, table_id, config_summary}],
        "dashboards": [{id, name, widget_count, hidden?}],
        "workflows":  [{id, name, trigger_type, is_active}],
        "saved_views":[{id, name, table_id, view_type}],
        "lookups":    [{id, name, lookup_type}],
        "tools":      [{id, name, description, inputs, code_lines, agents?, workflow_steps?}],
        "agents":     [{id, name, description, tools}],
        "counts": {tables, forms, reports, dashboards, workflows, saved_views, lookups, tools, agents},
      }

    A form with a non-empty `attachments` list IS a record page (master-detail):
    its children render as tabs, so they must NOT also get standalone screens.
    Read `relationships` to see which tables can become tabs on which parent
    before calling create_record_page.
    """
    return await _schema_snapshot(db, app_id)


async def _schema_snapshot(db: AsyncSession, app_id: str) -> dict[str, Any]:
    """The app's whole structure in one dict — `inspect_schema`'s docstring
    above documents the shape, since that is where callers meet it.

    Split out so `audit_app` can read the same picture without a second round
    of queries, and so the two can never disagree about what the app contains.
    """
    from sqlalchemy import select
    from app.models.data_grid import DataGrid
    from app.models.form import Form
    from app.models.relationship import TableRelationship
    from app.models.report import Report, Dashboard, Section
    from app.models.saved_view import TableSavedView
    from app.models.workflow import Workflow

    table_repo = TableRepository(db)
    field_repo = FieldRepository(db)

    # Every table in the org, as one flat list sorted by name. There is no
    # owned/shared distinction to report: tables belong to the org, so all of
    # them are equally this app's to read and to alter.
    visible = sorted(
        await table_repo.list_accessible_by_app(app_id), key=lambda t: t.name
    )

    from app.models.lookup import Lookup as _LookupModel
    from app.services.link_service import fill_entries, link_from_row

    table_names = {t.id: t.name for t in visible}
    lookup_names: dict[str, str] = {}

    async def _field_summary(f) -> dict:
        out: dict[str, Any] = {"name": f.name, "field_type": f.field_type, "is_system": f.is_system}
        # Links (user / record / lookup list) and what they fill — the server
        # applies these on every write, so the model must not re-implement
        # them in pages, workflows or rules.
        link = link_from_row(f)
        if link is not None:
            if link.kind == "table":
                out["links_to"] = f"table:{table_names.get(link.target_id, link.target_id)}"
                if link.display_field:
                    out["shows"] = link.display_field
            elif link.kind == "lookup":
                if link.target_id not in lookup_names:
                    lk = await db.get(_LookupModel, link.target_id)
                    lookup_names[link.target_id] = lk.name if lk else link.target_id
                out["links_to"] = f"lookup:{lookup_names[link.target_id]}"
            else:
                out["links_to"] = "user"
            fills = fill_entries(link, f.auto_populate)
            if fills:
                out["fills"] = {e["source_column"]: e["target_field_name"] for e in fills}
        if f.default_value:
            out["default"] = f.default_value
        return out

    tables_summary: list[dict] = []
    for t in visible:
        fields, _ = await field_repo.list_by_table(t.id)
        tables_summary.append({
            "id": t.id,
            "name": t.name,
            "physical_table_name": t.physical_table_name,
            **({"title_column": t.display_field} if getattr(t, "display_field", None) else {}),
            "fields": [await _field_summary(f) for f in fields],
        })

    # Relationships — which tables can become tabs on which parent. Without
    # this Claude can't tell a parent from a child and defaults to one flat
    # screen per table. Every relationship between the org's tables, whichever
    # app drew it — the org DB Designer stamps an edge with the app that granted
    # the edit, which need not be this one.
    visible_ids = [t.id for t in visible]
    relationships = (await db.execute(
        select(TableRelationship).where(TableRelationship.from_table_id.in_(visible_ids))
    )).scalars().all() if visible_ids else []
    relationships_summary = [
        {
            "id": r.id,
            "from_table_id": r.from_table_id,
            "to_table_id": r.to_table_id,
            "relationship_type": r.relationship_type,
            "fk_column_name": r.fk_column_name,
        }
        for r in relationships
    ]

    # Forms — include tabs + grid attachments so Claude can tell a plain form
    # from a record page, and refine an existing record page instead of
    # rebuilding it.
    forms = (await db.execute(
        select(Form).where(Form.app_id == app_id).order_by(Form.created_at)
    )).scalars().all()
    forms_summary = [
        {
            "id": f.id,
            "name": f.name,
            "table_id": f.table_id,
            "tabs": [
                {"id": t.get("id"), "label": t.get("label")}
                for t in (f.steps_config or [])
            ],
            "attachments": [
                {
                    "data_grid_id": a.get("data_grid_id"),
                    "relationship_id": a.get("relationship_id"),
                    "tab_index": a.get("tab_index"),
                    "label": a.get("label"),
                }
                for a in (f.data_grid_attachments or [])
            ],
        }
        for f in forms
    ]

    # DataGrids — the child-tab building blocks; needed so attach_data_grid_to_form
    # can be pointed at an existing grid instead of creating a duplicate.
    data_grids = (await db.execute(
        select(DataGrid).where(DataGrid.app_id == app_id).order_by(DataGrid.created_at)
    )).scalars().all()
    data_grids_summary = [
        {"id": g.id, "name": g.name, "table_id": g.table_id}
        for g in data_grids
    ]

    # Reports — include enough config detail for Claude to recognize duplicates
    reports = (await db.execute(
        select(Report).where(Report.app_id == app_id).order_by(Report.created_at)
    )).scalars().all()
    reports_summary = []
    for r in reports:
        cfg = r.config or {}
        config_summary = {}
        for k in ("chart_type", "group_by", "lat_field", "lng_field", "x_key", "y_keys"):
            if k in cfg:
                config_summary[k] = cfg[k]
        reports_summary.append({
            "id": r.id,
            "name": r.name,
            "report_type": r.report_type,
            "table_id": r.table_id,
            "config_summary": config_summary,
        })

    # Dashboards — widget count from layout, so Claude knows if it's empty
    dashboards = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id).order_by(Dashboard.created_at)
    )).scalars().all()
    dashboards_summary = []
    for d in dashboards:
        widget_count = 0
        for tab in ((d.layout or {}).get("tabs") or []):
            for row in (tab.get("rows") or []):
                for cell in (row.get("cells") or []):
                    if cell.get("widget"):
                        widget_count += 1
        entry: dict[str, Any] = {
            "id": d.id,
            "name": d.name,
            "widget_count": widget_count,
        }
        # Only when set — the agent needs to know which pages are reachable
        # from the portal's nav and which only through a button or drill-down.
        if (d.layout or {}).get("hidden") is True:
            entry["hidden"] = True
        dashboards_summary.append(entry)

    # Sections — reusable AI-built UI blocks. `has_content` lets Claude tell a
    # generated section from an empty stub so it can update the right one.
    sections = (await db.execute(
        select(Section).where(Section.app_id == app_id).order_by(Section.created_at)
    )).scalars().all()
    sections_summary = [
        {"id": s.id, "name": s.name, "has_content": bool((s.content or {}).get("html"))}
        for s in sections
    ]

    # Custom (AI-built) pages — surfaced separately from standard pages so Claude
    # knows which dashboards are custom HTML/CSS/JS it can refine via update.
    custom_pages_summary = []
    for d in dashboards:
        if getattr(d, "page_kind", "standard") != "custom":
            continue
        page: dict[str, Any] = {"id": d.id, "name": d.name}
        source = (d.custom_content or {}).get("source") or {}
        if source.get("kind") == "html_import":
            # Built from an attached HTML app — styled by its own CSS, not the
            # app theme, until asked to adopt it (see the import rules).
            page["imported_from"] = source.get("file")
        custom_pages_summary.append(page)

    # Workflows
    workflows = (await db.execute(
        select(Workflow).where(Workflow.app_id == app_id).order_by(Workflow.created_at)
    )).scalars().all()
    workflows_summary = [
        {
            "id": w.id,
            "name": w.name,
            "trigger_type": w.trigger_type,
            "is_active": w.is_active,
            "table_id": w.table_id,
        }
        for w in workflows
    ]

    # Saved views — group by table for readability
    saved_views = (await db.execute(
        select(TableSavedView).where(TableSavedView.app_id == app_id)
    )).scalars().all()
    saved_views_summary = [
        {
            "id": sv.id,
            "name": sv.name,
            "table_id": sv.table_id,
            "view_type": (sv.config or {}).get("view_type", "grid"),
        }
        for sv in saved_views
    ]

    # Lookups
    from app.repositories.lookup_repo import LookupRepository
    # Org-wide, like tables: every list in the org is usable from this app.
    lookups = await LookupRepository(db).list_for_app(app_id)
    lookups_summary = [
        {"id": lk.id, "name": lk.name, "lookup_type": lk.lookup_type,
         **({"shared_from_another_app": True} if lk.app_id != app_id else {})}
        for lk in lookups
    ]

    # Tools and agents. Without them here the builder could not see a tool it
    # had made, so asked to fix one it wrote a second beside it. Code is left
    # out (it can be long) — get_tool reads one in full.
    tools_summary, agents_summary = await _tools_and_agents(db, app_id)

    # HTML apps attached in recent turns. The attachment itself is gone after
    # the turn it came in, so this is how a later turn (or a new chat) finds it.
    from app.services import html_app_import
    html_imports = await html_app_import.recent_imports(db, app_id=app_id)

    return {
        "tables": tables_summary,
        "relationships": relationships_summary,
        "forms": forms_summary,
        "data_grids": data_grids_summary,
        "reports": reports_summary,
        "dashboards": dashboards_summary,
        "custom_pages": custom_pages_summary,
        "sections": sections_summary,
        "workflows": workflows_summary,
        "saved_views": saved_views_summary,
        "lookups": lookups_summary,
        "tools": tools_summary,
        "agents": agents_summary,
        **({"html_imports": html_imports} if html_imports else {}),
        "counts": {
            "tables": len(tables_summary),
            "relationships": len(relationships_summary),
            "forms": len(forms_summary),
            "data_grids": len(data_grids_summary),
            "reports": len(reports_summary),
            "dashboards": len(dashboards_summary),
            "custom_pages": len(custom_pages_summary),
            "sections": len(sections_summary),
            "workflows": len(workflows_summary),
            "saved_views": len(saved_views_summary),
            "lookups": len(lookups_summary),
            "tools": len(tools_summary),
            "agents": len(agents_summary),
        },
    }


async def _tools_and_agents(db: AsyncSession, app_id: str) -> tuple[list[dict], list[dict]]:
    """This app's own tools — what each takes, which agents carry it, which
    workflow steps call it — and its agents with their tools."""
    from sqlalchemy import select
    from app.models.agent import Agent
    from app.models.agent_tool import AgentTool
    from app.models.tool import Tool
    from app.models.workflow import Workflow, WorkflowStep

    tools = (await db.execute(
        select(Tool).where(Tool.app_id == app_id, Tool.is_system.is_(False)).order_by(Tool.name)
    )).scalars().all()
    agents = (await db.execute(
        select(Agent).where(Agent.app_id == app_id, Agent.is_system.is_(False)).order_by(Agent.name)
    )).scalars().all()
    links = (await db.execute(
        select(AgentTool.agent_id, AgentTool.tool_id)
        .where(AgentTool.agent_id.in_([a.id for a in agents] or [""]))
    )).all()
    steps = (await db.execute(
        select(Workflow.name, WorkflowStep.label, WorkflowStep.action_config)
        .join(WorkflowStep, WorkflowStep.workflow_id == Workflow.id)
        .where(Workflow.app_id == app_id)
    )).all()

    tool_name = {t.id: t.name for t in tools}
    agent_name = {a.id: a.name for a in agents}
    agents_of: dict[str, list[str]] = {}
    tools_of: dict[str, list[str]] = {}
    for agent_id, tool_id in links:
        if tool_id in tool_name:
            agents_of.setdefault(tool_id, []).append(agent_name[agent_id])
        tools_of.setdefault(agent_id, []).append(tool_name.get(tool_id, tool_id))
    steps_of: dict[str, list[str]] = {}
    for wf, label, cfg in steps:
        tid = (cfg or {}).get("tool_id") if isinstance(cfg, dict) else None
        if tid in tool_name:
            steps_of.setdefault(tid, []).append(f"{wf} › {label or 'step'}")

    tools_summary = [
        {
            "id": t.id,
            "name": t.name,
            "description": (t.description or "")[:300],
            "inputs": sorted(((t.input_schema or {}).get("properties") or {}).keys()),
            "code_lines": len((t.code or "").splitlines()),
            **({"agents": sorted(agents_of[t.id])} if t.id in agents_of else {}),
            **({"workflow_steps": sorted(steps_of[t.id])} if t.id in steps_of else {}),
        }
        for t in tools
    ]
    agents_summary = [
        {
            "id": a.id,
            "name": a.name,
            "description": (a.description or "")[:200],
            "tools": sorted(tools_of.get(a.id, [])),
        }
        for a in agents
    ]
    return tools_summary, agents_summary


@register("ai_builder.get_tool")
async def get_tool(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Read one of this app's tools in full — its code, input_schema and where
    it is used — before changing it with update_tool.

    input_data:
      name – required, the tool's name (case-insensitive)
    """
    tool = await _user_tool_by_name(db, app_id, (input_data.get("name") or "").strip())
    tools_summary, _ = await _tools_and_agents(db, app_id)
    usage = next((t for t in tools_summary if t["id"] == tool.id), {})
    return {
        "tool_id": tool.id,
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
        "code": tool.code,
        "agents": usage.get("agents", []),
        "workflow_steps": usage.get("workflow_steps", []),
    }


@register("ai_builder.list_tables")
async def list_tables(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    # One list. Tables are org assets with no owning app, so the former
    # owned/shared split no longer describes anything real — and reporting it
    # made the model treat half the org's tables as off-limits to change.
    visible = await TableRepository(db).list_accessible_by_app(app_id)
    return {
        "tables": sorted(
            ({"id": t.id, "name": t.name} for t in visible),
            key=lambda t: t["name"],
        ),
    }


@register("ai_builder.get_table_fields")
async def get_table_fields(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    table_name = input_data.get("table_name") or ""
    if not table_name:
        raise ValidationError("get_table_fields requires `table_name`.")

    table_repo = TableRepository(db)
    # Search the whole org. No tie-break needed: table names are unique per org
    # (TableService.create_table raises ConflictError on a duplicate), so a name
    # resolves to at most one table.
    visible = await table_repo.list_accessible_by_app(app_id)
    match = _table_named(visible, table_name)
    if not match:
        raise NotFoundError(f"Table '{table_name}' not found in this organization.")

    field_repo = FieldRepository(db)
    fields, _ = await field_repo.list_by_table(match.id)
    by_column, formula_rules = await _formula_sources(db, app_id, match.id, fields)
    out_fields = []
    for f in fields:
        entry = {
            "id": f.id,
            "name": f.name,
            "field_type": f.field_type,
            "is_required": f.is_required,
            "is_unique": f.is_unique,
            "is_system": f.is_system,
            "formula": f.formula,
        }
        sources = by_column.get(f.name)
        if sources:
            entry["computed_by"] = sources[0]
            if len(sources) > 1:
                entry["overridden_sources"] = sources[1:]
        out_fields.append(entry)
    result: dict[str, Any] = {
        "table_id": match.id,
        "table_name": match.name,
        "fields": out_fields,
    }
    if formula_rules:
        result["formula_rules"] = formula_rules
    if by_column:
        result["formula_precedence"] = _FORMULA_PRECEDENCE
    return result


_FORMULA_PRECEDENCE = (
    "A column's value comes from ONE source; the highest wins and the rest are "
    "ignored: 4 view-backed formula rule (grid_column binding) > 3 formula rule "
    "field assignment (formula_set_json) > 2 formula rule single expression bound "
    "to that grid column > 1 the column's own formula. The column's own formula "
    "applies in EVERY app that uses the table; formula rules apply only in the "
    "app that made them. Values are computed when records are read through "
    "KBase, never stored."
)


async def _formula_sources(
    db: AsyncSession, app_id: str, table_id: str, fields: list,
) -> tuple[dict[str, list[dict]], list[dict]]:
    """Every source that computes a column of `table_id`, highest priority first,
    plus each formula rule touching the table with whether (and where) it applies.

    Mirrors `RecordService._get_formula_fields` / `_get_view_formula_columns`, so
    what the App Builder is told is what the engine will do.
    """
    names = [f.name for f in fields]
    id_to_name = {f.id: f.name for f in fields}
    keys = names + list(id_to_name)
    rows = (await db.execute(
        text(
            "SELECT r.id, r.name, r.app_id, r.table_id, r.formula_expression, "
            "       r.formula_set_json, r.view_id, rb.scope, rb.scope_id, rb.disabled "
            "FROM rules r LEFT JOIN rule_bindings rb ON rb.rule_id = r.id "
            "WHERE r.kind = 'formula' AND ("
            "  r.table_id = :tid "
            "  OR (r.table_id IS NULL AND ("
            "       (rb.scope = 'table' AND rb.scope_id = :tid) "
            "       OR (rb.scope = 'grid_column' AND rb.scope_id = ANY(:keys)))))"
        ),
        {"tid": table_id, "keys": keys or [""]},
    )).fetchall()

    rules: dict[str, dict] = {}
    for r in rows:
        rule = rules.setdefault(r.id, {
            "name": r.name, "app_id": r.app_id, "table_id": r.table_id,
            "expression": (r.formula_expression or "").strip(),
            "assignments": r.formula_set_json if isinstance(r.formula_set_json, list) else [],
            "view_id": r.view_id, "bindings": [],
        })
        if r.scope:
            rule["bindings"].append((r.scope, r.scope_id, bool(r.disabled)))

    by_column: dict[str, list[tuple[int, dict]]] = {}

    def add(col: str, prio: int, src: dict) -> None:
        by_column.setdefault(col, []).append((prio, src))

    for f in fields:
        if f.field_type == "formula" and f.formula:
            add(f.name, 1, {"source": "column formula", "expression": f.formula})

    report: list[dict] = []
    for rule in rules.values():
        # Formula rules apply only in the app that made them; the column's own
        # formula is the table-wide definition (see RecordService).
        scoped_here = rule["table_id"] in (None, table_id) and rule["app_id"] == app_id
        grid_cols = [
            id_to_name.get(sid, sid) for scope, sid, _dis in rule["bindings"]
            if scope == "grid_column" and (sid in id_to_name or sid in names)
        ]
        table_bound = any(scope == "table" and sid == table_id for scope, sid, _ in rule["bindings"])
        applies: list[str] = []
        label = {"rule": rule["name"]}
        if rule["app_id"] != app_id:
            label["from_another_app"] = True
        if scoped_here and rule["view_id"]:
            live = [
                id_to_name.get(sid, sid) for scope, sid, dis in rule["bindings"]
                if scope == "grid_column" and not dis and (sid in id_to_name or sid in names)
            ]
            for col in live:
                add(col, 4, {"source": "view-backed formula rule", **label})
                applies.append(col)
        if scoped_here and rule["assignments"] and rule["bindings"] and (
            rule["table_id"] == table_id or table_bound or grid_cols
        ):
            for a in rule["assignments"]:
                col = str((a or {}).get("field") or "").strip()
                expr = str((a or {}).get("expression") or "").strip()
                if col and expr:
                    add(col, 3, {"source": "formula rule (field assignment)", "expression": expr, **label})
                    applies.append(col)
        if scoped_here and rule["expression"]:
            for col in grid_cols:
                add(col, 2, {"source": "formula rule (single expression, grid column)", "expression": rule["expression"], **label})
                applies.append(col)
        entry = {"name": rule["name"], "expression": rule["expression"] or None,
                 "assignments": rule["assignments"] or None,
                 "view_backed": bool(rule["view_id"]),
                 "bindings": [{"scope": sc, "target": id_to_name.get(sid, sid), "disabled": dis}
                              for sc, sid, dis in rule["bindings"]]}
        if rule["app_id"] != app_id:
            entry["from_another_app"] = True
        if applies:
            entry["computes"] = sorted(set(applies))
        else:
            entry["computes"] = []
            entry["not_applied_because"] = (
                "it belongs to another app — formula rules apply only in the app that made them"
                if rule["app_id"] != app_id
                else "it is not bound anywhere" if not rule["bindings"]
                else "nothing it computes matches its bindings (a single expression needs a grid-column binding; "
                     "field assignments need a binding to this table or its columns)"
            )
        report.append(entry)

    ordered = {
        col: [src for _p, src in sorted(srcs, key=lambda x: -x[0])]
        for col, srcs in by_column.items()
    }
    return ordered, report


# ── Creation tools (mutations) ─────────────────────────────────────────────


# Standard table-column types — the Postgres-backed types a real column can be
# (mirrors the frontend TABLE_FIELD_TYPES). Presentation / computed types
# (currency formatting, single-select, email, user picker, relation, lookup,
# formula, …) are NOT column types — they're layered on at the form / grid
# (override) level, not stored as the column's type.
_STANDARD_COLUMN_TYPES = {
    "text", "uuid", "number", "bigint", "smallint", "decimal", "real",
    "double_precision", "date", "datetime", "timestamptz", "time", "interval",
    "boolean", "json", "jsonb", "inet", "cidr", "macaddr", "sequence",
}

# Legacy / presentation field types the model might still ask for, mapped to
# the standard Postgres column type that actually stores their data. Keeps
# AI-built tables on standard columns; the original presentation intent
# (currency display, user picker, relation, …) is reapplied in the datagrid /
# form. Relationships are created via ai_builder.create_relationship, not as a
# raw column, so a stray `relation` column degrades to plain text.
_LEGACY_COLUMN_TYPE_MAP = {
    "currency": "decimal",
    "select": "text",
    "multi_select": "text",
    "textarea": "text",
    "rich_text": "text",
    "email": "text",
    "url": "text",
    "phone": "text",
    "lookup": "text",
    "formula": "text",
    "relation": "text",
}

# Presentation types that ARE kept as the field's type (not normalized to text)
# because the UI keys off them to render their widget. They're still backed by a
# TEXT/VARCHAR column (see provisioning_service.FIELD_TYPE_MAP); `file`/`svg`
# also carry a per-column `attachment_storage` mode (embedded vs Azure Blob).
# `user` stays a user column so the picker renders and the server can resolve
# "default to logged-in user" + name/email auto-fill (see set_user_field).
_PRESERVED_PRESENTATION_TYPES = {"file", "svg", "user"}


def _fill_kwargs(spec: dict) -> dict:
    """`default_value` / `auto_populate` from a builder field spec, shaped for
    FieldCreate/FieldUpdate. Accepts auto_populate as a list of
    {source_column, target_field_name, source?} or a {source: target} map."""
    from app.schemas.field import AutoPopulateRule

    out: dict = {}
    if spec.get("default_value") not in (None, ""):
        out["default_value"] = str(spec["default_value"])
    raw = spec.get("auto_populate")
    if isinstance(raw, dict):
        raw = [{"source_column": k, "target_field_name": v} for k, v in raw.items()]
    if isinstance(raw, list) and raw:
        out["auto_populate"] = [AutoPopulateRule(**r) for r in raw if isinstance(r, dict)]
    return out


def _normalize_column_type(field_type: str | None) -> str:
    """Coerce an AI-supplied field_type to the type Pike stores. Standard
    Postgres types and the preserved presentation types (file/svg) pass through
    unchanged; other legacy / presentation types map to their storage type;
    anything unrecognized falls back to text."""
    t = (field_type or "text").strip().lower()
    if t in _STANDARD_COLUMN_TYPES or t in _PRESERVED_PRESENTATION_TYPES:
        return t
    return _LEGACY_COLUMN_TYPE_MAP.get(t, "text")


import re as _re_fk

# Matches a uuid4-style record id, so FK seed values that are already ids are
# left alone and only human labels get resolved.
_UUID_RE = _re_fk.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _singularize_slug(slug: str) -> str:
    """Best-effort singular of a table slug for FK column names, so a relation
    to `categories` yields `category_id` (not `categories_id`). Handles common
    English plurals; irregulars fall through unchanged."""
    s = slug
    if len(s) > 3 and s.endswith("ies"):
        return s[:-3] + "y"            # categories -> category, companies -> company
    if s.endswith(("ses", "xes", "zes", "ches", "shes")):
        return s[:-2]                  # addresses -> address, boxes -> box
    # Strip a plural 's', but not when it's part of a singular ending like
    # ss/us/is (address, status, analysis) — those are already singular.
    if s.endswith("s") and not s.endswith(("ss", "us", "is")):
        return s[:-1]                  # products -> product, videos -> video
    return s


async def _build_fk_label_index(db: AsyncSession, parent_table_id: str) -> dict[str, str]:
    """Map {display_value_lower: record_id} for a parent table, used to resolve
    human FK seed values to real ids. Picks a name/title-ish display column,
    else the first non-system text-ish field."""
    from sqlalchemy import select as _select, text as _text
    from app.models.field import Field as _F
    from app.models.table import Table as _T

    parent = await db.get(_T, parent_table_id)
    if not parent:
        return {}
    fields = (await db.execute(
        _select(_F.name, _F.field_type, _F.is_system, _F.is_primary_key)
        .where(_F.table_id == parent_table_id)
        .order_by(_F.display_order)
    )).all()
    preferred = {"name", "title", "label"}
    label_col = next((f.name for f in fields if f.name.lower() in preferred and not f.is_system), None)
    if not label_col:
        label_col = next(
            (f.name for f in fields
             if not f.is_system and not f.is_primary_key
             and f.field_type in ("text", "uuid", "select", "email", "url", "phone", "rich_text")),
            None,
        )
    if not label_col:
        return {}
    try:
        rows = (await db.execute(
            _text(f'SELECT id, "{label_col}" AS lbl FROM {parent.physical_table_name} LIMIT 2000')
        )).all()
    except Exception:
        return {}
    index: dict[str, str] = {}
    for rid, lbl in rows:
        if lbl is None:
            continue
        key = str(lbl).strip().lower()
        if key and key not in index:
            index[key] = rid
    return index


async def _resolve_fk_values(db: AsyncSession, table_id: str, records: list[dict]) -> None:
    """In-place: resolve foreign-key column values in seed records. For each FK
    column on `table_id` (a Field carrying related_table_id), a value that is
    not already a record id (uuid) is treated as a human label and looked up in
    the parent table → replaced with the parent's id. Lets the AI seed
    `{"category_id": "Electronics"}` and get a real link. Values that don't
    resolve are left as-is (the FK constraint then surfaces a clear error)."""
    from sqlalchemy import select as _select
    from app.models.field import Field as _F

    fk_rows = (await db.execute(
        _select(_F.name, _F.related_table_id).where(
            _F.table_id == table_id, _F.related_table_id.isnot(None)
        )
    )).all()
    fk_map = {name: rtid for name, rtid in fk_rows if rtid}
    if not fk_map:
        return

    label_index: dict[str, dict[str, str]] = {}
    for rtid in set(fk_map.values()):
        label_index[rtid] = await _build_fk_label_index(db, rtid)

    for row in records:
        if not isinstance(row, dict):
            continue
        for col, rtid in fk_map.items():
            if col not in row:
                continue
            val = row[col]
            if val is None or (isinstance(val, str) and not val.strip()):
                continue
            sval = str(val).strip()
            if _UUID_RE.match(sval):
                continue  # already a record id
            hit = label_index.get(rtid, {}).get(sval.lower())
            if hit:
                row[col] = hit


@register("ai_builder.create_table_with_fields")
async def create_table_with_fields(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a new table in the current app and add fields to it in one shot.

    Display name + per-field labels are populated even when not passed —
    `display_name` defaults to `name`, and each field's `label` defaults to a
    Title-Cased version of its slug ('first_name' → 'First Name', 'order_id'
    → 'Order ID'). The agent should still pass explicit `display_name` /
    `label` when it has a more descriptive form in mind.

    input_data:
      name           – required, technical / slug-ish table name
      display_name   – optional human-readable table name (defaults to `name`)
      description    – optional
      fields         – list of {name, field_type, label?, is_required?,
                       is_unique?, ...}
    """
    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("create_table_with_fields requires `name`.")

    org_id = await _resolve_org_id(db, app_id)

    if not input_data.get("force_duplicate"):
        from app.models.table import Table as _Table
        # Org-scoped, matching the uniqueness TableService actually enforces: a
        # sibling app's table of the same name is the SAME table to this app, so
        # scoping the check per-app would have offered to create a duplicate the
        # create itself then rejects.
        warning = await _check_duplicate_name(
            db, _Table, name,
            kind="table",
            update_hint=(
                "use ai_builder.add_field / update_field / delete_field to "
                "evolve the existing schema (there is no update_table tool)"
            ),
            org_id=org_id,
        )
        if warning:
            return warning

    display_name = (input_data.get("display_name") or "").strip() or name
    description = input_data.get("description") or None
    fields_in: list[dict] = input_data.get("fields") or []

    table_service = TableService(db, acting_app_id=app_id)
    table = await table_service.create_table(
        app_id=app_id,
        org_id=org_id,
        data=TableCreate(name=name, display_name=display_name, description=description),
        actor_id=actor_id or "system",
    )

    field_service = FieldService(db, acting_app_id=app_id)
    created_fields: list[dict] = []
    # auto_populate targets may be columns declared later in the list, so the
    # maps are applied once every column exists.
    pending_fill: list[tuple[str, dict, dict]] = []
    for idx, f in enumerate(fields_in):
        fname = (f.get("name") or "").strip()
        # Standard Postgres column types only — map legacy/presentation types
        # (email, phone, select, user, relation, …) to their storage type.
        ftype = _normalize_column_type(f.get("field_type") or f.get("type"))
        if not fname:
            continue
        flabel = (f.get("label") or "").strip() or _humanize(fname)
        fill = _fill_kwargs(f)
        try:
            field = await field_service.create_field(
                table_id=table.id,
                data=FieldCreate(
                    name=fname,
                    label=flabel,
                    field_type=ftype,
                    is_required=bool(f.get("is_required", False)),
                    is_unique=bool(f.get("is_unique", False)),
                    is_indexed=bool(f.get("is_indexed", False)),
                    display_order=idx,
                    default_value=fill.get("default_value"),
                    # file/svg fields may opt into Azure Blob storage; otherwise
                    # embedded in the DB. Ignored for non-attachment types.
                    attachment_storage=(f.get("attachment_storage") if ftype in ("file", "svg") else None),
                ),
                actor_id=actor_id or "system",
            )
            created_fields.append({
                "name": field.name, "label": field.label,
                "field_type": field.field_type, "id": field.id,
            })
            if fill.get("auto_populate"):
                pending_fill.append((field.id, fill, created_fields[-1]))
        except PikeException as exc:
            # Surface field-level failures to Claude without aborting the whole
            # table — Claude can retry the individual field on a follow-up turn.
            created_fields.append({"name": fname, "field_type": ftype, "error": f"{exc.code}: {exc.message}"})

    for field_id, fill, entry in pending_fill:
        try:
            await field_service.update_field(
                field_id, FieldUpdate(auto_populate=fill["auto_populate"]),
                actor_id=actor_id or "system",
            )
        except PikeException as exc:
            entry["auto_populate_error"] = f"{exc.code}: {exc.message}"

    # Before returning, not after: the moment this result reaches the model it
    # is reported to the user as done, and the very next tool call can roll the
    # session back.
    await _commit_schema(db)
    return {
        "table_id": table.id,
        "table_name": table.name,
        "display_name": table.display_name,
        "physical_table_name": table.physical_table_name,
        "fields": created_fields,
    }


@register("ai_builder.add_field")
async def add_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Add a single field to an existing table. The new column's `label`
    (the human-readable form shown in forms / reports / kanban cards) is
    auto-derived from the slug ('first_name' → 'First Name') when not
    supplied — pass an explicit `label` when you have a clearer wording.

    input_data:
      table_name     – required (display name)
      name           – required, new column slug
      field_type     – required, a standard Postgres column type, e.g.
                       text|number|decimal|date|datetime|boolean|uuid|json.
                       Presentation types (email, phone, select, user,
                       relation, …) are NOT column types — they're applied at
                       the form / grid layer; passing one stores the standard
                       backing type (text, etc.).
      label          – optional human-readable column label
      is_required    – optional bool
      is_unique      – optional bool
      formula        – with field_type='formula': a computed column, e.g.
                       "ROUND({quantity} * {unit_cost}, 2)". It is the table's
                       own definition and applies in EVERY app using the table.
      result_format  – formula columns: number | currency | percent | date |
                       datetime (empty = text)
    """
    table_name = (input_data.get("table_name") or "").strip()
    fname = (input_data.get("name") or "").strip()
    raw_ftype = (input_data.get("field_type") or "").strip()
    if not table_name or not fname or not raw_ftype:
        raise ValidationError("add_field requires `table_name`, `name`, and `field_type`.")
    # A computed column is a real column type when it carries its formula —
    # the table-wide value every app shares (formula rules are per app).
    is_formula_column = raw_ftype.lower() == "formula"
    if is_formula_column and not str(input_data.get("formula") or "").strip():
        raise ValidationError(
            "add_field: field_type='formula' needs `formula`, e.g. "
            "'ROUND({quantity} * {unit_cost}, 2)'."
        )
    # Standard Postgres column types only — normalize legacy/presentation types.
    ftype = "formula" if is_formula_column else _normalize_column_type(raw_ftype)

    table_repo = TableRepository(db)
    # Org-wide. This used to look only at tables the app "owned", so adding a
    # field to a table a sibling app had created failed with "not found" even
    # though both apps read and write it.
    visible = await table_repo.list_accessible_by_app(app_id)
    match = _table_named(visible, table_name)
    if not match:
        raise NotFoundError(f"Table '{table_name}' not found in this organization.")

    if not input_data.get("force_duplicate"):
        from app.models.field import Field as _Field
        warning = await _check_duplicate_name(
            db, _Field, fname,
            kind="field",
            update_hint="use ai_builder.update_field with the existing field_id (or delete_field first)",
            table_id=match.id,
        )
        if warning:
            return warning

    flabel = (input_data.get("label") or "").strip() or _humanize(fname)
    field_service = FieldService(db, acting_app_id=app_id)
    field = await field_service.create_field(
        table_id=match.id,
        data=FieldCreate(
            name=fname,
            label=flabel,
            field_type=ftype,
            is_required=bool(input_data.get("is_required", False)),
            is_unique=bool(input_data.get("is_unique", False)),
            is_indexed=bool(input_data.get("is_indexed", False)),
            formula=input_data.get("formula") if is_formula_column else None,
            result_format=(input_data.get("result_format") or None) if is_formula_column else None,
            # file/svg fields may opt into Azure Blob storage (else embedded).
            attachment_storage=(input_data.get("attachment_storage") if ftype in ("file", "svg") else None),
            **_fill_kwargs(input_data),
        ),
        actor_id=actor_id or "system",
    )
    await _commit_schema(db)
    return {
        "table_id": match.id,
        "table_name": match.name,
        "field_id": field.id,
        "field_name": field.name,
        "label": field.label,
        "field_type": field.field_type,
    }


# ── Form / Report / Dashboard / Workflow / Lookup creation ─────────────────


@register("ai_builder.create_form")
async def create_form(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a form for an existing table — and ATTACH FIELDS so the form
    renders something. A form row without FormField rows is an empty page;
    by default we auto-attach every non-system column from the source table.

    input_data:
      table_name   – required (display name of the backing table)
      name         – required (form display name)
      description  – optional
      is_public    – optional bool (publicly submittable without login)
      fields       – optional list of explicit form fields:
                     [{"field_name": "email", "is_required": true, "label": "Email"}, ...]
                     Order in the list becomes display_order. When omitted,
                     ALL non-system fields on the table are attached in their
                     natural display order.
    """
    table_name = (input_data.get("table_name") or "").strip()
    name = (input_data.get("name") or "").strip()
    if not table_name or not name:
        raise ValidationError("create_form requires `table_name` and `name`.")

    if not input_data.get("force_duplicate"):
        from app.models.form import Form as _Form
        warning = await _check_duplicate_name(
            db, _Form, name,
            kind="form",
            update_hint="use ai_builder.update_form_layout (and add/remove form fields there)",
            app_id=app_id,
        )
        if warning:
            return warning

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    form_service = FormService(db)
    form = await form_service.create_form(
        app_id=app_id,
        data=FormCreate(
            table_id=table_id,
            name=name,
            description=input_data.get("description") or None,
            is_public=bool(input_data.get("is_public", False)),
        ),
        actor_id=actor_id,
    )

    # Attach fields. Without FormField rows the form page renders blank.
    field_repo = FieldRepository(db)
    table_fields, _ = await field_repo.list_by_table(table_id)
    field_by_name = {f.name.lower(): f for f in table_fields}
    explicit_fields = input_data.get("fields")

    attached: list[dict] = []
    if isinstance(explicit_fields, list) and explicit_fields:
        for idx, item in enumerate(explicit_fields):
            fname = str(item.get("field_name") or item.get("name") or "").strip()
            if not fname:
                continue
            target = field_by_name.get(fname.lower())
            if not target:
                attached.append({"field_name": fname, "error": "field not found on table"})
                continue
            ff = await form_service.add_form_field(
                form_id=form.id,
                data=FormFieldCreate(
                    field_id=target.id,
                    display_order=idx,
                    is_required=bool(item.get("is_required", target.is_required)),
                    label=item.get("label") or None,
                ),
            )
            attached.append({"field_id": ff.field_id, "field_name": target.name})
    else:
        # Default: attach every non-system field in table-defined order.
        for idx, tf in enumerate(table_fields):
            if tf.is_system:
                continue
            ff = await form_service.add_form_field(
                form_id=form.id,
                data=FormFieldCreate(
                    field_id=tf.id,
                    display_order=idx,
                    is_required=bool(tf.is_required),
                ),
            )
            attached.append({"field_id": ff.field_id, "field_name": tf.name})

    return {
        "form_id": form.id,
        "form_name": form.name,
        "table_id": form.table_id,
        "is_public": form.is_public,
        "fields": attached,
    }


_REPORT_TYPES = {"table", "summary", "chart", "map", "kanban", "schedule", "timesheet"}
#: Every shape `ChartRenderer` knows — kept in step with `ChartType` in
#: `frontend/src/types/report.ts`. It used to list four shapes, so a saved
#: chart Report could not be a donut or a funnel even though the renderer has
#: always drawn them.
_CHART_TYPES = {
    "bar", "bar_horizontal", "line", "area", "pie", "donut", "radar",
    "funnel", "gauge",
}


@register("ai_builder.create_report")
async def create_report(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a report — covers tables, charts, and maps.

    The platform's `report_type` enum is one of:
      table | summary | chart | map | kanban | schedule | timesheet
    Chart sub-shapes (bar / line / pie / area) live INSIDE config.chart_type —
    NOT in report_type. For example, a bar chart is `report_type='chart'`
    with `config={"chart_type": "bar", "group_by": "stage"}`.

    input_data:
      name         – required
      report_type  – required, one of the canonical values above
      chart_type   – required when report_type=='chart'. One of bar|line|pie|area.
                     Folded into config.chart_type automatically.
      table_name   – optional (resolved to table_id internally)
      config       – optional dict of report-type-specific config
                     (group_by, filters, columns, x_key, y_keys, etc).
    """
    name = (input_data.get("name") or "").strip()
    report_type = (input_data.get("report_type") or "").strip()
    if not name or not report_type:
        raise ValidationError("create_report requires `name` and `report_type`.")

    if not input_data.get("force_duplicate"):
        from app.models.report import Report as _Report
        warning = await _check_duplicate_name(
            db, _Report, name,
            kind="report",
            update_hint="use ai_builder.update_report with the existing report_id",
            app_id=app_id,
        )
        if warning:
            return warning

    if report_type not in _REPORT_TYPES:
        raise ValidationError(
            f"create_report: `report_type` must be one of {sorted(_REPORT_TYPES)}. "
            "Chart sub-shapes (bar / line / pie / area) go in `chart_type` (folded "
            "into config.chart_type), not in report_type."
        )

    # Build config, folding `chart_type` into it for chart reports.
    config: dict = dict(input_data.get("config") or {})
    chart_type = (input_data.get("chart_type") or "").strip()
    if report_type == "chart":
        if not chart_type:
            # If the caller forgot to pass chart_type, derive it from config or default to 'bar'.
            chart_type = str(config.get("chart_type") or "bar").strip()
        if chart_type not in _CHART_TYPES:
            raise ValidationError(
                f"create_report: chart `chart_type` must be one of {sorted(_CHART_TYPES)}."
            )
        config["chart_type"] = chart_type
        # A chart needs (a) a source table to query and (b) a column to bucket
        # records by. The frontend renderer reads `config.group_by` exclusively
        # for chart rendering — x_key/y_keys are NOT consumed by the chart view,
        # so requiring group_by here is what actually prevents blank charts.
        group_by = str(config.get("group_by") or "").strip()
        if not group_by:
            raise ValidationError(
                "create_report: chart reports require `config.group_by` — the column to "
                "bucket records by. Example: "
                f"config={{'group_by': 'stage'}} for a {chart_type} chart of records "
                "grouped by the `stage` column. (x_key/y_keys are not consumed by the "
                "chart renderer, so they don't fix this.)"
            )
        config["group_by"] = group_by  # normalize
    elif chart_type:
        # chart_type passed for a non-chart report — ignore silently rather than error.
        pass
    # Maps need lat/lng pointers, otherwise the page is empty.
    if report_type == "map" and not (config.get("lat_field") and config.get("lng_field")):
        raise ValidationError(
            "create_report: map reports require `config.lat_field` and `config.lng_field` "
            "(column names holding latitude / longitude). Without them the map has nothing to plot."
        )

    table_id: str | None = None
    table_name = (input_data.get("table_name") or "").strip()
    if table_name:
        table_id = await _resolve_table_id_by_name(db, app_id, table_name)

    # Charts and maps need a concrete data source — without table_id the
    # report has nothing to query and the page renders blank.
    if report_type in ("chart", "map", "kanban", "schedule", "timesheet") and not table_id:
        raise ValidationError(
            f"create_report: `{report_type}` reports require `table_name` (the source "
            "table to query). Without a source there are no records to plot."
        )

    # If chart, verify group_by actually points at a real column on the source
    # table. A hallucinated column name yields one bucket per row → garbage chart.
    if report_type == "chart" and table_id:
        field_repo = FieldRepository(db)
        fields, _ = await field_repo.list_by_table(table_id)
        field_names = {f.name for f in fields}
        gb = config["group_by"]
        if gb not in field_names:
            raise ValidationError(
                f"create_report: `config.group_by='{gb}'` is not a column on table "
                f"'{table_name}'. Real columns are: {sorted(field_names)}. "
                "Pick one of those or call `add_field` first."
            )
        # Two chart-rendering paths exist in the frontend:
        #   ChartsPage / ChartBuilderPage read `config.table_id` + `config.x_field`
        #     + `config.y_field` + `config.y_aggregation`
        #   ReportViewPage / DashboardViewPage read `report.table_id` + `config.group_by`
        # Mirror the values across both so the chart renders + the Charts page
        # doesn't show "No source / not configured".
        config.setdefault("table_id", table_id)
        config.setdefault("x_field", gb)
        config.setdefault("y_field", config.get("y_field") or "count")
        config.setdefault("y_aggregation", config.get("y_aggregation") or "count")

    # Same column-existence check for map reports — without real lat/lng
    # columns the renderer plots nothing. Without this guard the AI happily
    # hallucinates 'latitude' / 'longitude' on tables that store geography
    # in a single 'location' string.
    if report_type == "map" and table_id:
        field_repo = FieldRepository(db)
        fields, _ = await field_repo.list_by_table(table_id)
        field_names = {f.name for f in fields}
        lat = config.get("lat_field")
        lng = config.get("lng_field")
        missing = [c for c in (lat, lng) if c and c not in field_names]
        if missing:
            raise ValidationError(
                f"create_report: map columns {missing} are not on table "
                f"'{table_name}'. Real columns are: {sorted(field_names)}. "
                "Either pick existing numeric columns or call `add_field` "
                "first to add 'latitude' / 'longitude' (field_type='number'). "
                "If the table stores geography in one combined column "
                "(e.g. 'location' as 'lat,lng'), split it into two numeric "
                "fields before creating the map report."
            )
        config.setdefault("table_id", table_id)

    # Kanban boards are Report rows with report_type='kanban'. The frontend
    # KanbanBuilderPage reads config.column_field (swimlane grouping),
    # config.title_field (card title), config.column_order (swimlane display
    # order), and config.secondary_fields (extra fields shown on each card).
    # Without column_field + title_field the board is blank — handler picks
    # sensible defaults for both, and auto-suggests secondary_fields so the
    # cards look populated instead of bare.
    if report_type == "kanban" and table_id:
        field_repo = FieldRepository(db)
        fields, _ = await field_repo.list_by_table(table_id)
        field_by_name = {f.name: f for f in fields}
        field_names = set(field_by_name.keys())

        # Accept both `column_field` and the chart-style `group_by` alias —
        # auto-promote group_by → column_field.
        column_field = str(
            config.get("column_field") or config.get("group_by") or ""
        ).strip()
        if not column_field:
            raise ValidationError(
                "create_report: kanban reports require `config.column_field` — "
                "the column whose values become swimlanes (e.g. 'stage', "
                "'status'). Without it the board has no columns to render. "
                f"Available columns on '{table_name}': {sorted(field_names)}."
            )
        if column_field not in field_names:
            raise ValidationError(
                f"create_report: `config.column_field='{column_field}'` is not a "
                f"column on table '{table_name}'. Real columns are: {sorted(field_names)}."
            )

        # title_field — explicit > preferred-name > first text field > first non-system.
        title_field = str(config.get("title_field") or "").strip()
        if title_field and title_field not in field_names:
            raise ValidationError(
                f"create_report: `config.title_field='{title_field}'` is not a "
                f"column on table '{table_name}'. Real columns are: {sorted(field_names)}."
            )
        if not title_field:
            preferred = ("name", "title", "subject", "summary", "label",
                         "task", "task_name", "deal_name", "project_name")
            for p in preferred:
                if p in field_names and field_by_name[p].name != column_field \
                        and not field_by_name[p].is_system:
                    title_field = p
                    break
        if not title_field:
            text_types = {"text", "string", "email", "url", "phone"}
            for f in fields:
                if (not f.is_system and f.name != column_field
                        and (f.field_type or "").lower() in text_types):
                    title_field = f.name
                    break
        if not title_field:
            for f in fields:
                if not f.is_system and f.name != column_field:
                    title_field = f.name
                    break

        # column_order — agent-supplied list (str) or empty (frontend discovers).
        column_order_in = config.get("column_order") or []
        if not isinstance(column_order_in, list):
            raise ValidationError(
                "create_report: `config.column_order` must be a list of swimlane "
                "values (strings) in display order, or omitted to let the kanban "
                "discover values from data."
            )
        column_order = [str(v) for v in column_order_in if str(v).strip()]

        # If the column_field is a lookup, records store the lookup option's
        # `value` (not its label). Map any agent-supplied labels back to
        # values so we don't end up with duplicate swimlanes (one for each
        # label + one for each underlying value the frontend auto-populates).
        col_field_meta = field_by_name.get(column_field)
        col_lookup_id = (
            col_field_meta.formula
            if col_field_meta and (col_field_meta.field_type or "").lower() == "lookup"
            else None
        )
        if col_lookup_id:
            from app.models.lookup import Lookup
            lookup_row = await db.get(Lookup, col_lookup_id)
            lookup_options = (lookup_row.options if lookup_row else None) or []
            valid_values = {str(o.get("value")) for o in lookup_options if "value" in o}
            label_to_value: dict[str, str] = {
                str(o.get("label")): str(o.get("value"))
                for o in lookup_options
                if o.get("label") is not None and o.get("value") is not None
            }
            remapped: list[str] = []
            unknown: list[str] = []
            for v in column_order:
                if v in valid_values:
                    remapped.append(v)
                elif v in label_to_value:
                    remapped.append(label_to_value[v])  # auto-correct label → value
                else:
                    unknown.append(v)
            if unknown:
                known = sorted({f"{o.get('value')!r} (label={o.get('label')!r})"
                                for o in lookup_options})
                raise ValidationError(
                    f"create_report: kanban column_order entries {unknown!r} "
                    f"don't match any option on lookup field '{column_field}'. "
                    f"Lookup options are: {known}. Pass the option `value` "
                    "(what records store), not the `label`."
                )
            # Dedupe (after label→value collapse) while preserving order.
            seen: set[str] = set()
            column_order = [v for v in remapped if not (v in seen or seen.add(v))]
            # If the agent didn't pass an order at all, seed from the lookup's
            # natural option order so swimlanes have a stable layout.
            if not column_order and lookup_options:
                column_order = [
                    str(o["value"]) for o in lookup_options if "value" in o
                ]

        # secondary_fields — agent-supplied list of column names, or auto-populated.
        sec_in = config.get("secondary_fields") or []
        if not isinstance(sec_in, list):
            raise ValidationError(
                "create_report: `config.secondary_fields` must be a list of column "
                "names to show on each card (besides the title)."
            )
        secondary_fields: list[str] = []
        # Not `name`: that is the report's name, and shadowing it saved the
        # board under its last card field.
        for sec_name in sec_in:
            s = str(sec_name).strip()
            if not s:
                continue
            if s not in field_names:
                raise ValidationError(
                    f"create_report: secondary_field '{s}' is not a column on "
                    f"'{table_name}'. Real columns are: {sorted(field_names)}."
                )
            if s in (column_field, title_field):
                continue  # skip duplicates with primary slots
            if s not in secondary_fields:
                secondary_fields.append(s)
        if not secondary_fields:
            # Auto-pick up to 3 useful columns so cards aren't bare.
            for f in fields:
                if len(secondary_fields) >= 3:
                    break
                if (f.is_system or f.name == column_field or f.name == title_field):
                    continue
                # Skip FK / relationship slug columns — they're usually opaque IDs.
                if (f.field_type or "").lower() in ("relationship", "lookup"):
                    continue
                secondary_fields.append(f.name)

        config["table_id"] = table_id
        config["column_field"] = column_field
        if title_field:
            config["title_field"] = title_field
        config["column_order"] = column_order
        config["secondary_fields"] = secondary_fields

    # Schedule reports are Report rows with report_type='schedule'. The
    # ScheduleBuilderPage / SchedulesPage read config.date_field (REQUIRED —
    # the column that drives placement on the calendar) + config.title_field
    # (REQUIRED — what's shown on each entry) + optional end_date_field for
    # ranges/durations. Without date_field + title_field the page shows
    # "Select date and title field" and renders nothing.
    if report_type == "schedule" and table_id:
        field_repo = FieldRepository(db)
        fields, _ = await field_repo.list_by_table(table_id)
        field_by_name = {f.name: f for f in fields}
        field_names = set(field_by_name.keys())
        date_types = {"date", "datetime", "timestamp"}

        # date_field — explicit > first date/datetime column.
        date_field = str(config.get("date_field") or "").strip()
        if date_field and date_field not in field_names:
            raise ValidationError(
                f"create_report: schedule `config.date_field='{date_field}'` is "
                f"not a column on table '{table_name}'. Real columns are: "
                f"{sorted(field_names)}."
            )
        if not date_field:
            for f in fields:
                if not f.is_system and (f.field_type or "").lower() in date_types:
                    date_field = f.name
                    break
        if not date_field:
            raise ValidationError(
                "create_report: schedule reports require `config.date_field` — "
                "a date or datetime column that places each record on the "
                "calendar. The source table has no date/datetime columns; "
                f"add one with `add_field` first. Columns are: {sorted(field_names)}."
            )

        # end_date_field — optional, validated if supplied.
        end_date_field = str(config.get("end_date_field") or "").strip()
        if end_date_field and end_date_field not in field_names:
            raise ValidationError(
                f"create_report: schedule `config.end_date_field='{end_date_field}'` "
                f"is not a column on table '{table_name}'."
            )

        # title_field — explicit > preferred-name > first text field >
        # first non-system, non-date column. Mirrors the kanban heuristic
        # so the card title looks meaningful instead of an FK / id.
        title_field = str(config.get("title_field") or "").strip()
        if title_field and title_field not in field_names:
            raise ValidationError(
                f"create_report: schedule `config.title_field='{title_field}'` "
                f"is not a column on table '{table_name}'. Real columns are: "
                f"{sorted(field_names)}."
            )
        if not title_field:
            preferred = ("name", "title", "subject", "summary", "label",
                         "event_name", "task", "task_name")
            for p in preferred:
                if (p in field_names and p != date_field
                        and not field_by_name[p].is_system):
                    title_field = p
                    break
        if not title_field:
            text_types = {"text", "string", "email", "url", "phone"}
            for f in fields:
                if (not f.is_system and f.name != date_field
                        and (f.field_type or "").lower() in text_types):
                    title_field = f.name
                    break
        if not title_field:
            for f in fields:
                if (not f.is_system and f.name != date_field
                        and (f.field_type or "").lower() not in date_types):
                    title_field = f.name
                    break
        if not title_field:
            raise ValidationError(
                "create_report: schedule reports require `config.title_field` — "
                "no usable column found for the entry title. Add at least one "
                "non-date column to the source table."
            )

        config["table_id"] = table_id
        config["date_field"] = date_field
        if end_date_field:
            config["end_date_field"] = end_date_field
        config["title_field"] = title_field

    # The timesheet widget and builder read `config.table_id` (like charts,
    # maps, kanbans and schedules above); without it the grid lists its rows
    # but never loads an hour.
    if report_type == "timesheet" and table_id:
        config.setdefault("table_id", table_id)

    report_service = ReportService(db)
    report = await report_service.create_report(
        app_id=app_id,
        data=ReportCreate(
            name=name,
            report_type=report_type,
            config=config,
            table_id=table_id,
        ),
        actor_id=actor_id,
    )
    return {
        "report_id": report.id,
        "report_name": report.name,
        "report_type": report.report_type,
        "chart_type": config.get("chart_type"),
        "table_id": report.table_id,
    }


# NB: there is no `table` widget. A table is exposed on a page via a DataGrid
# (create_data_grid → widget_type='data_grid'); raw Table widgets were removed.
_DASHBOARD_WIDGET_TYPES = {
    "form", "report", "data_grid", "kanban", "schedule",
    "chart", "map", "timesheet", "link", "count", "agent", "section",
    # Layout primitives — no data source, purely how the page reads.
    "text", "divider", "spacer", "image", "rich_text",
    # Composed widgets — no source_id either, but they read data: every source
    # they use is named inside their own config.
    "stat_group", "progress", "list", "activity",
    # A control rather than a reading: it publishes into the page's cross-filter
    # bus, so every widget over the same table narrows together.
    "filter_bar",
    # The one widget that WRITES: a button that runs a workflow. Every other
    # widget on a page is a view of something; this is the page doing something.
    "action",
    # The one container: holds other widgets in `config.panels`, one level deep.
    "tabs",
}

#: Widget types that carry no data source at all (nothing to resolve, nothing
#: to store in config). They only need a title and their own config keys.
_LAYOUT_WIDGET_TYPES = {"text", "divider", "spacer", "image", "rich_text"}

#: Widget types whose sources are named *inside* `config` — a KPI strip counts
#: several tables, a list reads one. Resolved by `_resolve_composed_config`
#: below so the model can write table NAMES and never handle an id.
_COMPOSED_WIDGET_TYPES = {"stat_group", "progress", "list", "activity", "filter_bar"}


#: What a KPI can do with the rows it points at. `count` is the row total and
#: is the default everywhere; the rest reduce a numeric column.
_STAT_AGGREGATES = {"count", "sum", "avg", "min", "max"}


def _validate_stat_aggregate(spec: dict, *, tool: str, where: str) -> None:
    """A KPI's `aggregate` / `measure` pair, checked before anything is stored.

    Same rule as an inline chart_spec (`_normalise_chart_spec`): `count` needs
    no column, everything else does. Caught here because an aggregate with no
    measure silently falls back to counting at render time, and a tile labelled
    "Total Revenue" showing a row count is worse than an error.
    """
    aggregate = str(spec.get("aggregate") or "").strip()
    if not aggregate:
        return
    if aggregate not in _STAT_AGGREGATES:
        raise ValidationError(
            f"{tool}: {where} `aggregate` must be one of "
            f"{sorted(_STAT_AGGREGATES)}, not '{aggregate}'."
        )
    if aggregate != "count" and not str(spec.get("measure") or "").strip():
        raise ValidationError(
            f"{tool}: {where} `aggregate='{aggregate}'` also needs `measure` — "
            "the numeric field to reduce (e.g. 'amount')."
        )


async def _resolve_composed_config(
    db: AsyncSession, app_id: str, widget_type: str, config: dict, source_name: str,
    *, tool: str,
) -> None:
    """Turn the table NAMES in a composed widget's config into table ids, in
    place.

    The model is given a vocabulary of names throughout (`source_name` is a
    name everywhere else), so asking it to paste ids into a nested `stats`
    array would be the one place it had to. Each entry accepts `table` (a name)
    and is rewritten to `table_id`; an entry that already carries `table_id`,
    a `view_id`, or a fixed `value` is left alone.
    """
    if widget_type == "filter_bar":
        name = str(config.pop("filter_table", "") or "").strip() or source_name
        if not config.get("filter_table_id"):
            if not name:
                raise ValidationError(
                    f"{tool}: `widget_type='filter_bar'` requires `source_name` — "
                    "the table its controls filter. Point it at the SAME table "
                    "the charts and grids on this page read, or it will narrow "
                    "nothing."
                )
            config["filter_table_id"] = await _resolve_table_id_by_name(db, app_id, name)
        await _fill_filter_fields(db, config, tool=tool)
        return

    if widget_type in ("stat_group", "progress"):
        key = "stats" if widget_type == "stat_group" else "progress_items"
        items = config.get(key)
        if not isinstance(items, list) or not items:
            raise ValidationError(
                f"{tool}: `widget_type='{widget_type}'` requires `config.{key}` — "
                f"a list of {{label, table, …}} entries. Without it the widget "
                f"renders an empty state."
            )
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            name = str(item.pop("table", "") or "").strip()
            if name and not item.get("table_id"):
                item["table_id"] = await _resolve_table_id_by_name(db, app_id, name)
                item.setdefault("source_type", "table")
            # `filters` and `measure` are column names, which the renderer sends
            # straight to the records endpoint — nothing to resolve, but the
            # aggregate/measure pair has to hold or the tile reads as a count.
            _validate_stat_aggregate(item, tool=tool, where=f"`config.{key}[{idx}]`")
        return

    # list / activity: one table, named either inline or as the source_name.
    name = str(config.pop("list_table", "") or "").strip() or source_name
    if not config.get("list_table_id"):
        if not name:
            raise ValidationError(
                f"{tool}: `widget_type='{widget_type}'` requires `source_name` "
                "(the table to read) so the widget has rows to show."
            )
        config["list_table_id"] = await _resolve_table_id_by_name(db, app_id, name)
    config.setdefault("list_limit", 5)
    config.setdefault("list_sort_dir", "desc")
    await _fill_list_fields(db, config, widget_type, tool=tool)


#: Column names that make a good row title, best first. Same list the kanban
#: card-title picker uses, so a table reads the same way wherever it appears.
_TITLE_FIELD_PREFERENCE = (
    "name", "title", "subject", "summary", "label",
    "task", "task_name", "deal_name", "project_name",
)
#: Column types worth reading as a row's headline / timestamp. The email / url
#: / phone entries are legacy presentation types normalised to `text` on new
#: tables (`_LEGACY_COLUMN_TYPE_MAP`) but still stored on older ones.
_TITLE_FIELD_TYPES = {"text", "email", "url", "phone"}
_DATE_FIELD_TYPES = {"date", "datetime", "timestamptz"}


async def _fill_list_fields(
    db: AsyncSession, config: dict, widget_type: str, *, tool: str,
) -> None:
    """Pick the columns a `list` / `activity` widget shows when the caller
    didn't name them.

    A list whose `list_title_field` is missing renders five rows all reading
    "Untitled", and an activity feed with no date field has nothing to stamp
    its entries with — both look broken rather than empty. The model shouldn't
    have to have read the table's columns to get a populated widget, so the
    handler picks the obvious ones the same way `create_report` does for a
    kanban's card title.

    A field the caller DID name is left alone, even if it doesn't exist: the
    renderer shows a blank for a missing column, and silently swapping in a
    different one would hide the author's typo.
    """
    table_id = config.get("list_table_id")
    if not table_id:
        return
    fields, _ = await FieldRepository(db).list_by_table(table_id)
    by_name = {f.name: f for f in fields}
    usable = [f for f in fields if not f.is_system]

    if not config.get("list_title_field"):
        title = next((p for p in _TITLE_FIELD_PREFERENCE if p in by_name and not by_name[p].is_system), None)
        if not title:
            title = next((f.name for f in usable if (f.field_type or "").lower() in _TITLE_FIELD_TYPES), None)
        if not title:
            title = next((f.name for f in usable), None)
        if not title:
            raise ValidationError(
                f"{tool}: the table behind this `{widget_type}` widget has no "
                "columns to show. Add fields to it first, or point the widget "
                "at a populated table."
            )
        config["list_title_field"] = title

    # The timestamp an activity entry is stamped with — and, for either type,
    # the column "most recent first" sorts on.
    if not config.get("list_date_field"):
        date_field = next(
            (f.name for f in fields
             if (f.field_type or "").lower() in _DATE_FIELD_TYPES and not f.is_system),
            None,
        )
        if not date_field and "created_at" in by_name:
            date_field = "created_at"
        if date_field:
            config["list_date_field"] = date_field
        elif widget_type == "activity":
            raise ValidationError(
                f"{tool}: `widget_type='activity'` needs a date column to build "
                "a timeline from, and this table has none. Use "
                "`widget_type='list'` instead, or add a date field."
            )

    config.setdefault("list_sort_field", config.get("list_date_field") or config["list_title_field"])


async def _fill_filter_fields(db: AsyncSession, config: dict, *, tool: str) -> None:
    """Check (or pick) the columns a `filter_bar` exposes.

    Named columns are validated rather than quietly dropped: a filter bar is a
    control, and a control the author asked for that silently isn't there reads
    as the tool having ignored half the request.

    Named nothing, the handler picks the table's closed-set and date columns —
    the same "the model shouldn't have to have read the schema" reasoning as
    `_fill_list_fields`. That choice is deliberately NOT written back to config:
    left empty, the bar keeps picking up new fields as the table grows.
    """
    table_id = config.get("filter_table_id")
    if not table_id:
        return
    raw = config.get("filter_fields")
    if not isinstance(raw, list) or not raw:
        config.pop("filter_fields", None)
        return

    fields, _ = await FieldRepository(db).list_by_table(table_id)
    names = {f.name for f in fields}
    wanted = [str(n).strip() for n in raw if str(n).strip()]
    missing = [n for n in wanted if n not in names]
    if missing:
        raise ValidationError(
            f"{tool}: `config.filter_fields` names {missing}, which the table "
            f"does not have. Its columns are {sorted(names)}."
        )
    config["filter_fields"] = wanted


#: Friendly aliases the model is likely to write in a `chart_spec`, mapped to
#: the keys the chart renderer actually reads. Same vocabulary `create_report`
#: accepts, so a chart is described the same way whether it is saved as a
#: Report or written inline on the widget.
_CHART_SPEC_ALIASES = {
    "type": "chart_type",
    "group_by": "x_field",
    "measure": "y_field",
    "aggregate": "y_aggregation",
    "format": "value_format",
    "currency": "value_currency",
    # A second breakdown inside each bar. The renderer calls it `group_field`,
    # which reads like a synonym for `group_by` and isn't — hence the alias.
    "split_by": "group_field",
    "limit": "max_items",
}

#: Category orderings `processChartData` understands. Anything else falls
#: through its comparator as value-descending, so a typo silently reorders the
#: chart instead of failing.
_CHART_SORTS = {"value_desc", "value_asc", "label_asc", "label_desc"}


async def _normalise_chart_spec(
    db: AsyncSession, app_id: str, raw: dict, *, tool: str,
) -> dict:
    """Turn an inline `config.chart_spec` into the chart config the renderer
    reads, resolving the table name to an id.

    An inline spec exists so a chart costs one tool call instead of two
    (`create_report` then `add_dashboard_widget`) and so a widget can never
    point at a report id that doesn't exist. It is the same object a chart
    Report stores in its `config`, which is why the renderer needs no second
    code path.
    """
    out: dict[str, Any] = {}
    for key, value in raw.items():
        out[_CHART_SPEC_ALIASES.get(key, key)] = value

    name = str(out.pop("table", "") or "").strip()
    if name and not out.get("table_id"):
        out["table_id"] = await _resolve_table_id_by_name(db, app_id, name)
    if not out.get("table_id"):
        raise ValidationError(
            f"{tool}: `config.chart_spec` requires `table` (the table name to "
            "chart). Without it the widget renders 'Chart not configured'."
        )
    if not str(out.get("x_field") or "").strip():
        raise ValidationError(
            f"{tool}: `config.chart_spec` requires `group_by` (the field each "
            "bar or slice stands for)."
        )
    out.setdefault("chart_type", "bar")
    # An unknown shape is not ignorable: the renderer's if-chain ends in a bar
    # chart, so a typo'd 'funnell' would ship silently as the wrong chart.
    if out["chart_type"] not in _CHART_TYPES:
        raise ValidationError(
            f"{tool}: `config.chart_spec.type` must be one of "
            f"{sorted(_CHART_TYPES)}, not '{out['chart_type']}'."
        )
    out.setdefault("y_aggregation", "count")
    # `count` needs no measure field; every other aggregation does.
    if out["y_aggregation"] != "count" and not str(out.get("y_field") or "").strip():
        raise ValidationError(
            f"{tool}: `config.chart_spec` with `aggregate='{out['y_aggregation']}'` "
            "also needs `measure` (the numeric field to aggregate)."
        )

    if "sort" in out and out["sort"] not in _CHART_SORTS:
        raise ValidationError(
            f"{tool}: `config.chart_spec.sort` must be one of "
            f"{sorted(_CHART_SORTS)}, not '{out['sort']}'."
        )
    if "stacked" in out and not isinstance(out["stacked"], bool):
        raise ValidationError(
            f"{tool}: `config.chart_spec.stacked` must be true or false, not "
            f"{out['stacked']!r}. It only has an effect alongside `split_by`."
        )
    if "max_items" in out:
        try:
            limit = int(out["max_items"])
        except (TypeError, ValueError):
            limit = 0
        if limit < 1:
            raise ValidationError(
                f"{tool}: `config.chart_spec.limit` must be a positive whole "
                f"number of categories, not {out['max_items']!r}. Omit it to "
                "keep the default of 20."
            )
        out["max_items"] = limit

    # Column existence, LAST so the cheap shape errors surface first.
    #
    # `create_report` has always checked this for `group_by`, and so do
    # `_fill_list_fields` / `_fill_filter_fields` for their columns — the inline
    # spec, which is the path the model actually uses, was the only one that
    # didn't. A hallucinated column isn't caught at render either: every row
    # falls into one `(blank)` bucket, so the chart ships looking empty with
    # nothing anywhere to say why.
    field_repo = FieldRepository(db)
    fields, _ = await field_repo.list_by_table(out["table_id"])
    field_names = {f.name for f in fields}
    for key, alias in (("x_field", "group_by"), ("y_field", "measure"), ("group_field", "split_by")):
        column = str(out.get(key) or "").strip()
        # `count` writes the literal 'count' into y_field as a placeholder —
        # create_report does the same — and it names no column.
        if not column or (key == "y_field" and out["y_aggregation"] == "count"):
            continue
        if column not in field_names:
            raise ValidationError(
                f"{tool}: `config.chart_spec.{alias}='{column}'` is not a column "
                f"on table '{name or out['table_id']}'. Real columns are: "
                f"{sorted(field_names)}. Pick one of those or call `add_field` first."
            )
    return out


async def _resolve_drill_target(
    db: AsyncSession, app_id: str, config: dict, *, tool: str,
) -> None:
    """Turn `drill_page` / `drill_grid` NAMES into the ids the renderer reads.

    Drill-downs are the difference between a page that is a picture and a page
    you can navigate: a chart slice or kanban column carries its selection into
    the target as `?filters=`, and a KPI tile becomes a link to the rows behind
    the number. The renderer has always read `drill_kind` + `drill_page_id` /
    `drill_grid_id`, but a model has no way to know a page's UUID, so the tool
    takes names — the same vocabulary `source_name` and `chart_spec.table` use.

    `drill_label` is resolved here rather than at render time because the
    published portal is anonymous: it cannot call the pages API to find out what
    the target is called, so the name has to be baked into the layout.
    """
    page_name = str(config.pop("drill_page", "") or "").strip()
    grid_name = str(config.pop("drill_grid", "") or "").strip()
    if page_name and grid_name:
        raise ValidationError(
            f"{tool}: pass `config.drill_page` OR `config.drill_grid`, not both "
            "— a widget has one drill target."
        )
    if page_name:
        config["drill_kind"] = "page"
        config["drill_page_id"] = await _resolve_dashboard_id_by_name(db, app_id, page_name)
        config.setdefault("drill_label", page_name)
    elif grid_name:
        config["drill_kind"] = "data_grid"
        config["drill_grid_id"] = await _resolve_data_grid_id_by_name(db, app_id, grid_name)
        config.setdefault("drill_label", grid_name)


async def _resolve_record_page(
    db: AsyncSession, app_id: str, config: dict,
) -> None:
    """Same name-for-id swap for `record_page`, the master-detail counterpart.

    `create_record_page` sets `record_page_id` directly because it has just
    created the page and holds its id; a model wiring an existing page by hand
    only knows the name.
    """
    name = str(config.pop("record_page", "") or "").strip()
    if name and not config.get("record_page_id"):
        config["record_page_id"] = await _resolve_dashboard_id_by_name(db, app_id, name)


_LINK_TYPES = ("page", "url", "back")


async def _resolve_link_target(
    db: AsyncSession, app_id: str, config: dict, source_name: str, *, tool: str,
    replay: bool = False,
) -> None:
    """Normalise a `link` widget — a navigation button — into what LinkWidget reads.

    Three kinds, all buttons:
      • page — opens another page of this app. Takes `target_page` (a NAME,
        resolved here to `target_dashboard_id`); `source_name` is accepted as
        the same thing, since that is where a model puts "what it points at".
      • url  — opens `target_url` in a new tab.
      • back — one step back through the viewer's own history. `target_page`
        is optional here: it is where the button goes when there IS no history
        (a bookmarked or shared deep link). Without it that case lands on the
        portal's home page.

    Raises on a NEW link that goes nowhere: it renders as a live button that
    does nothing on click, which reads to the user as a broken app. A replayed
    widget (`replay`, it already has an id) is let through as it is, so one
    stale button can't block a reorganize of the whole page.
    """
    link_type = str(config.get("link_type") or "").strip().lower()
    page_name = str(config.pop("target_page", "") or "").strip()
    url = str(config.get("target_url") or "").strip()
    if not link_type:
        link_type = "url" if url and not (page_name or source_name) else "page"
    if link_type not in _LINK_TYPES:
        raise ValidationError(
            f"{tool}: link `config.link_type` must be one of {list(_LINK_TYPES)}, "
            f"got '{link_type}'."
        )
    config["link_type"] = link_type

    if link_type == "page":
        page_name = page_name or source_name
        if page_name:
            config["target_dashboard_id"] = await _resolve_dashboard_id_by_name(
                db, app_id, page_name,
            )
        elif not str(config.get("target_dashboard_id") or "").strip() and not replay:
            raise ValidationError(
                f"{tool}: a `link` widget needs `config.target_page` (the NAME of "
                "the page it opens), or `config.link_type: 'url'` with "
                "`config.target_url`, or `config.link_type: 'back'`. A link with "
                "no target renders as a button that does nothing."
            )
        config.setdefault("button_label", page_name or "Open")
    elif link_type == "url":
        if not url.lower().startswith(("http://", "https://")) and not replay:
            raise ValidationError(
                f"{tool}: `link_type: 'url'` requires `config.target_url`, an "
                "absolute http(s) URL."
            )
        config.setdefault("button_label", "Open")
    else:
        if page_name:
            config["target_dashboard_id"] = await _resolve_dashboard_id_by_name(
                db, app_id, page_name,
            )
        config.setdefault("button_label", "Back")


def _url_form_source(layout: dict | None) -> str:
    """The form id of a page's record-page form widget (`record_source: url`),
    or "" when the page is not a record page."""
    for tab in (layout or {}).get("tabs", []) or []:
        cells = [
            cell.get("widget")
            for row in tab.get("rows", []) or []
            for cell in row.get("cells", []) or []
        ]
        for widget in [*cells, *(tab.get("widgets", []) or [])]:
            if not isinstance(widget, dict) or widget.get("type") != "form":
                continue
            if (widget.get("config") or {}).get("record_source") == "url":
                return str(widget.get("source_id") or "").strip()
    return ""


async def _record_pages_by_table(db: AsyncSession, app_id: str) -> dict[str, str]:
    """{table_id: record page id} for every record page in the app — where a
    row of that table drills to. The first page found wins."""
    from sqlalchemy import select
    from app.models.form import Form
    from app.models.report import Dashboard

    pages = (await db.execute(
        select(Dashboard.id, Dashboard.layout).where(Dashboard.app_id == app_id)
        .order_by(Dashboard.display_order, Dashboard.name)
    )).all()
    form_by_page = {pid: fid for pid, layout in pages if (fid := _url_form_source(layout))}
    if not form_by_page:
        return {}
    tables = dict((await db.execute(
        select(Form.id, Form.table_id).where(Form.id.in_(set(form_by_page.values())))
    )).all())
    out: dict[str, str] = {}
    for pid, fid in form_by_page.items():
        tid = tables.get(fid)
        if tid and tid not in out:
            out[tid] = pid
    return out


async def _child_tables_of(db: AsyncSession, table_id: str) -> list[str]:
    """Tables holding an FK to `table_id` through a one-to-many relationship —
    its children. The FK column decides the direction, since relationships are
    stored either way round."""
    from sqlalchemy import select
    from app.models.field import Field
    from app.models.relationship import TableRelationship

    rels = (await db.execute(
        select(TableRelationship).where(
            (TableRelationship.from_table_id == table_id) | (TableRelationship.to_table_id == table_id),
            TableRelationship.fk_column_name.isnot(None),
            TableRelationship.relationship_type.in_(("one_to_many", "many_to_one")),
        )
    )).scalars().all()
    out: list[str] = []
    for r in rels:
        other = r.to_table_id if r.from_table_id == table_id else r.from_table_id
        if other == table_id or other in out:
            continue
        has_fk = (await db.execute(
            select(Field.id).where(Field.table_id == other, Field.name == r.fk_column_name).limit(1)
        )).scalar_one_or_none()
        if has_fk:
            out.append(other)
    return out


async def _record_page_table_id(db: AsyncSession, page_id: str) -> tuple[str | None, str]:
    """The table a record page opens rows from, and the page's name.

    A record page is a page carrying a `form` widget with
    `config.record_source == 'url'` — that widget is the thing that reads
    `?record=` and hydrates itself, so its form's table IS the page's subject.
    Returns (table_id, page_name); table_id is None when the page has no such
    widget (an ordinary page, which cannot be a record target at all).
    """
    from sqlalchemy import select
    from app.models.form import Form
    from app.models.report import Dashboard

    page = (await db.execute(
        select(Dashboard).where(Dashboard.id == page_id)
    )).scalar_one_or_none()
    if not page:
        return None, ""

    form_id = _url_form_source(page.layout)
    if not form_id:
        return None, page.name
    form = (await db.execute(select(Form).where(Form.id == form_id))).scalar_one_or_none()
    return (form.table_id if form else None), page.name


async def _widget_table_id(
    db: AsyncSession, widget_type: str, config: dict, source_id: str,
) -> str | None:
    """The table whose rows a widget shows, however that widget names it.

    Every widget type stashes its source somewhere different — a list keeps a
    table id in config, a grid keeps a grid id in source_id, a kanban keeps a
    report id there — so this is the one place that knows all of them. Returns
    None for widgets that aren't row-bound (text, divider, a tabs container).
    """
    from sqlalchemy import select
    from app.models.data_grid import DataGrid
    from app.models.form import Form
    from app.models.report import Report

    inline = (
        config.get("list_table_id")
        or config.get("count_table_id")
        or config.get("filter_table_id")
        or (config.get("chart_spec") or {}).get("table_id")
    )
    if inline:
        return str(inline)
    if not source_id:
        return None
    if widget_type == "data_grid":
        grid = (await db.execute(
            select(DataGrid).where(DataGrid.id == source_id)
        )).scalar_one_or_none()
        return grid.table_id if grid else None
    if widget_type == "form":
        form = (await db.execute(select(Form).where(Form.id == source_id))).scalar_one_or_none()
        return form.table_id if form else None
    # chart / map / kanban / schedule / timesheet / report all resolve to a Report.
    report = (await db.execute(select(Report).where(Report.id == source_id))).scalar_one_or_none()
    return report.table_id if report else None


async def _validate_record_page_target(
    db: AsyncSession, widget_type: str, config: dict, source_id: str, *, tool: str,
) -> None:
    """A record page opens rows from exactly ONE table — its own.

    The form widget on a record page hydrates itself from `?record=` against
    its own table, so pointing a Tasks list at an Accounts record page produces
    `Record <uuid> not found` at click time, with nothing on screen to say why.
    `create_record_page` has always guarded this for the pages it builds; the
    `record_page` / `record_page_id` keys a model writes by hand bypassed it
    entirely, which is how one CRM app ended up with every list on five
    different tables pointing at the same Accounts page.

    Silent on anything it cannot determine — an unresolvable table is a
    different error, already raised elsewhere, and refusing on a guess would
    block legitimate wiring.
    """
    page_id = str(config.get("record_page_id") or "").strip()
    if not page_id:
        return
    target_table, page_name = await _record_page_table_id(db, page_id)
    if not target_table:
        return
    own_table = await _widget_table_id(db, widget_type, config, source_id)
    if not own_table or own_table == target_table:
        return

    target_name = await _table_name_by_id(db, target_table)
    own_name = await _table_name_by_id(db, own_table)
    raise ValidationError(
        f"{tool}: record page '{page_name}' opens {target_name} records, but "
        f"this widget shows {own_name}. A record page can only open rows from "
        "its own table — clicking a row here would fail with 'Record … not "
        f"found'. Call create_record_page(parent_table='{own_name}', …) and "
        "point this widget at that page, or drop `record_page` to leave the "
        "rows non-clickable."
    )


async def _table_name_by_id(db: AsyncSession, table_id: str) -> str:
    """Human-readable table name for an error message; the id if it's gone."""
    from sqlalchemy import select
    from app.models.table import Table

    table = (await db.execute(select(Table).where(Table.id == table_id))).scalar_one_or_none()
    return table.name if table else table_id


async def _resolve_widget_source_id(
    db: AsyncSession, app_id: str, widget_type: str, source_name: str,
    actor_id: str | None = None,
) -> tuple[str, str]:
    """Find the source resource a widget points at. Returns (source_id, resolved_title)."""
    from sqlalchemy import select, or_
    from app.models.form import Form
    from app.models.report import Report
    from app.models.table import Table as _TableModel

    name = (source_name or "").strip()
    if not name:
        raise ValidationError(
            f"add_dashboard_widget: widget_type '{widget_type}' needs a `source_name`."
        )

    # 'form' widgets resolve to a Form; everything else routes through Report,
    # since chart/map/kanban/schedule/timesheet are all report rows in this schema.
    if widget_type == "form":
        form = (await db.execute(
            select(Form).where(Form.app_id == app_id, Form.name == name)
        )).scalar_one_or_none()
        if not form:
            raise NotFoundError(f"Form '{name}' not found in this app.")
        return form.id, form.name

    if widget_type == "data_grid":
        # DataGrid widget. `source_name` may be a DataGrid name OR a table
        # name/display-name. If no grid exists yet we AUTO-CREATE one from the
        # like-named table, so a page reliably gets a real DataGrid (never a
        # raw table) even when the model didn't call create_data_grid first.
        from app.models.data_grid import DataGrid
        from app.services.data_grid_service import DataGridService
        from app.schemas.data_grid import DataGridCreate

        grid = (await db.execute(
            select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == name)
        )).scalar_one_or_none()
        if grid:
            return grid.id, grid.name

        # Resolve the name across the whole org — every table in the org is
        # usable from here (the same set the model is shown in
        # get_app_context), so refusing one by name would reject a table the
        # model was just told it could use. `name` is unique per org;
        # `display_name` is not, so an exact `name` hit wins the tie.
        accessible = await TableRepository(db).list_accessible_by_app(app_id)
        table = next(
            (t for t in accessible if t.name == name),
            next((t for t in accessible if t.display_name == name), None),
        )
        if not table:
            raise NotFoundError(
                f"No DataGrid or table named '{name}' in this organization — "
                "create the table first, or the grid via ai_builder.create_data_grid."
            )

        # Reuse an existing grid with the derived name if one's already there
        # (keeps repeated calls idempotent), else provision a default editable
        # grid over the table.
        grid_name = table.display_name or table.name
        existing = (await db.execute(
            select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == grid_name)
        )).scalar_one_or_none()
        if existing:
            return existing.id, existing.name
        new_grid = await DataGridService(db).create_grid(
            app_id,
            DataGridCreate(
                table_id=table.id,
                name=grid_name,
                description=None,
                is_editable=True,
                save_mode="cell",
                default_view_id=None,
                column_overrides={},
            ),
            actor_id=actor_id,
        )
        return new_grid.id, new_grid.name

    # report-flavored widgets — chart/map/kanban/schedule/timesheet/report
    report = (await db.execute(
        select(Report).where(Report.app_id == app_id, Report.name == name)
    )).scalar_one_or_none()
    if not report:
        raise NotFoundError(
            f"Report '{name}' not found in this app. "
            "Create the report first via create_report."
        )
    return report.id, report.name


#: `width` in words → the cell's span in twelfths, matching `CELL_WIDTHS` in
#: widgetPresentation.ts. Words rather than numbers because "two-thirds" is what
#: the request actually sounds like, and because twelfths invite arithmetic the
#: model gets wrong (7 + 5 renders, and looks like a mistake).
#:
#: This is the ONLY way to author an unequal row. `col_span` stays what it has
#: always been — a "how many of these fit on a row" hint that produces equal
#: slots — and the two do not mix: a row is either equal slots or twelfths.
_CELL_WIDTHS = {
    "full": 12,
    "three-quarters": 9,
    "two-thirds": 8,
    "half": 6,
    "one-third": 4,
    "one-quarter": 3,
}

def _cell_span(spec: dict, *, tool: str) -> int | None:
    """`width` in words → a span in twelfths, or None for an equal slot."""
    name = str(spec.get("width") or "").strip().lower()
    if not name:
        return None
    if name not in _CELL_WIDTHS:
        raise ValidationError(
            f"{tool}: `width='{name}'` is not a width. Use one of "
            f"{sorted(_CELL_WIDTHS)}. Widths are how you build an unequal "
            "row — two widgets, 'two-thirds' then 'one-third', land side by "
            "side in that proportion."
        )
    return _CELL_WIDTHS[name]


_DEFAULT_COL_SPAN_BY_TYPE = {
    # KPI tiles: col_span=1 so the auto-packer fits 4 per row.
    "count": 1,
    "link": 1,
    # A button is a control, not a band — four fit on a row like KPI tiles.
    "action": 1,
    # Everything else defaults to a full-width row (one widget per row).
    # Multi-widget side-by-side rows look cramped for anything other than
    # KPI tiles — charts and tables read better when they have the room.
    # The agent can override with an explicit col_span when it really
    # wants two charts side-by-side.
    "chart": 4,
    "map": 4,
    "form": 4,
    "agent": 4,
    "data_grid": 4,
    "report": 4,
    "kanban": 4,
    "schedule": 4,
    "timesheet": 4,
    "section": 4,
    # Layout primitives: headings, rules and whitespace span the page so they
    # read as structure between rows rather than as another tile in a row.
    "text": 4,
    "divider": 4,
    "spacer": 4,
    # An image is usually a logo or a photo beside something, not a banner.
    "image": 2,
    "rich_text": 4,
    # A metric strip IS the row — it lays its own tiles out internally, so it
    # must span the page or the tiles get squeezed into a quarter of it.
    "stat_group": 4,
    # Bars, lists and feeds are narrow by nature and read well beside a chart.
    "progress": 2,
    "list": 2,
    "activity": 2,
    # A filter bar drives the whole page, so it spans it — and sits above the
    # widgets it narrows, the way a toolbar does.
    "filter_bar": 4,
    # A tabs container holds full-width widgets, so it needs the full width.
    "tabs": 4,
}


def _validate_widget_shape(spec: dict, *, tool: str) -> tuple[str, int, str]:
    """Check the shape keys a widget spec must get right: type, span, height.

    Split out of `_build_widget` because these are pure input checks — they
    don't touch the database, so callers run them before any lookup or
    resource auto-creation.
    """
    widget_type = (spec.get("widget_type") or spec.get("type") or "").strip()
    if widget_type == "table":
        # Raw Table page widgets were removed — a table on a page is a DataGrid.
        # Transparently treat a legacy 'table' request as 'data_grid' so the
        # page still gets the table's data (the resolver auto-creates the grid
        # from the source_name table). This keeps old-habit calls working
        # while guaranteeing a grid, never a raw table.
        widget_type = "data_grid"
    if widget_type == "stat":
        # 'stat' is what a KPI tile is called everywhere except in this schema,
        # where the type has always been 'count'. Accept the natural word
        # rather than making the caller guess (same trick as 'table' above).
        widget_type = "count"
    if widget_type not in _DASHBOARD_WIDGET_TYPES:
        raise ValidationError(
            f"{tool}: `widget_type` must be one of {sorted(_DASHBOARD_WIDGET_TYPES)}."
        )

    # Default col_span comes from the widget type, not a global 4.
    if spec.get("col_span") is not None:
        try:
            col_span = int(spec["col_span"])
        except (TypeError, ValueError):
            raise ValidationError(f"{tool}: `col_span` must be an integer.")
    else:
        col_span = _DEFAULT_COL_SPAN_BY_TYPE.get(widget_type, 2)
    if col_span not in (1, 2, 3, 4):
        raise ValidationError(f"{tool}: `col_span` must be 1, 2, 3, or 4.")
    row_height = spec.get("row_height") or "auto"
    if row_height not in ("auto", "short", "tall", "full"):
        raise ValidationError(
            f"{tool}: `row_height` must be 'auto', 'short', 'tall', or 'full'."
        )

    return widget_type, col_span, row_height


#: Widget types that may NOT live inside a `tabs` panel. `tabs` itself because
#: nesting is capped at one level — a page whose content is two clicks deep is
#: a worse page, and unbounded nesting means an unbounded renderer. `section`
#: because it embeds another AI-built block that can itself hold tabs, which is
#: the same problem one indirection further out.
_TABS_FORBIDDEN_CHILDREN = {"tabs", "section"}
#: A panel strip stops reading as one past a handful of labels.
_TABS_MAX_PANELS = 6


async def _build_tab_panels(
    db: AsyncSession, app_id: str, actor_id: str | None, raw: Any, *, tool: str,
) -> list[dict[str, Any]]:
    """Normalise a `tabs` widget's panels, building each child widget through
    `_build_widget` itself.

    Recursing means a widget inside a panel gets exactly the same name
    resolution, validation and defaults as a top-level one — a chart in a panel
    takes an inline `chart_spec`, a KPI tile in a panel takes a `drill_page`.
    The alternative (a second, simpler builder for children) is how the two
    drift apart.
    """
    if not isinstance(raw, list) or not raw:
        raise ValidationError(
            f"{tool}: `widget_type='tabs'` requires `config.panels` — a list of "
            "{label, widgets:[…]} objects. Without it the widget renders an "
            "empty strip."
        )
    if len(raw) > _TABS_MAX_PANELS:
        raise ValidationError(
            f"{tool}: a `tabs` widget takes at most {_TABS_MAX_PANELS} panels, "
            f"not {len(raw)}. Split the page into real tabs instead."
        )

    import uuid as _uuid

    panels: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise ValidationError(
                f"{tool}: `config.panels[{idx}]` must be an object with `label` "
                "and `widgets`."
            )
        label = str(entry.get("label") or "").strip()
        if not label:
            raise ValidationError(
                f"{tool}: `config.panels[{idx}]` requires `label` — the text on "
                "the panel's button."
            )
        specs = entry.get("widgets")
        if not isinstance(specs, list) or not specs:
            raise ValidationError(
                f"{tool}: panel '{label}' has no `widgets`. An empty panel is a "
                "button that shows nothing."
            )
        children: list[dict[str, Any]] = []
        for child_spec in specs:
            if not isinstance(child_spec, dict):
                raise ValidationError(
                    f"{tool}: every entry in panel '{label}'.widgets must be a "
                    "widget object."
                )
            child_type = str(child_spec.get("widget_type") or child_spec.get("type") or "").strip()
            if child_type in _TABS_FORBIDDEN_CHILDREN:
                raise ValidationError(
                    f"{tool}: `widget_type='{child_type}'` cannot go inside a "
                    "`tabs` panel — nesting is one level deep. Put it on the "
                    "page beside the tabs widget instead."
                )
            child, _ = await _build_widget(db, app_id, actor_id, child_spec, tool=tool)
            # Panels stack their children full-width; a child's own col_span
            # would be measured against a grid it isn't in.
            child["col_span"] = 4
            children.append(child)
        panels.append({
            "id": str(entry.get("id") or "").strip() or str(_uuid.uuid4()),
            "label": label,
            "widgets": children,
        })
    return panels


async def _build_widget(
    db: AsyncSession, app_id: str, actor_id: str | None, spec: dict, *, tool: str,
) -> tuple[dict[str, Any], int]:
    """Turn a loose widget spec into the canonical widget the renderer reads.

    The renderer only understands `{id, type, title, source_id, col_span,
    row_height, config}` with a RESOLVED `source_id`. Models reliably write the
    tool's own vocabulary instead — `widget_type` + `source_name` — so both
    `add_dashboard_widget` (one widget) and `update_dashboard_layout` (a whole
    page) normalise through here. Returns (widget, col_span); the caller uses
    col_span to decide row packing.

    Raises rather than guessing: a widget whose source can't be resolved would
    render as an empty box, which reads to the user as a broken page.
    """
    import uuid as _uuid

    widget_type, col_span, row_height = _validate_widget_shape(spec, tool=tool)
    # Resolve the source resource for widget types that need one. count and
    # link widgets carry their source inline in `config`, NOT as a top-level
    # source_id — pre-resolve the table_id from source_name for count widgets
    # so the KPI tile actually renders a number.
    source_name = (spec.get("source_name") or "").strip()
    widget_config: dict = dict(spec.get("config") or {})
    # Navigation keys first: they are valid on any widget type and resolving
    # them here means every branch below gets them for free.
    await _resolve_drill_target(db, app_id, widget_config, tool=tool)
    await _resolve_record_page(db, app_id, widget_config)
    # Role gating + auto-refresh, also valid on any widget type.
    await _normalise_widget_visibility(db, app_id, widget_config, tool=tool)
    if widget_type == "count":
        if not source_name and not widget_config.get("count_table_id"):
            raise ValidationError(
                f"{tool}: `widget_type='count'` requires "
                "`source_name` (a table) so the KPI tile knows what to "
                "count. Without it the widget renders 'Not configured'."
            )
        if source_name:
            widget_config["count_table_id"] = await _resolve_table_id_by_name(
                db, app_id, source_name,
            )
        widget_config.setdefault("count_source_type", "table")
        # The tool documents `filters` (the key a stat_group tile uses), but the
        # KPI renderer reads `count_filters`; left as `filters` they were
        # silently ignored and the tile showed the unfiltered count.
        if "filters" in widget_config:
            flt = widget_config.pop("filters")
            if flt:
                if not isinstance(flt, list) or not all(isinstance(f, dict) and f.get("col") for f in flt):
                    raise ValidationError(
                        f"{tool}: count `filters` must be a list of "
                        "{col, op, value} objects."
                    )
                widget_config.setdefault("count_filters", flt)
        _validate_stat_aggregate(widget_config, tool=tool, where="`config`")
        source_id = ""  # count widgets ignore the top-level source_id
        resolved_title = spec.get("title") or source_name
    elif widget_type == "section":
        # Section widgets embed a reusable AI-built block. Resolve the section
        # by name and store its id in config.section_id (the renderer reads it
        # from there, mirroring how count stores count_table_id).
        if not source_name and not widget_config.get("section_id"):
            raise ValidationError(
                f"{tool}: `widget_type='section'` requires "
                "`source_name` (the Section's name). Create it first via "
                "ai_builder.create_section."
            )
        if source_name:
            widget_config["section_id"] = await _resolve_section_id_by_name(
                db, app_id, source_name,
            )
        source_id = ""  # section widgets carry their source in config.section_id
        resolved_title = spec.get("title") or source_name
    elif widget_type in _COMPOSED_WIDGET_TYPES:
        # Sources live inside config (several of them, for a KPI strip), so
        # there is nothing to put in source_id.
        await _resolve_composed_config(
            db, app_id, widget_type, widget_config, source_name, tool=tool,
        )
        source_id = ""
        resolved_title = spec.get("title") or source_name or widget_type.replace("_", " ").title()
    elif widget_type == "chart" and widget_config.get("chart_spec"):
        # Inline chart: no Report row, so nothing to resolve a source_id from.
        if not isinstance(widget_config["chart_spec"], dict):
            raise ValidationError(
                f"{tool}: `config.chart_spec` must be an object, not "
                f"{type(widget_config['chart_spec']).__name__}."
            )
        widget_config["chart_spec"] = await _normalise_chart_spec(
            db, app_id, dict(widget_config["chart_spec"]), tool=tool,
        )
        source_id = ""
        resolved_title = spec.get("title") or "Chart"
    elif widget_type == "tabs":
        widget_config["panels"] = await _build_tab_panels(
            db, app_id, actor_id, widget_config.get("panels"), tool=tool,
        )
        source_id = ""
        resolved_title = spec.get("title") or ""
    elif widget_type == "action":
        # A button that runs a workflow. The workflow is named in `config`
        # (like a drill target) rather than in source_name, because an action
        # is not a view OF the workflow — the workflow is what it does.
        workflow_name = str(
            widget_config.pop("workflow", "") or spec.get("source_name") or ""
        ).strip()
        if not workflow_name and not widget_config.get("workflow_id"):
            raise ValidationError(
                f"{tool}: `widget_type='action'` requires "
                "`config.workflow` (the name of the workflow the button runs). "
                "A button with nothing behind it renders disabled."
            )
        if workflow_name:
            widget_config["workflow_id"] = await _resolve_workflow_id_by_name(
                db, app_id, workflow_name,
            )
        source_id = ""  # the workflow id lives in config, like count_table_id
        resolved_title = spec.get("title") or ""
    elif widget_type == "agent":
        # An agent widget with no agent behind it renders a chat box that 404s
        # on the first message — which is exactly what shipped while this shared
        # the `link` branch and took `source_id` verbatim. The agent is named
        # the way every other builder key is named, and the call is rejected if
        # the name doesn't resolve.
        agent_name = str(
            source_name or widget_config.pop("agent", "") or ""
        ).strip()
        source_id = (spec.get("source_id") or "").strip()
        if not source_id:
            if not agent_name:
                raise ValidationError(
                    f"{tool}: `widget_type='agent'` requires `source_name` "
                    "(the NAME of the agent the chat box talks to). Without "
                    "one the widget renders a chat box that fails on the "
                    "first message. Call ai_builder.create_agent first if the "
                    "app has no agent yet."
                )
            source_id = await _resolve_agent_id_by_name(db, app_id, agent_name)
        else:
            # An id passed by hand still has to belong to this app, or the
            # widget is a cross-tenant link that 404s at render time.
            from sqlalchemy import select as _sel
            from app.models.agent import Agent as _Agent
            owned = (await db.execute(
                _sel(_Agent).where(_Agent.id == source_id, _Agent.app_id == app_id)
            )).scalar_one_or_none()
            if not owned:
                raise NotFoundError(
                    f"{tool}: agent id '{source_id}' does not exist in this "
                    "app. Pass `source_name` with the agent's NAME instead — "
                    "the handler resolves it."
                )
        resolved_title = spec.get("title") or source_name or "Agent"
    elif widget_type == "link":
        await _resolve_link_target(
            db, app_id, widget_config, source_name, tool=tool,
            replay=bool(str(spec.get("id") or "").strip()),
        )
        source_id = (spec.get("source_id") or "").strip()
        resolved_title = spec.get("title") or ""
    elif widget_type in _LAYOUT_WIDGET_TYPES:
        # Layout primitives have nothing to resolve — everything they render
        # lives in config. Validate that it is actually there, since a text
        # widget with no text and an image with no URL are invisible on the
        # page and look like the tool silently did nothing.
        if widget_type == "text" and not str(widget_config.get("text") or "").strip():
            raise ValidationError(
                f"{tool}: `widget_type='text'` requires "
                "`config.text` (the copy to show). Without it the widget "
                "renders blank."
            )
        if widget_type == "rich_text" and not str(widget_config.get("rich_text") or "").strip():
            raise ValidationError(
                f"{tool}: `widget_type='rich_text'` requires "
                "`config.rich_text` (Markdown-style copy: paragraphs, `-` "
                "bullets, `#` headings, **bold**, [links](https://…))."
            )
        if widget_type == "image" and not str(widget_config.get("image_url") or "").strip():
            raise ValidationError(
                f"{tool}: `widget_type='image'` requires "
                "`config.image_url` (a publicly reachable URL). Without it "
                "the widget renders an empty placeholder."
            )
        source_id = ""
        # A divider's title is an optional label printed on the rule and a
        # spacer has nothing to print at all, so neither falls back to a
        # placeholder the way a link does — an unasked-for "Divider" caption
        # is worse than no caption.
        resolved_title = spec.get("title") or ""
    elif not source_name and (spec.get("source_id") or "").strip():
        # Canonical spec being replayed (e.g. a reorganize of the page as it
        # was read back): the source is already resolved, so trust it.
        source_id = str(spec["source_id"]).strip()
        resolved_title = spec.get("title") or "Widget"
    else:
        source_id, resolved_title = await _resolve_widget_source_id(
            db, app_id, widget_type, source_name, actor_id=actor_id,
        )
    # Deferred until here on purpose: the widget's own table is only known once
    # the branch above has resolved source_id / *_table_id, and the check needs
    # both sides.
    await _validate_record_page_target(
        db, widget_type, widget_config, source_id, tool=tool,
    )

    if widget_type in _LAYOUT_WIDGET_TYPES or widget_type in ("action", "link"):
        # Empty is a legitimate title here — see the branch above. `action` and
        # `link` join them because a button carries its label on its face; a
        # title bar over it would say the same thing twice.
        title = (spec.get("title") or resolved_title or "").strip()
    else:
        title = (spec.get("title") or resolved_title or "Widget").strip()

    widget = {
        # Keep the id on a replayed widget so a reorganize moves it rather than
        # replacing it.
        "id": str(spec.get("id") or "").strip() or str(_uuid.uuid4()),
        "type": widget_type,
        "title": title,
        "source_id": source_id,
        "col_span": col_span,
        "row_height": row_height,
    }
    if widget_config:
        widget["config"] = widget_config
    return widget, col_span


@register("ai_builder.add_dashboard_widget")
async def add_dashboard_widget(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Attach a widget to an existing dashboard. Call this AFTER create_report /
    create_form / create_table for each piece of content the dashboard should
    show. Without this, dashboards stay empty even when reports exist.

    Auto-packs widgets into rows of 4 columns: each new widget tries to fit
    in the last row of the target tab first (so a row of 4 KPIs ends up
    side-by-side), and only starts a new row when there isn't room. The
    default `col_span` is per-widget-type — count widgets default to 1
    (KPI tiles), charts / forms to 2 (half-width), tables / kanbans /
    schedules to 4 (full width). Override with an explicit `col_span` when
    you want a specific layout.

    input_data:
      dashboard_name – required
      widget_type    - required: form | report | data_grid | kanban | schedule |
                        chart | map | timesheet | link | count | agent |
                        section | text | rich_text | divider | spacer | image |
                        stat_group | progress | list | activity | filter_bar |
                        tabs
                        (to show a table, pass widget_type='data_grid' with the
                        TABLE name as source_name — a grid is auto-created over
                        it; 'stat' is accepted as an alias for 'count')
      source_name    – required for everything except 'link'/'agent' and the
                        layout primitives (text/divider/spacer/image, which
                        have no data source). For widget_type='count', use
                        the *table* name as the source — the handler stores
                        it in config.count_table_id so the KPI tile actually
                        shows a number.
      title          – optional widget title (defaults to source_name).
                        For count widgets, this is the KPI label shown
                        below the number ("Open Deals", "Total Customers").
                        For a divider it is an optional label printed on the
                        rule; text/spacer/image ignore it.
      col_span       – optional 1 | 2 | 3 | 4. Defaults per widget_type.
      width          – optional 'full' | 'three-quarters' | 'two-thirds' |
                        'half' | 'one-third' | 'one-quarter'. The ONLY way to
                        build an UNEQUAL row. `col_span` cuts a row into equal
                        slices; `width` says how much of the row THIS widget
                        takes, and consecutive widgets pack together until the
                        row is full. So a wide chart with a narrow list beside
                        it is two calls, width='two-thirds' then
                        width='one-third'. Widths apply from tablet width up;
                        on a phone every cell stacks full-width. A row is
                        either equal slots or widths — a `width` widget never
                        joins a row built with `col_span`, and vice versa, so
                        give every widget in a row a width or none of them.
      tab_label      – optional tab to append into (default 'Overview' /
                        creates the tab if missing).
      row_height     – optional 'auto' | 'short' | 'tall' | 'full' (default
                        'auto'). 'short' (320px) and 'tall' (640px) are exact
                        heights whose content scrolls; 'full' grows into the
                        page. A self-sized widget — count, stat_group, text,
                        rich_text, progress, divider, spacer, image — ignores
                        all of them at render time.
      config         – optional extra widget config merged into widget.config.
                        Most widgets don't need this — counts pull
                        count_table_id from source_name automatically.
                        Master-detail keys (usually set for you by
                        create_record_page):
                          • data_grid widgets: `record_page_id` – id of the
                            record page a row opens. Adds an "open record"
                            affordance to each row that navigates to that
                            page with ?record=<row id>.
                          • form widgets: `record_source: "url"` – the form
                            loads the record named by the page's ?record=
                            query param instead of starting blank. This is
                            what makes a form widget behave as a record page.
                        Appearance keys, valid on every widget type:
                          • chrome: 'none' | 'header' – a title bar. Widgets
                            carry none by default; ask for 'header' only when
                            a widget needs a label its content doesn't already
                            give. Visualisations (chart, map, kanban, schedule,
                            timesheet) and the collection widgets (list,
                            activity, progress) are the exception: they default
                            to 'header', so give each one a `title` naming the
                            measure ('Deals by Stage').
                          • frame: 'card' | 'outline' | 'filled' | 'none' –
                            the surface a widget sits on. Visualisations,
                            list / activity / progress and `count` KPI tiles
                            are on the theme's CARD surface BY DEFAULT, so
                            they read as tiles rather than as ink loose on the
                            page; everything else defaults to 'none'. Pass
                            frame:'none' to opt one out. 'outline' is a border
                            with no fill, 'filled' a tint with no border.
                          • border_color / bg_color: a hex. border_color draws
                            the frame in that colour, bg_color tints the
                            background (applied at low alpha for you, so pass
                            the full-strength brand hex). Either key implies a
                            frame, so no separate `frame` is needed.
                          • pad: 'none' | 'sm' | 'md' | 'lg'
                          • align: 'left' | 'center' | 'right'
                          • icon: a lucide icon name; accent: a hex colour.
                          • visible_to_roles: a list of role NAMES. The widget
                            is HIDDEN from everyone else, and a row whose
                            widgets are all hidden collapses. ⚠️ It HIDES, it
                            does NOT SECURE: the same rows stay readable
                            through the table, a saved view and the API. Use
                            table / field / row permissions for access
                            control. Org admins and the 'Admin' role always
                            see everything. Unknown role names are rejected.
                          • refresh_seconds: re-read this widget's data every
                            N seconds (minimum 15 — anything lower is raised).
                            Polling pauses while the browser tab is hidden.
                            Set it on `layout.refresh_seconds` via
                            update_dashboard_layout instead to make it the
                            default for the WHOLE page, which is what a
                            wallboard actually wants.
                        Per-type keys:
                          • text: `text` (required, plain text — a blank line
                            starts a new paragraph; HTML is NOT rendered),
                            `text_secondary`, `text_variant`: 'title' |
                            'heading' | 'subheading' | 'body' | 'caption'.
                          • image: `image_url` (required, a publicly reachable
                            URL — app attachments need a login and will not
                            load in a published portal), `image_fit`:
                            'contain' | 'cover', `image_height` (px),
                            `image_rounded`.
                          • divider / spacer: `pad` sets the space they take.
                          • count: `stat_size`: 'sm' | 'md' | 'lg',
                            `stat_format`: 'number' | 'compact' | 'currency' |
                            'percent' ('compact' → "12.4K", which keeps a
                            4-up KPI row on one line), `stat_caption` (static
                            helper text), plus `icon` / `accent`. A count tile
                            is not limited to counting: `aggregate`: 'sum' |
                            'avg' | 'min' | 'max' with `measure` (the numeric
                            column) makes it a total or an average, and
                            `filters`: [{col, op, value}] narrows the rows it
                            reads.
                          • chart: `chart_spec` (preferred over a separate
                            Report) = {table, group_by, aggregate, measure,
                            type: 'bar' | 'bar_horizontal' | 'line' | 'area' |
                            'pie' | 'donut' | 'radar' | 'funnel' | 'gauge',
                            format, currency, x_label, y_label, target}.
                            'funnel' is the stages sorted descending with the
                            drop-off between each; 'gauge' is one number
                            against `target`.
                            Four more keys live inside `chart_spec`:
                              – `split_by`: a SECOND field drawn as its own
                                series inside each category ('revenue by month
                                split_by region'). Bar / line / area only; pie,
                                donut, radar, funnel and gauge ignore it.
                              – `stacked`: true stacks those series into one
                                bar instead of standing them side by side.
                                Stack when the total matters as much as the
                                split. No effect without `split_by`.
                              – `sort`: 'value_desc' (default) | 'value_asc' |
                                'label_asc' | 'label_desc'. Use 'label_asc'
                                for anything with a natural order — months,
                                stages, sizes.
                              – `limit`: how many categories to keep. DEFAULTS
                                TO 20 and truncates silently, so a field with
                                60 values charts 20 of them and says nothing.
                            `group_by`, `measure` and `split_by` must name real
                            columns on that table; the call is rejected, naming
                            the real ones, if they don't.
                          • stat_group / progress: `stats` / `progress_items` =
                            [{label, table, aggregate, measure, filters,
                            target, format, icon, accent}] — one entry per
                            tile or bar, each reading its own table.
                          • list / activity: `list_title_field`,
                            `list_meta_field`, `list_badge_field`,
                            `list_date_field`, `list_sort_field`,
                            `list_sort_dir`, `list_limit` — all optional; the
                            handler picks sensible columns off the table.
                          • filter_bar: source_name is the TABLE its controls
                            filter (stored as `filter_table_id`); optional
                            `filter_fields`: [column names]. It publishes into
                            the page's cross-filter bus, so every widget over
                            that table narrows together.
                          • tabs: `panels`: [{label, widgets: [ {widget_type,
                            source_name, title, config}, … ]}]. Each child is
                            built through this same handler; max 6 panels, and
                            a panel may not hold another `tabs` or a
                            `section`.
                          • link: a navigation button. `link_type`: 'page'
                            (default; `target_page` = a page NAME) | 'back'
                            (history back; optional `target_page` is the
                            fallback when there is none) | 'url'
                            (`target_url`). Plus `button_label`,
                            `button_variant`.
                        Drill-down keys — these take NAMES, which the handler
                        resolves to ids:
                          • chart / kanban / count: `drill_page` (a page name)
                            or `drill_grid` (a data grid name). On a chart or
                            board the clicked slice carries its filter into the
                            target; on a count tile the whole tile becomes the
                            link.
                          • data_grid / list / activity / kanban:
                            `record_page` — each row opens that record page
                            with ?record=<row id>.
      force_new_row  – optional bool. When true, always starts a new row
                        instead of trying to pack into the last one. Use
                        this to break visual groupings (e.g. a row of KPIs
                        followed by a separate row of charts).
      position       – optional 'bottom' (default) | 'top'. 'top' puts the
                        widget in its own row ABOVE everything already in the
                        tab — how a Back button goes onto a page that is
                        already built.
    """
    import uuid as _uuid
    from datetime import datetime as _dt
    from sqlalchemy import select
    from app.models.report import Dashboard

    dashboard_name = (input_data.get("dashboard_name") or "").strip()
    widget_type = (input_data.get("widget_type") or "").strip()
    if not dashboard_name or not widget_type:
        raise ValidationError(
            "add_dashboard_widget requires `dashboard_name` and `widget_type`."
        )
    # Shape errors are free to detect, so report them before anything touches
    # the database.
    _validate_widget_shape(input_data, tool="add_dashboard_widget")

    dashboard = (await db.execute(
        select(Dashboard).where(
            Dashboard.app_id == app_id, Dashboard.name == dashboard_name
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(
            f"Dashboard '{dashboard_name}' not found in this app. "
            "Create it first via create_dashboard."
        )

    # After the page lookup: resolving a data_grid source can auto-create a
    # grid, which shouldn't happen for a page that doesn't exist.
    widget, col_span = await _build_widget(
        db, app_id, actor_id, input_data, tool="add_dashboard_widget",
    )
    widget_type = widget["type"]
    source_id = widget["source_id"]

    # Read + merge the existing layout. When no tabs exist yet, bootstrap with
    # the REQUESTED tab name (or "Overview" if the caller didn't specify one) —
    # NEVER auto-create a literal "Overview" tab alongside a different
    # requested tab, otherwise the first call leaves an empty Overview sitting
    # next to the populated one.
    layout: dict = dict(dashboard.layout or {})
    tabs = list(layout.get("tabs") or [])
    target_label = (input_data.get("tab_label") or "").strip() or "Overview"
    if not tabs:
        tabs = [{"id": str(_uuid.uuid4()), "label": target_label, "rows": []}]

    target_tab = next((t for t in tabs if (t.get("label") or "") == target_label), None)
    if target_tab is None:
        target_tab = {"id": str(_uuid.uuid4()), "label": target_label, "rows": []}
        tabs.append(target_tab)
    if "rows" not in target_tab or target_tab["rows"] is None:
        target_tab["rows"] = []

    # Layout model: the dashboard renderer reads `row.columns` to lay out a
    # CSS grid of that many equal slots, and each cell occupies one slot
    # (the widget's own col_span is overridden to 4 before render). So the
    # ONLY thing that controls a widget's effective width is `row.columns`
    # vs. the number of cells in the row:
    #   row.columns=1, 1 cell  → cell is full-width
    #   row.columns=4, 4 cells → 4 cells share the row, each 1/4 wide
    #   row.columns=4, 1 cell  → cell is in the leftmost 1/4, 3/4 blank
    # We interpret col_span as a "max widgets per row" hint:
    #   col_span=4 → 1 widget per row (full-width)
    #   col_span=2 → 2 widgets per row (half-width)
    #   col_span=1 → 4 widgets per row (quarter-width, KPI tiles)
    target_capacity = max(1, 4 // col_span)

    # `width` opts this widget out of equal slots and into twelfths — the one
    # way to build "wide chart + narrow side list". The renderer switches a row
    # to a 12-column grid as soon as ANY cell in it carries a span, so the two
    # modes must not share a row; the packing rules below keep them apart.
    span = _cell_span(input_data, tool="add_dashboard_widget")

    position = str(input_data.get("position") or "bottom").strip().lower()
    if position not in ("top", "bottom"):
        raise ValidationError(
            "add_dashboard_widget: `position` must be 'top' or 'bottom'."
        )
    force_new_row = bool(input_data.get("force_new_row", False))
    last_row = target_tab["rows"][-1] if target_tab["rows"] else None

    can_pack = False
    if position == "top":
        # Its own row above everything, never packed: a Back button or a
        # page-level banner added to a page that is already built.
        pass
    elif last_row and not force_new_row:
        existing_cells = last_row.get("cells") or []
        existing_spans = [int(c.get("span") or 0) for c in existing_cells]
        if span:
            # Twelfths: pack while the row has room, and only alongside cells
            # that are themselves in twelfths. Dropping a spanned cell into a
            # row of unspanned ones would flip that row to a 12-column grid,
            # where the cells already there fall back to an equal share and the
            # total overflows.
            if existing_cells and all(existing_spans):
                can_pack = 12 - sum(existing_spans) >= span
        elif 0 < len(existing_cells) < target_capacity:
            # Only pack siblings that share the same col_span hint —
            # otherwise mixing a chart (col_span=4) into a row of count
            # tiles (col_span=1) would make the chart render at 1/4 width.
            # A row already in twelfths is off limits for the same reason.
            same_hint = all(
                int((c.get("widget") or {}).get("col_span") or 4) == col_span
                for c in existing_cells
            )
            if same_hint and not any(existing_spans):
                can_pack = True

    cell: dict[str, Any] = {"id": str(_uuid.uuid4()), "widget": widget}
    if span:
        cell["span"] = span

    if can_pack:
        last_row.setdefault("cells", []).append(cell)
        # Row's `columns` must equal cell count so each cell gets an equal slot.
        # In the twelfths case the renderer reads the spans instead, but columns
        # still has to match for the fallback share of any future unspanned cell.
        last_row["columns"] = len(last_row["cells"])
        target_row_id = last_row["id"]
    else:
        new_row = {
            "id": str(_uuid.uuid4()),
            # New row starts with 1 cell → 1-column grid (full-width).
            # Subsequent packs into this row bump columns to match cell count.
            "columns": 1,
            "cells": [cell],
        }
        if position == "top":
            target_tab["rows"].insert(0, new_row)
        else:
            target_tab["rows"].append(new_row)
        target_row_id = new_row["id"]
    layout["tabs"] = tabs

    dashboard.layout = layout
    dashboard.updated_at = _dt.utcnow()
    # JSON columns aren't mutation-tracked unless wrapped in MutableDict. Our
    # shallow-copy + nested-mutation pattern means SQLAlchemy's change detector
    # can't see the new widget — flag the column dirty explicitly so the
    # UPDATE actually persists every call after the first.
    from sqlalchemy.orm.attributes import flag_modified as _flag_modified
    _flag_modified(dashboard, "layout")
    await db.commit()
    await db.refresh(dashboard)

    unwidgeted = await _unwidgeted_resources(db, app_id, dashboard)

    # A record page made by hand (a form widget reading ?record=) is where
    # that table's rows open: every form's child grid of that table that has
    # no target yet now drills into it.
    rows_drill_from: list[str] = []
    if widget_type == "form" and (widget.get("config") or {}).get("record_source") == "url" and source_id:
        from app.models.form import Form as _Form
        page_form = await db.get(_Form, source_id)
        if page_form is not None:
            rows_drill_from = await _point_child_grids_at(db, app_id, page_form.table_id, dashboard.id)

    result: dict[str, Any] = {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "widget_id": widget["id"],
        "widget_type": widget_type,
        "source_id": source_id,
        "tab_label": target_label,
        "row_id": target_row_id,
        "col_span": col_span,
        "unwidgeted_count": len(unwidgeted),
    }
    if rows_drill_from:
        result["rows_drill_from"] = rows_drill_from
    if unwidgeted:
        # Server-side nudge so Claude can't stop after one widget thinking
        # the page is complete. Lists every report/form/table in this app
        # that doesn't yet have a widget pointing at it on THIS dashboard.
        result["unwidgeted_resources"] = unwidgeted
        result["hint"] = (
            f"{len(unwidgeted)} resources in this app are not yet on the "
            f"'{dashboard.name}' page. Call add_dashboard_widget for each "
            "that belongs on this page before telling the user it's complete."
        )
    return result


def _iter_widgets(dashboard: Any) -> Iterator[tuple[int, dict]]:
    """Every placed widget on a page, as `(row_index, widget)`.

    `row_index` runs over rows in document order across all tabs, so row 0 is
    what the page opens with — which is the only thing some checks care about.
    Cells without a widget are skipped; an empty cell is spacing, not content.
    """
    row_index = 0
    for tab in (dashboard.layout or {}).get("tabs", []) or []:
        for row in tab.get("rows", []) or []:
            for cell in row.get("cells", []) or []:
                widget = (cell or {}).get("widget") or {}
                if widget:
                    yield row_index, widget
            row_index += 1


def _widget_sources(dashboard: Any) -> set[str]:
    """Every resource id this page's widgets point at — each `source_id` plus
    the table ids that sourceless-but-data-backed widgets carry in `config`.

    Shared by `_unwidgeted_resources` (one page) and `audit_app` (every page).
    A key missing from this walk under-reports in both directions: the per-page
    caller is told a table "is not yet on the page" and adds a second,
    redundant widget for something already shown, and the app-wide caller calls
    a table unreachable when a KPI tile has been counting it all along.
    """
    used_ids: set[str] = set()
    for _row_index, w in _iter_widgets(dashboard):
        sid = (w.get("source_id") or "").strip()
        if sid:
            used_ids.add(sid)
        cfg = w.get("config") or {}
        for key in ("count_table_id", "list_table_id"):
            tid = str(cfg.get(key) or "").strip()
            if tid:
                used_ids.add(tid)
        spec_tid = str((cfg.get("chart_spec") or {}).get("table_id") or "").strip()
        if spec_tid:
            used_ids.add(spec_tid)
        for key in ("stats", "progress_items"):
            for item in cfg.get(key) or []:
                if isinstance(item, dict):
                    tid = str(item.get("table_id") or "").strip()
                    if tid:
                        used_ids.add(tid)
    return used_ids


async def _unwidgeted_resources(
    db: AsyncSession, app_id: str, dashboard: Any,
) -> list[dict[str, str]]:
    """Return reports/forms/tables in this app whose ids don't appear as a
    widget source on this dashboard. Used by add_dashboard_widget to give
    Claude a server-checked todo list so it can't claim the page is done
    after one widget.

    Child tables already surfaced as a tab on a record page (i.e. their grid
    is in some form's `data_grid_attachments`) are NOT reported — otherwise
    this todo list would talk the model into rebuilding each child as a
    top-level screen, which is exactly the flat layout record pages exist to
    replace.
    """
    from sqlalchemy import select as _select
    from app.models.data_grid import DataGrid
    from app.models.form import Form
    from app.models.report import Report
    from app.models.table import Table

    used_ids = _widget_sources(dashboard)

    out: list[dict[str, str]] = []
    reports = (await db.execute(
        _select(Report).where(Report.app_id == app_id)
    )).scalars().all()
    for r in reports:
        if r.id not in used_ids:
            out.append({"kind": "report", "name": r.name, "report_type": r.report_type})
    forms = (await db.execute(
        _select(Form).where(Form.app_id == app_id)
    )).scalars().all()
    for f in forms:
        if f.id not in used_ids:
            out.append({"kind": "form", "name": f.name})

    # Tables whose grid is attached to a form as a child tab are already
    # reachable from that form's record page.
    attached_grid_ids: set[str] = set()
    for f in forms:
        for att in (f.data_grid_attachments or []):
            gid = (att or {}).get("data_grid_id")
            if gid:
                attached_grid_ids.add(gid)
    child_table_ids: set[str] = set()
    if attached_grid_ids:
        child_table_ids = {
            tid for tid in (await db.execute(
                _select(DataGrid.table_id).where(DataGrid.id.in_(attached_grid_ids))
            )).scalars().all() if tid
        }

    # Org-wide: a table owned by a sibling app is just as navigable from here,
    # so it belongs in the suggestions too.
    tables = await TableRepository(db).list_accessible_by_app(app_id)
    for t in tables:
        if t.id not in used_ids and t.id not in child_table_ids:
            out.append({"kind": "table", "name": t.name})
    return out


def _set_layout_hidden(layout: dict, hidden: bool) -> None:
    """Write the page's nav-visibility flag the way the frontend reads it
    (`isPageHidden` in pageLayout.ts: present and `true`, or absent).

    `hidden` keeps a page out of navigation lists; it does NOT restrict access —
    the page still renders for anyone who follows a link to it.
    """
    if hidden:
        layout["hidden"] = True
    else:
        layout.pop("hidden", None)


@register("ai_builder.create_dashboard")
async def create_dashboard(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a dashboard/page — a container that arranges reports as widgets.

    input_data:
      name         – required (page display name)
      description  – optional
      layout       – optional dict describing widget placement
      hidden       – optional bool. Keeps the page out of the portal's
                     sidebar / tabs; it is still reachable from a link button,
                     a drill-down or a record target. Only for DETAIL screens
                     (record pages, drill targets) — main screens stay in the
                     sidebar, which is the app's menu.
    """
    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("create_dashboard requires `name`.")
    layout = dict(input_data.get("layout") or {})
    if input_data.get("hidden") is not None:
        _set_layout_hidden(layout, bool(input_data["hidden"]))

    if not input_data.get("force_duplicate"):
        from app.models.report import Dashboard as _Dashboard
        warning = await _check_duplicate_name(
            db, _Dashboard, name,
            kind="page",
            update_hint=(
                "use ai_builder.add_dashboard_widget / remove_dashboard_widget "
                "to edit content, or update_dashboard_icon to change the icon"
            ),
            app_id=app_id,
        )
        if warning:
            return warning

    report_service = ReportService(db)
    dashboard = await report_service.create_dashboard(
        app_id=app_id,
        data=DashboardCreate(
            name=name,
            description=input_data.get("description") or None,
            layout=layout,
        ),
        actor_id=actor_id,
    )

    unwidgeted = await _unwidgeted_resources(db, app_id, dashboard)
    result: dict[str, Any] = {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "unwidgeted_count": len(unwidgeted),
    }
    if unwidgeted:
        result["unwidgeted_resources"] = unwidgeted
        result["hint"] = (
            f"You just created an empty page. {len(unwidgeted)} reports/forms/"
            "tables in this app are not yet widgeted. Call add_dashboard_widget "
            "for each one that belongs on this page — a page with zero or one "
            "widget looks broken to the user."
        )
    return result


@register("ai_builder.create_section")
async def create_section(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a reusable AI-built UI Section and generate its HTML/CSS/JS.

    Use this ONLY when the default widgets (form / report / data_grid / chart /
    kanban / etc.) cannot deliver the requested functionality — a Section is a
    fully custom, schema-aware block (sandboxed iframe + Pike SDK with default
    table CRUD). After creating it, embed it on a page with
    add_dashboard_widget(widget_type='section', source_name=<the section name>).

    input_data:
      name   – required (section display name)
      prompt – required (natural-language description of the UI to generate)
    """
    from app.schemas.section import SectionCreate, SectionUpdate
    from app.services.custom_page_service import CustomPageService
    from app.services.section_service import SectionService

    name = (input_data.get("name") or "").strip()
    prompt = (input_data.get("prompt") or "").strip()
    if not name or not prompt:
        raise ValidationError("create_section requires `name` and `prompt`.")

    service = SectionService(db)
    section = await service.create_section(
        app_id=app_id, data=SectionCreate(name=name), actor_id=actor_id,
    )
    # Buffered generation (no streaming inside the agent loop) — populate content.
    # `variant="section"` keeps the generator from wrapping the block in `pk-page`
    # and printing a title the embedding widget card already shows.
    content = await CustomPageService(db).generate(
        app_id=app_id, actor_id=actor_id, prompt=prompt, current_content=None,
        variant="section",
    )
    content["ai_prompt"] = prompt
    await service.update_section(
        section.id, SectionUpdate(content=content), actor_id=actor_id,
    )
    return {
        "section_id": section.id,
        "section_name": section.name,
        "hint": (
            "Section created and generated. Embed it on a page with "
            f"add_dashboard_widget(widget_type='section', source_name='{section.name}')."
        ),
    }


# ── Published-portal chrome, stored on App.config["portal"] ────────────────
# Key names and bounds mirror frontend/src/pages/published/portalConfig.ts,
# which owns the defaults and does the reading. Nothing here is required: an
# app with no `portal` key renders the portal exactly as it always has.

_PORTAL_NAV_MODES = ("sidebar", "tabs", "none")
_PORTAL_SHELL_POSITIONS = ("top", "left")
_PORTAL_FLAGS = (
    "show_search", "show_notifications", "show_ai_chat",
    "show_theme_toggle", "show_all_apps", "show_version_badge",
    "show_breadcrumb",
)
_SHELL_SIZE_MIN, _SHELL_SIZE_MAX = 32, 320

# The portal's selectable themes, mirroring THEME_OPTIONS in
# frontend/src/components/layout/Topbar.tsx — which is the list the renderer
# actually honours. A test asserts the two agree: a name only on this side is
# one the agent can set and the portal then silently ignores, which is worse
# than refusing it, because the app looks built and reads wrong.
_PORTAL_THEMES = (
    "light", "lavender", "sky", "sage", "blush", "sand",
    "dark", "midnight", "ocean", "forest", "rose", "amber",
    "system",
)


async def _merge_portal_config(
    db: AsyncSession, app_id: str, patch: dict[str, Any],
) -> dict[str, Any]:
    """Merge `patch` into `App.config["portal"]`, commit, return the merged dict.

    Read-modify-write on a JSON column, so it preserves the app's other
    config keys (`offline_enabled`, `filter_chain`, …) and the portal keys
    this particular call doesn't mention.
    """
    from sqlalchemy import select
    from sqlalchemy.orm.attributes import flag_modified as _flag_modified
    from app.models.app import App

    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
    if not app:
        raise NotFoundError("App not found.")

    config = dict(app.config or {})
    portal = dict(config.get("portal") or {})
    portal.update(patch)
    config["portal"] = portal
    app.config = config
    _flag_modified(app, "config")
    await db.commit()
    return portal


async def _imported_page_source(
    db: AsyncSession, app_id: str, input_data: dict,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """For a page rebuilt from an attached HTML app: the app's original code (as
    the page to edit), the data-binding instructions for the generator, and the
    `source` marker stored on the page. Each dataset placeholder in the code is
    bound to the table it was loaded into, key by key."""
    import json as _json
    from app.services import html_app_import

    imp = await html_app_import.get_import(db, app_id=app_id, import_id=str(input_data["source_import_id"]))
    sources = input_data.get("data_sources") or []
    if not isinstance(sources, list):
        raise ValidationError("`data_sources` must be a list of {dataset, table_name, field_map?}.")
    by_var = {str(s.get("dataset") or "").strip(): s for s in sources if isinstance(s, dict)}
    missing = [d["var"] for d in imp.datasets or [] if d["var"] not in by_var]
    if missing:
        raise ValidationError(
            "Every dataset in the import needs a `data_sources` entry naming the table it was "
            f"loaded into. Missing: {', '.join(missing)}."
        )

    lines = [
        "DATA BINDINGS — each placeholder below stands where the original app had its data "
        "inline. Replace it with live rows from Pike (all of them, paged with Pike.queryAll), "
        "rebuilt into the ORIGINAL object shape so the rest of the code works unchanged:",
    ]
    for ds in imp.datasets or []:
        src = by_var[ds["var"]]
        table_name = str(src.get("table_name") or "").strip()
        table_id = await _resolve_table_id_by_name(db, app_id, table_name)
        table = await TableRepository(db).get_by_id(table_id)
        mapping, skipped, type_by_name = await _dataset_field_mapping(
            db, table_id, table_name, ds, src.get("field_map"),
        )
        lines.append("")
        lines.append(
            f"- {html_app_import.PLACEHOLDER.format(name=ds['var'])} → table "
            f"\"{table.name}\" ({len(ds['rows'])} rows at import). Original key ← Pike field (type):"
        )
        for col in ds["columns"]:
            key = col["key"]
            if key in mapping:
                field = mapping[key]
                lines.append(f"    {key} ← {field} ({type_by_name[field]}); original values like "
                             + ", ".join(_json.dumps(v)[:40] for v in col.get("examples") or []))
        if skipped:
            lines.append(f"    Not stored in Pike (set to null): {', '.join(skipped)}")
        lines.append(f"  Original first row, for exact formats: {_json.dumps(ds['rows'][0], default=str)[:1500]}")
    source = {"kind": "html_import", "import_id": imp.id, "file": imp.source_name}
    return dict(imp.code or {}), "\n".join(lines), source


# Default instruction when an HTML app is rebuilt without extra asks.
_IMPORTED_PAGE_PROMPT = (
    "Rebuild this app as-is: same layout, styles and behaviour. Only replace its "
    "embedded data with live data from Pike as described in the DATA BINDINGS."
)


@register("ai_builder.create_custom_page")
async def create_custom_page(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a full-page custom (AI-built) page and generate its HTML/CSS/JS.

    A custom page is a STANDALONE page (it appears in the left nav / page list and
    fills the whole content area), as opposed to a Section which is an embeddable
    block placed inside a standard page via add_dashboard_widget. Both use the same
    sandboxed-iframe + Pike SDK technology (schema-aware, default table CRUD).

    Use a custom page when the user wants a whole bespoke page that the standard
    widget-based page builder can't express. Use create_section instead when the
    custom UI should be embedded alongside other widgets on a standard page.

    input_data:
      name    – required (page display name, shown in the nav)
      prompt  – required (natural-language description of the page to generate)
      variant – optional, "page" (default) or "shell". A SHELL is the published
                portal's own chrome: one page drawn as a fixed band above (or
                beside) every other page, whose job is branding and navigation.
                Use it only when the user asks for a portal-wide header, nav bar
                or branded frame — not for ordinary pages. Creating one also
                hides it from navigation and makes it the app's shell page, so
                no follow-up configure_portal call is needed.
      hidden  – optional bool. Keeps the page out of the portal's sidebar /
                tabs while leaving it reachable through Pike.navigate() or a
                link button — for a detail screen behind a button.
      source_import_id – optional. Rebuild an attached HTML app: the page starts
                from that app's ORIGINAL code (keeping its look) and the AI only
                rewires its embedded data to live Pike tables. `prompt` then
                carries extra instructions and may be omitted.
      data_sources – with source_import_id: [{dataset, table_name, field_map?}],
                one per dataset, naming the table it was loaded into
                (field_map as passed to load_html_dataset).
    """
    from app.schemas.report import DashboardCreate, DashboardUpdate
    from app.services.custom_page_service import CustomPageService

    name = (input_data.get("name") or "").strip()
    prompt = (input_data.get("prompt") or "").strip()
    imported = bool(input_data.get("source_import_id"))
    if not name or not (prompt or imported):
        raise ValidationError("create_custom_page requires `name` and `prompt`.")

    variant = (input_data.get("variant") or "page").strip().lower()
    if variant not in ("page", "shell"):
        raise ValidationError(
            f"create_custom_page: `variant` must be 'page' or 'shell', got '{variant}'."
        )
    if imported:
        if variant == "shell":
            raise ValidationError("An imported HTML app is built as a page, not a portal shell.")
        # Resolved before the page row exists, so a bad binding leaves no empty page behind.
        base_content, bindings, source = await _imported_page_source(db, app_id, input_data)
        prompt = prompt or _IMPORTED_PAGE_PROMPT

    if not input_data.get("force_duplicate"):
        from app.models.report import Dashboard as _Dashboard
        warning = await _check_duplicate_name(
            db, _Dashboard, name, kind="page",
            update_hint="open the page's AI builder to refine it",
            app_id=app_id,
        )
        if warning:
            return warning

    service = ReportService(db)
    dashboard = await service.create_dashboard(
        app_id=app_id,
        data=DashboardCreate(name=name, page_kind="custom"),
        actor_id=actor_id,
    )
    # Buffered generation — populate the page's HTML/CSS/JS.
    if imported:
        content = await CustomPageService(db).generate(
            app_id=app_id, actor_id=actor_id, prompt=f"{prompt}\n\n{bindings}",
            current_content=base_content, variant="import", target_id=dashboard.id,
        )
        content["source"] = source
    else:
        content = await CustomPageService(db).generate(
            app_id=app_id, actor_id=actor_id, prompt=prompt, current_content=None,
            variant=variant,
        )
    content["ai_prompt"] = prompt
    update = DashboardUpdate(page_kind="custom", custom_content=content)
    if variant == "shell" or input_data.get("hidden"):
        # A shell frames the other pages, so listing it as a destination would
        # let the user open it inside itself. `hidden` is the same flag the
        # pages list and the portal already honour.
        update.layout = {**(dashboard.layout or {}), "hidden": True}
    await service.update_dashboard(dashboard.id, update, actor_id=actor_id)

    if variant == "shell":
        await _merge_portal_config(db, app_id, {"shell_page_id": dashboard.id})
        return {
            "dashboard_id": dashboard.id,
            "dashboard_name": dashboard.name,
            "page_kind": "custom",
            "variant": "shell",
            "hint": (
                f"Shell page '{dashboard.name}' created and is now the published "
                "portal's chrome — it renders around every other page, hidden from "
                "navigation, and the portal's built-in navigation is off while it "
                "is set. Adjust its position/size, or clear it, with configure_portal."
            ),
        }
    return {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "page_kind": "custom",
        "hint": (
            f"Custom page '{dashboard.name}' created and generated. It already "
            "renders its own UI — do NOT call add_dashboard_widget on it (custom "
            "pages have no widget grid)."
        ),
    }


@register("ai_builder.update_section")
async def update_section(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Refine an EXISTING reusable Section's UI from a natural-language prompt.

    Find the section by name (call inspect_schema first to see the `sections`
    list), then describe the change — the AI edits the section's HTML/CSS/JS on
    top of its current content. Use this instead of create_section when a section
    of that name already exists.

    input_data:
      name   – required (existing section's display name)
      prompt – required (the change to apply, e.g. "add a status filter dropdown")
    """
    from app.schemas.section import SectionUpdate
    from app.services.custom_page_service import CustomPageService
    from app.services.section_service import SectionService

    name = (input_data.get("name") or "").strip()
    prompt = (input_data.get("prompt") or "").strip()
    if not name or not prompt:
        raise ValidationError("update_section requires `name` and `prompt`.")

    section_id = await _resolve_section_id_by_name(db, app_id, name)
    service = SectionService(db)
    section = await service.get_section(section_id)
    # Refine on top of current content (generate() applies edit blocks when
    # current_content is non-empty, else builds fresh).
    content = await CustomPageService(db).generate(
        app_id=app_id, actor_id=actor_id, prompt=prompt,
        current_content=section.content, variant="section", target_id=section_id,
    )
    content["ai_prompt"] = prompt
    # The agent rewrites sections unattended, so this is the path most likely to
    # replace something the user wanted to keep — snapshot it first.
    from app.services import ai_checkpoint_service
    await ai_checkpoint_service.record_auto(
        db, app_id=app_id, user_id=actor_id, resource_type="section",
        resource_id=section_id, prompt=prompt, content=section.content,
    )
    await service.update_section(section_id, SectionUpdate(content=content), actor_id=actor_id)
    return {
        "section_id": section_id,
        "section_name": section.name,
        "hint": f"Section '{section.name}' updated.",
    }


@register("ai_builder.update_custom_page")
async def update_custom_page(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Refine an EXISTING custom (AI-built) page's UI from a natural-language
    prompt. Find the page by name (it appears in inspect_schema's `custom_pages`
    list), then describe the change — the AI edits the page's HTML/CSS/JS on top
    of its current content.

    input_data:
      name    – required (existing custom page's display name)
      prompt  – required (the change to apply)
      variant – optional, "page" or "shell". Leave it out: the handler already
                knows which pages are the portal's shell and keeps refining them
                under the shell rules. Pass it only to override that.
      source_import_id / data_sources – optional, as in create_custom_page: rebuild
                this page from a newly attached version of the HTML app (the
                current content is checkpointed first).
    """
    from sqlalchemy import select
    from app.models.app import App
    from app.models.report import Dashboard
    from app.schemas.report import DashboardUpdate
    from app.services.custom_page_service import CustomPageService

    name = (input_data.get("name") or "").strip()
    prompt = (input_data.get("prompt") or "").strip()
    imported = bool(input_data.get("source_import_id"))
    if not name or not (prompt or imported):
        raise ValidationError("update_custom_page requires `name` and `prompt`.")

    dashboard = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == name)
    )).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(f"Page '{name}' not found in this app.")
    if getattr(dashboard, "page_kind", "standard") != "custom":
        raise ValidationError(
            f"Page '{name}' is a standard widget page, not a custom (AI-built) page. "
            "Use add_dashboard_widget / remove_dashboard_widget to change it."
        )

    variant = (input_data.get("variant") or "").strip().lower()
    if variant and variant not in ("page", "shell"):
        raise ValidationError(
            f"update_custom_page: `variant` must be 'page' or 'shell', got '{variant}'."
        )
    page_source = (dashboard.custom_content or {}).get("source") or {}
    if imported or (not variant and page_source.get("kind") == "html_import"):
        # A page rebuilt from an HTML app keeps its own styling; refining it
        # under the page rules would restyle it into pk-* components.
        variant = "import"
    if not variant:
        # Default from what the page actually IS. Refining the portal's shell
        # with the plain page prompt would tell the model to add a pk-page
        # wrapper and an <h1>, quietly breaking the chrome band.
        app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
        shell_id = ((app.config or {}).get("portal") or {}).get("shell_page_id") if app else None
        variant = "shell" if shell_id == dashboard.id else "page"

    service = ReportService(db)
    base_content = dashboard.custom_content
    if imported:
        base_content, bindings, page_source = await _imported_page_source(db, app_id, input_data)
        prompt = f"{prompt or _IMPORTED_PAGE_PROMPT}\n\n{bindings}"
    content = await CustomPageService(db).generate(
        app_id=app_id, actor_id=actor_id, prompt=prompt,
        current_content=base_content, variant=variant, target_id=dashboard.id,
    )
    if page_source:
        content["source"] = page_source
    content["ai_prompt"] = prompt
    # As in update_section — snapshot before the agent overwrites in place.
    from app.services import ai_checkpoint_service
    await ai_checkpoint_service.record_auto(
        db, app_id=app_id, user_id=actor_id, resource_type="dashboard",
        resource_id=dashboard.id, prompt=prompt, content=dashboard.custom_content,
    )
    await service.update_dashboard(
        dashboard.id,
        DashboardUpdate(page_kind="custom", custom_content=content),
        actor_id=actor_id,
    )
    return {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "hint": f"Custom page '{dashboard.name}' updated.",
    }


@register("ai_builder.create_workflow")
async def create_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a workflow AND its steps in one atomic call. Covers scheduled
    (cron), record-event, manual, and webhook triggers.

    **Pass `nodes` together with the trigger.** A workflow without steps is
    dead — it fires but does nothing — so the handler REQUIRES a non-empty
    `nodes` list for every trigger_type. There is no escape hatch. If you
    don't know what the workflow should actually do yet, ASK THE USER
    first; do NOT create a placeholder workflow with no actions.

    input_data:
      name             – required
      description      – optional
      table_name       – optional (required for record_created/record_updated/record_deleted)
      trigger_type     – required: 'manual' | 'record_created' | 'record_updated' |
                         'record_deleted' | 'scheduled' | 'webhook'
      trigger_config   – optional dict carrying trigger-type-specific config
      cron_expression  – required when trigger_type == 'scheduled' (e.g. '0 9 * * *')
      is_active        – optional bool (default true)
      nodes            – REQUIRED. Non-empty list of step dicts:
                         [{
                           "id": "n1",                   # local id; remapped to UUID
                           "node_type": "action",         # action|if_else|switch|loop|end
                           "label": "Send welcome email",
                           "action_type": "send_email",
                           "action_config": { "to": "...", "subject": "..." },
                           "next_step_id": null
                         }, ...]
      flow_graph       – optional raw React Flow state (safe to omit)
    """
    import structlog
    _log = structlog.get_logger(__name__).bind(
        tool="ai_builder.create_workflow",
        handler_version=BUILDER_HANDLERS_VERSION,
        app_id=app_id,
        actor_id=actor_id,
    )

    name = (input_data.get("name") or "").strip()
    trigger_type = (input_data.get("trigger_type") or "").strip()
    _log.info(
        "create_workflow.entry",
        name=name,
        trigger_type=trigger_type,
        nodes_count=len(input_data.get("nodes") or []) if isinstance(input_data.get("nodes"), list) else 0,
        input_keys=sorted(input_data.keys()),
    )
    if not name or not trigger_type:
        raise ValidationError("create_workflow requires `name` and `trigger_type`.")

    if not input_data.get("force_duplicate"):
        from app.models.workflow import Workflow as _Workflow
        warning = await _check_duplicate_name(
            db, _Workflow, name,
            kind="workflow",
            update_hint=(
                "use ai_builder.update_workflow / save_workflow_steps / "
                "add_workflow_trigger with the existing workflow_id"
            ),
            app_id=app_id,
        )
        if warning:
            return warning

    table_id: str | None = None
    table_name = (input_data.get("table_name") or "").strip()
    if table_name:
        table_id = await _resolve_table_id_by_name(db, app_id, table_name)

    cron_expression = input_data.get("cron_expression")
    if trigger_type == "scheduled" and not cron_expression:
        raise ValidationError(
            "create_workflow: scheduled triggers require a `cron_expression` "
            "(e.g. '0 9 * * *' for 9am daily)."
        )

    # Steps are REQUIRED for every trigger type — including 'manual'. A
    # button that does nothing is just as broken as a scheduled job that
    # does nothing. There is no escape hatch; if you don't know what the
    # workflow should do, don't create it yet.
    nodes_in = input_data.get("nodes")
    if not isinstance(nodes_in, list) or not nodes_in:
        raise ValidationError(
            "create_workflow requires a non-empty `nodes` list — a workflow "
            "without steps does nothing regardless of trigger_type. Pass "
            "nodes inline on the SAME call:\n"
            "  nodes=[{'id': 'n1', 'node_type': 'action', 'label': "
            "'Send welcome email', 'action_type': 'send_email', "
            "'action_config': {'to': '{{ record.email }}', 'subject': "
            "'Welcome'}}]\n"
            "If you don't know what the workflow should do yet, ASK THE "
            "USER first — don't create a placeholder."
        )
    parsed_nodes: list[WorkflowNodeIn] = []
    for raw in nodes_in:
        try:
            parsed_nodes.append(WorkflowNodeIn(**raw))
        except Exception as exc:
            raise ValidationError(f"create_workflow: bad node entry: {exc}")
    # Reject calls where every "step" is just an end-marker — same failure
    # mode as no steps at all.
    if all(getattr(n, "node_type", None) == "end" for n in parsed_nodes):
        raise ValidationError(
            "create_workflow: every node is 'end' — that's the same as no "
            "workflow at all. At least one node must be of node_type "
            "'action' / 'if_else' / 'switch' / 'loop'."
        )
    # Reject unknown action_types upfront — they'd be silently skipped by
    # the engine at run time.
    _validate_action_types(parsed_nodes)
    # Link Run Tool nodes to a real tool_id (the agent references tools by name).
    await _resolve_workflow_tool_nodes(db, app_id, parsed_nodes)

    workflow_service = WorkflowService(db)
    _log.info("create_workflow.entering_savepoint", parsed_nodes=len(parsed_nodes))

    # Wrap workflow creation + save_graph in a SAVEPOINT so they're atomic.
    # If save_graph fails for any reason, the workflow row gets rolled back
    # too — the database guarantee is "workflow exists ⇔ steps exist". Without
    # this, a mid-save crash would leave a stepless workflow committed at the
    # end of the request.
    async with db.begin_nested():
        workflow = await workflow_service.create_workflow(
            app_id=app_id,
            data=WorkflowCreate(
                name=name,
                description=input_data.get("description") or None,
                table_id=table_id,
                is_active=bool(input_data.get("is_active", True)),
                trigger_type=trigger_type,
                trigger_config=input_data.get("trigger_config") or {},
                cron_expression=cron_expression,
            ),
            actor_id=actor_id,
        )
        _log.info("create_workflow.workflow_row_created", workflow_id=workflow.id)
        # Synthesize a canvas-ready flow_graph from the agent's nodes if it
        # didn't supply one — the WorkflowBuilderPage reads flow_graph for
        # its React Flow canvas, so without this the workflow shows blank
        # even though the workflow_steps rows are persisted correctly.
        supplied_fg = input_data.get("flow_graph")
        if not (isinstance(supplied_fg, dict) and supplied_fg.get("nodes")):
            supplied_fg = _synthesize_flow_graph(parsed_nodes)
        await workflow_service.save_graph(
            workflow_id=workflow.id,
            nodes=parsed_nodes,
            flow_graph=supplied_fg,
            actor_id=actor_id,
        )
        _log.info("create_workflow.save_graph_returned", workflow_id=workflow.id)
        # Post-save verification: the workflow_steps table must have at
        # least one non-trigger step for this workflow id. If it doesn't,
        # something went wrong silently — raise so the savepoint rolls
        # back and the user sees a real error instead of an invisible
        # blank workflow.
        from sqlalchemy import func, select
        from app.models.workflow import WorkflowStep, WorkflowTrigger
        step_count = await db.scalar(
            select(func.count())
            .select_from(WorkflowStep)
            .where(
                WorkflowStep.workflow_id == workflow.id,
                WorkflowStep.node_type != "trigger",
            )
        )
        _log.info(
            "create_workflow.verify_step_count",
            workflow_id=workflow.id,
            step_count=step_count,
        )
        if not step_count:
            raise PikeException(
                code="WORKFLOW_STEPS_NOT_PERSISTED",
                message=(
                    "create_workflow: save_graph returned without persisting "
                    "any workflow_steps rows. This indicates a bug in the "
                    "step pipeline — the workflow row has been rolled back."
                ),
                status_code=500,
            )

        # Materialize a `workflow_triggers` row mirroring the primary trigger.
        # The legacy Workflow.trigger_type / .table_id fields drive the engine,
        # but the canvas + triggers page + send_email's attachment-field picker
        # all read from `workflow_triggers`. Without this row the UI shows
        # "manual" no matter what trigger_type was passed in, and the agent's
        # workflow looks half-built even though it would fire correctly.
        from datetime import datetime as _dt
        # The triggers page renders `t.name ?? TRIGGER_LABELS[t.trigger_type]`
        # — leaving name null shows the generic label ("Manual Trigger", "Record
        # Created") in place of the actual workflow it fires. Reusing the
        # workflow's own name keeps the trigger identifiable and matches how
        # users name triggers when they create them through the UI.
        primary_trigger = WorkflowTrigger(
            workflow_id=workflow.id,
            name=workflow.name,
            trigger_type=trigger_type,
            table_id=table_id,
            trigger_config=input_data.get("trigger_config") or {},
            cron_expression=cron_expression,
            is_active=bool(input_data.get("is_active", True)),
            concurrency_policy="allow",
            created_at=_dt.utcnow(),
            updated_at=_dt.utcnow(),
        )
        db.add(primary_trigger)
        await db.flush()
        _log.info(
            "create_workflow.primary_trigger_created",
            workflow_id=workflow.id,
            trigger_id=primary_trigger.id,
            trigger_type=trigger_type,
        )

    # Outside the savepoint: register the new trigger with APScheduler. Only
    # 'scheduled' triggers actually need this (sync_trigger is a no-op for
    # others), but call it unconditionally to match add_workflow_trigger's
    # behavior. Scheduler errors are non-fatal — the row is the source of truth.
    try:
        from app.workflow.scheduler import sync_trigger
        sync_trigger(primary_trigger)
    except Exception as exc:
        _log.warning("create_workflow.sync_trigger_failed", error=str(exc))

    return {
        "workflow_id": workflow.id,
        "workflow_name": workflow.name,
        "trigger_id": primary_trigger.id,
        "trigger_type": workflow.trigger_type,
        "cron_expression": workflow.cron_expression,
        "is_active": workflow.is_active,
        "nodes_saved": len(parsed_nodes),
    }


@register("ai_builder.create_saved_view")
async def create_saved_view(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a saved view on a table — covers grid, kanban, calendar, timeline,
    workload, and gantt views. Each table can have multiple saved views; users
    pick one to scope the display.

    input_data:
      table_name    – required (display name of the backing table)
      name          – required (view display name)
      view_type     – required: 'grid' | 'kanban' | 'calendar' | 'timeline' | 'workload' | 'gantt'
      is_default    – optional bool (clears default flag on sibling views if true)
      filters       – optional dict of filter clauses
      sort_col      – optional column name to sort by
      sort_dir      – optional 'asc' | 'desc' (default 'asc')
      hidden_cols   – optional list of field names to hide
      col_order     – optional list of field ids defining column order
    """
    from datetime import datetime as _dt
    from sqlalchemy import select, update
    from app.models.saved_view import TableSavedView

    table_name = (input_data.get("table_name") or "").strip()
    name = (input_data.get("name") or "").strip()
    view_type = (input_data.get("view_type") or "").strip()
    if not table_name or not name or not view_type:
        raise ValidationError("create_saved_view requires `table_name`, `name`, and `view_type`.")
    allowed_types = {"grid", "kanban", "calendar", "timeline", "workload", "gantt"}
    if view_type not in allowed_types:
        raise ValidationError(
            f"create_saved_view: `view_type` must be one of {sorted(allowed_types)}."
        )

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)

    if not input_data.get("force_duplicate"):
        warning = await _check_duplicate_name(
            db, TableSavedView, name,
            kind="saved_view",
            update_hint="edit it from the table's Views menu in the UI (no system update tool exists)",
            table_id=table_id,
        )
        if warning:
            return warning

    is_default = bool(input_data.get("is_default", False))

    if is_default:
        # Clear existing defaults on this table so only one is_default view survives.
        await db.execute(
            update(TableSavedView)
            .where(TableSavedView.table_id == table_id)
            .values(is_default=False)
        )

    config = {
        "view_type": view_type,
        "filters": input_data.get("filters") or {},
        "sort_col": input_data.get("sort_col"),
        "sort_dir": input_data.get("sort_dir") or "asc",
        "hidden_cols": input_data.get("hidden_cols") or [],
        "col_order": input_data.get("col_order"),
    }
    import uuid
    view = TableSavedView(
        id=str(uuid.uuid4()),
        table_id=table_id,
        app_id=app_id,
        name=name,
        config=config,
        is_default=is_default,
        created_by=actor_id,
        created_at=_dt.utcnow(),
        updated_at=_dt.utcnow(),
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return {
        "view_id": view.id,
        "view_name": view.name,
        "view_type": view_type,
        "table_id": table_id,
        "is_default": view.is_default,
    }


@register("ai_builder.add_workflow_trigger")
async def add_workflow_trigger(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Add an additional trigger to an existing workflow. Use this when a
    workflow needs MORE than one way to start — e.g. both a manual button
    and a 9am-daily schedule on the same workflow.

    The initial trigger declared on `create_workflow` is the workflow's
    primary trigger; this tool adds extras on top.

    input_data:
      workflow_name      – required (display name of the existing workflow)
      trigger_type       – required: 'manual' | 'record_created' | 'record_updated' |
                           'record_deleted' | 'schedule' | 'webhook'
      name               – optional friendly trigger label
      table_name         – optional (required for record_* triggers)
      cron_expression    – required when trigger_type == 'schedule'
      trigger_config     – optional dict for trigger-type-specific config
      is_active          – optional bool (default true)
      concurrency_policy – optional 'allow' | 'skip' | 'replace' (default 'allow')
    """
    from datetime import datetime as _dt
    from sqlalchemy import select
    from app.models.workflow import Workflow, WorkflowTrigger
    try:
        from app.workflow.scheduler import sync_trigger
    except ImportError:
        sync_trigger = None  # type: ignore[assignment]

    workflow_name = (input_data.get("workflow_name") or "").strip()
    trigger_type = (input_data.get("trigger_type") or "").strip()
    if not workflow_name or not trigger_type:
        raise ValidationError(
            "add_workflow_trigger requires `workflow_name` and `trigger_type`."
        )

    # Resolve workflow by name within THIS app — never cross-app.
    workflow = (await db.execute(
        select(Workflow).where(
            Workflow.app_id == app_id, Workflow.name == workflow_name
        )
    )).scalar_one_or_none()
    if not workflow:
        raise NotFoundError(f"Workflow '{workflow_name}' not found in this app.")

    cron_expression = input_data.get("cron_expression")
    if trigger_type == "scheduled" and not cron_expression:
        raise ValidationError(
            "add_workflow_trigger: scheduled triggers require `cron_expression`."
        )

    table_id: str | None = None
    table_name = (input_data.get("table_name") or "").strip()
    if table_name:
        table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    record_triggers = {"record_created", "record_updated", "record_deleted"}
    if trigger_type in record_triggers and not table_id:
        raise ValidationError(
            f"add_workflow_trigger: trigger_type '{trigger_type}' requires `table_name`."
        )

    concurrency_policy = input_data.get("concurrency_policy") or "allow"
    if concurrency_policy not in ("allow", "skip", "replace"):
        raise ValidationError(
            "add_workflow_trigger: `concurrency_policy` must be 'allow', 'skip', or 'replace'."
        )

    trigger = WorkflowTrigger(
        workflow_id=workflow.id,
        name=input_data.get("name"),
        trigger_type=trigger_type,
        table_id=table_id,
        trigger_config=input_data.get("trigger_config") or {},
        cron_expression=cron_expression,
        is_active=bool(input_data.get("is_active", True)),
        concurrency_policy=concurrency_policy,
        created_at=_dt.utcnow(),
        updated_at=_dt.utcnow(),
    )
    db.add(trigger)
    await db.commit()
    await db.refresh(trigger)
    if sync_trigger is not None:
        try:
            sync_trigger(trigger)
        except Exception:
            # Scheduler sync isn't critical — the trigger row is the source of truth.
            pass
    return {
        "trigger_id": trigger.id,
        "workflow_id": workflow.id,
        "workflow_name": workflow.name,
        "trigger_type": trigger.trigger_type,
        "cron_expression": trigger.cron_expression,
        "is_active": trigger.is_active,
    }


@register("ai_builder.create_lookup")
async def create_lookup(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a reusable picklist (dropdown options) that 'select' / 'lookup' fields can reference.

    input_data:
      name           – required
      description    – optional
      lookup_type    – required: 'static' | 'sql'
      options        – list of {value, label} dicts (required when lookup_type=='static')
      sql_query      – required when lookup_type=='sql'
      value_field    – column to use as the stored value (sql only)
      label_field    – column to show to the user (sql only)
    """
    name = (input_data.get("name") or "").strip()
    lookup_type = (input_data.get("lookup_type") or "").strip()
    if not name or not lookup_type:
        raise ValidationError("create_lookup requires `name` and `lookup_type`.")
    if lookup_type not in ("static", "sql"):
        raise ValidationError("create_lookup: `lookup_type` must be 'static' or 'sql'.")

    if not input_data.get("force_duplicate"):
        from app.models.lookup import Lookup as _Lookup
        warning = await _check_duplicate_name(
            db, _Lookup, name,
            kind="lookup",
            update_hint="edit it from the Lookups page in the UI (no system update tool exists)",
            app_id=app_id,
        )
        if warning:
            return warning

    options = input_data.get("options")
    sql_query = input_data.get("sql_query")
    if lookup_type == "static" and not options:
        raise ValidationError("create_lookup: static lookups require `options`.")
    if lookup_type == "sql" and not sql_query:
        raise ValidationError("create_lookup: sql lookups require `sql_query`.")

    lookup_service = LookupService(db)
    lookup = await lookup_service.create(
        app_id=app_id,
        data=LookupCreate(
            name=name,
            description=input_data.get("description") or None,
            lookup_type=lookup_type,
            options=options,
            sql_query=sql_query,
            value_field=input_data.get("value_field"),
            label_field=input_data.get("label_field"),
        ),
    )
    return {
        "lookup_id": lookup.id,
        "lookup_name": lookup.name,
        "lookup_type": lookup.lookup_type,
        # Runtime nudge: a lookup is inert until bound to a column.
        "next_step": (
            f"Link a column to it, or it won't appear: add_link_field("
            f"table_name=<table>, field_name=<column>, links_to='lookup', "
            f"target='{lookup.name}', fill={{...}}). The link lives on the field, "
            f"so every grid and form (in every app using the table) shows the "
            f"picker — no per-grid/per-form override needed."
        ),
    }


async def _resolve_lookup_by_name(db: AsyncSession, app_id: str, name: str):
    """A lookup list by name — org-wide (lists are shared like tables),
    preferring this app's own list when names collide."""
    from app.models.lookup import Lookup as _Lookup
    from app.repositories.lookup_repo import LookupRepository

    key = (name or "").strip().lower()
    matches = [lk for lk in await LookupRepository(db).list_for_app(app_id) if lk.name.lower() == key]
    if not matches:
        raise NotFoundError(f"Lookup list '{name}' not found in this organization. Create it with create_lookup.")
    own = [lk for lk in matches if lk.app_id == app_id]
    if own:
        return own[0]
    if len(matches) > 1:
        raise ValidationError(
            f"More than one lookup list in this organization is named '{name}'; rename one first."
        )
    return matches[0]


@register("ai_builder.add_link_field")
async def add_link_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create or configure a LINK column — the one way to say "this column
    points at a user / a record in another table / an option of a lookup
    list", what it shows, and which of the linked thing's values it copies
    into other columns.

    Everything is stored on the field, so it works in every grid and form of
    every app that uses the table, and the server applies the fills on every
    write path (forms, grid, API, imports, workflows).

    input_data:
      table_name              – required
      field_name              – required, the link column (created if missing)
      links_to                – required: 'user' | 'table' | 'lookup'
      target                  – table: the linked table's name; lookup: the
                                lookup list's name. Not used for users.
      show                    – table links: column of the linked table to
                                display (e.g. 'name')
      fill                    – {<source column>: <column on this table>}:
                                user → full_name / email / id;
                                lookup → value / label / a lookup column;
                                table → any column of the linked table
      default_to_current_user – user links: default new rows to the logged-in
                                user (default true)
      create_missing_targets  – default true: create missing fill columns as text
    """
    from app.schemas.field import AutoPopulateRule, LinkConfig

    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip().lower()
    links_to = (input_data.get("links_to") or "").strip().lower()
    if not table_name or not field_name or links_to not in ("user", "table", "lookup"):
        raise ValidationError(
            "add_link_field requires `table_name`, `field_name` and `links_to` "
            "('user' | 'table' | 'lookup')."
        )
    fill = input_data.get("fill") or {}
    if not isinstance(fill, dict):
        raise ValidationError("add_link_field: `fill` must be an object {source_column: target_column}.")

    if links_to == "user":
        user_fill = {k: v for k, v in fill.items() if k in ("full_name", "email", "id")}
        if len(user_fill) != len(fill):
            raise ValidationError("add_link_field: a user link can fill from full_name, email or id.")
        return await set_user_field(
            db=db, app_id=app_id, actor_id=actor_id,
            input_data={
                "table_name": table_name, "field_name": field_name, "fill": user_fill,
                "default_to_current_user": input_data.get("default_to_current_user", True),
                "create_missing_targets": input_data.get("create_missing_targets", True),
            },
        )

    target = (input_data.get("target") or "").strip()
    if not target:
        raise ValidationError(f"add_link_field: `target` is required for a {links_to} link.")
    create_targets = input_data.get("create_missing_targets", True) is not False
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    field_repo = FieldRepository(db)
    field_service = FieldService(db, acting_app_id=app_id)
    fields, _ = await field_repo.list_by_table(table_id)
    by_name = {f.name.lower(): f for f in fields}
    created: list[str] = []
    link_cfg: dict[str, Any] = {}

    field = by_name.get(field_name)
    if links_to == "table":
        target_id = await _resolve_table_id_by_name(db, app_id, target)
        if field is None:
            # A real FK + relationship, so the parent → child drill-down,
            # record pages and joins all know about the link.
            rel = await create_relationship(
                db=db, app_id=app_id, actor_id=actor_id,
                input_data={
                    "from_table": table_name, "to_table": target,
                    "relationship_type": "many_to_one", "fk_column_name": field_name,
                },
            )
            if rel.get("warning"):
                return rel
            fields, _ = await field_repo.list_by_table(table_id)
            by_name = {f.name.lower(): f for f in fields}
            field = by_name.get(field_name)
            created.append(field_name)
        elif field.related_table_id and field.related_table_id != target_id:
            raise ValidationError(f"'{field_name}' already links to another table.")
        elif not field.related_table_id:
            if field.field_type not in ("text", "uuid"):
                raise ValidationError(
                    f"'{field_name}' is a {field.field_type} column; a table link must be text or uuid."
                )
            link_cfg.update({"kind": "table", "table_id": target_id})
        show = (input_data.get("show") or "").strip()
        if show:
            link_cfg["display_field"] = show.lower()
    else:
        lookup = await _resolve_lookup_by_name(db, app_id, target)
        if field is None:
            field = await field_service.create_field(
                table_id=table_id,
                data=FieldCreate(name=field_name, label=_humanize(field_name), field_type="text"),
                actor_id=actor_id or "system",
            )
            created.append(field_name)
        if field.field_type == "lookup":
            if field.formula != lookup.id:
                raise ValidationError(f"'{field_name}' already links to another lookup list.")
        elif field.field_type in ("text", "uuid"):
            link_cfg.update({"kind": "lookup", "lookup_id": lookup.id})
        else:
            raise ValidationError(
                f"'{field_name}' is a {field.field_type} column; a lookup link must be text."
            )

    entries: list[AutoPopulateRule] = []
    for src, tgt in fill.items():
        tname = str(tgt or "").strip().lower()
        if not tname:
            continue
        if tname not in by_name and tname not in created:
            if not create_targets:
                raise NotFoundError(f"Column '{tname}' not found on '{table_name}'.")
            await field_service.create_field(
                table_id=table_id,
                data=FieldCreate(name=tname, label=_humanize(tname), field_type="text"),
                actor_id=actor_id or "system",
            )
            created.append(tname)
        entries.append(AutoPopulateRule(source_column=str(src).strip(), target_field_name=tname))

    updates: dict[str, Any] = {}
    if link_cfg:
        merged = {**(field.link_config or {}), **link_cfg}
        updates["link_config"] = LinkConfig(**merged)
    if entries:
        keep = [
            AutoPopulateRule(**e) for e in (field.auto_populate or [])
            if isinstance(e, dict) and e.get("target_field_name") not in {x.target_field_name for x in entries}
        ]
        updates["auto_populate"] = keep + entries
    if updates:
        await field_service.update_field(field.id, FieldUpdate(**updates), actor_id=actor_id or "system")
    await _commit_schema(db)
    return {
        "table_name": table_name,
        "field_name": field_name,
        "links_to": links_to,
        "target": target,
        "show": link_cfg.get("display_field"),
        "fills": {e.source_column: e.target_field_name for e in entries},
        "created_columns": created,
        "applies": (
            "On the field itself: every grid and form in every app shows the picker, "
            "and the server fills the copied columns on every write path."
        ),
    }


# ── Relationships, workflow steps, records, refinement, validation ─────────


_REL_TYPES = {"one_to_one", "one_to_many", "many_to_one", "many_to_many"}


@register("ai_builder.create_relationship")
async def create_relationship(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a relationship between two tables. The tool creates a **physical
    relation**: a real FK column on the **many** side, `REFERENCES` the **one**
    side's id, enforced + indexed, registered as a plain `text` Field carrying
    `related_table_id` (NOT a user-facing `relation` Table Link field — that's
    a datagrid/forms render override). For M:N a junction table is used.

    **The FK ALWAYS lands on the many/child side, named `{one_side_slug}_id`.**
    Pick the relationship_type that matches how you phrase it — both of these
    produce the SAME result (a `category_id` column on Products):
      • one_to_many — `from_table` is the ONE/parent, `to_table` is the
        MANY/child. "One Category has many Products" →
        from_table='Categories', to_table='Products' → category_id on Products.
      • many_to_one — `from_table` is the MANY/child, `to_table` is the
        ONE/parent. "Many Products belong to one Category" →
        from_table='Products', to_table='Categories' → category_id on Products.
    1:1 behaves like one_to_many (FK on `to_table`). Getting the direction
    wrong puts the FK on the wrong table, so match the phrasing carefully.

    input_data:
      from_table        – required
      to_table          – required
      relationship_type – required: 'one_to_one' | 'one_to_many' |
                          'many_to_one' | 'many_to_many'
      fk_column_name    – optional FK column name. Defaults to the ONE side's
                          slug + '_id' (e.g. category_id).
    """
    from app.repositories.field_repo import FieldRepository
    from app.services.provisioning_service import ProvisioningService
    from app.models.table import Table as _TableModel
    import re as _re

    from_table = (input_data.get("from_table") or "").strip()
    to_table = (input_data.get("to_table") or "").strip()
    relationship_type = (input_data.get("relationship_type") or "").strip()
    if not from_table or not to_table or not relationship_type:
        raise ValidationError(
            "create_relationship requires `from_table`, `to_table`, and `relationship_type`."
        )
    if relationship_type not in _REL_TYPES:
        raise ValidationError(
            f"create_relationship: `relationship_type` must be one of {sorted(_REL_TYPES)}."
        )
    if from_table.lower() == to_table.lower():
        raise ValidationError("create_relationship: from_table and to_table must differ.")

    from_table_id = await _resolve_table_id_by_name(db, app_id, from_table)
    to_table_id = await _resolve_table_id_by_name(db, app_id, to_table)

    fk_field_id = None
    fk_column_name = input_data.get("fk_column_name")

    # For 1:1 / 1:N / N:1, create the **physical relation**: a real FK column
    # on the MANY side, `REFERENCES` the ONE side's id, enforced + indexed,
    # registered as a plain `text` Field carrying `related_table_id` (NOT a
    # user-facing `relation` Table Link field — that's a datagrid/forms render
    # override). The DB Designer arrow comes from the table_relationships row
    # below, not the field type.
    #
    # Whichever direction the model expresses, the FK lands on the many side:
    #   • one_to_one / one_to_many: parent (one) = from_table, child (many) = to_table
    #   • many_to_one:              parent (one) = to_table,   child (many) = from_table
    # FK name defaults to the PARENT/one-side slug + '_id' (e.g. category_id).
    if relationship_type in ("one_to_one", "one_to_many", "many_to_one"):
        if relationship_type == "many_to_one":
            parent_id, child_id, parent_fallback = to_table_id, from_table_id, to_table
        else:
            parent_id, child_id, parent_fallback = from_table_id, to_table_id, from_table
        parent_row = await db.get(_TableModel, parent_id)
        child_row = await db.get(_TableModel, child_id)
        if not fk_column_name:
            slug_src = (parent_row.name if parent_row else parent_fallback).lower()
            slug = _re.sub(r"[^a-z0-9]+", "_", slug_src).strip("_") or "parent"
            # Singularize so a relation to `categories` yields `category_id`,
            # not `categories_id` — the natural name (and what seed data uses).
            fk_column_name = f"{_singularize_slug(slug)}_id"
        fk_column_name = fk_column_name.lower()

        # Physical FK column + REFERENCES constraint + index on the child (many) side.
        # A replica of another org's shared table takes no new columns; link
        # the other way round (the local table holds the key).
        from app.services.share_guard import assert_table_not_replica
        assert_table_not_replica(child_row, "add a link column to this table")
        if parent_row and child_row:
            await ProvisioningService(db).add_fk_column(
                child_row.physical_table_name,
                fk_column_name,
                parent_row.physical_table_name,
            )

        # Schema-registry metadata for the FK column (append at end). Typed
        # `uuid` to match both the physical VARCHAR(36) column and the parent
        # `id` PK it references (also uuid) — it holds a record id, not free
        # text. It carries related_table_id but is NOT a user-facing 'relation'
        # Table Link field (that's a datagrid/forms render override).
        _existing, field_count = await FieldRepository(db).list_by_table(child_id)
        fk_field = await FieldRepository(db).create(
            table_id=child_id,
            name=fk_column_name,
            field_type="uuid",
            related_table_id=parent_id,
            is_indexed=True,
            is_unique=(relationship_type == "one_to_one"),
            display_order=field_count,
        )
        fk_field_id = fk_field.id

    designer = DesignerService(db)
    # Bind the relationship to the FK field on whichever side actually holds it
    # (from_table for many_to_one, otherwise to_table). designer_service reads
    # the bound field's name back into rel.fk_column_name for the edge label.
    rel_data = dict(
        from_table_id=from_table_id,
        to_table_id=to_table_id,
        relationship_type=relationship_type,
        fk_column_name=fk_column_name,
    )
    if relationship_type == "many_to_one":
        rel_data["from_field_id"] = fk_field_id
    else:
        rel_data["to_field_id"] = fk_field_id
    rel = await designer.create_relationship(
        app_id=app_id, data=RelationshipCreate(**rel_data),
    )
    # The FK column, its field row and the relationship are one unit: a rollback
    # that kept any two of them would leave the designer drawing an edge for a
    # column the table does not have.
    await _commit_schema(db)
    return {
        "relationship_id": rel.id,
        "from_table_id": rel.from_table_id,
        "to_table_id": rel.to_table_id,
        "relationship_type": rel.relationship_type,
        "fk_column_name": rel.fk_column_name,
        "fk_field_id": fk_field_id,
        "junction_table_name": rel.junction_table_name,
    }


@register("ai_builder.delete_relationship")
async def delete_relationship(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Remove a relationship between two tables — the reverse of
    create_relationship. Destructive: confirm with the user first.

    create_relationship made three things: the relationship row (the DB
    Designer arrow), a real FK column on the child with a REFERENCES
    constraint, and that column's field. By default all three go, so the link
    values are lost. `keep_column=true` keeps the column and its values as a
    plain column and drops only the constraint and the relationship.

    Form child grids bound to the relationship are detached (they could no
    longer find their rows) and reported.

    input_data:
      from_table     – required, one of the two tables
      to_table       – required, the other table (order does not matter)
      fk_column_name – optional, picks one when several relationships link them
      keep_column    – optional bool (default false)
    """
    from sqlalchemy import select as _select
    from sqlalchemy.orm.attributes import flag_modified
    from app.models.field import Field
    from app.models.form import Form
    from app.models.relationship import TableRelationship
    from app.models.table import Table as _TableModel
    from app.services.provisioning_service import ProvisioningService

    a_name = (input_data.get("from_table") or "").strip()
    b_name = (input_data.get("to_table") or "").strip()
    if not a_name or not b_name:
        raise ValidationError("delete_relationship requires `from_table` and `to_table`.")
    fk_wanted = (input_data.get("fk_column_name") or "").strip().lower()
    keep_column = bool(input_data.get("keep_column", False))

    a_id = await _resolve_table_id_by_name(db, app_id, a_name)
    b_id = await _resolve_table_id_by_name(db, app_id, b_name)
    rels = (await db.execute(
        _select(TableRelationship).where(
            TableRelationship.from_table_id.in_((a_id, b_id)),
            TableRelationship.to_table_id.in_((a_id, b_id)),
        )
    )).scalars().all()
    rels = [r for r in rels if {r.from_table_id, r.to_table_id} == {a_id, b_id}]
    if fk_wanted:
        rels = [r for r in rels if (r.fk_column_name or "").lower() == fk_wanted]
    if not rels:
        raise NotFoundError(
            f"No relationship links '{a_name}' and '{b_name}'"
            + (f" through '{fk_wanted}'" if fk_wanted else "") + "."
        )
    if len(rels) > 1:
        cols = ", ".join(sorted(r.fk_column_name or "(none)" for r in rels))
        raise ValidationError(
            f"Several relationships link '{a_name}' and '{b_name}' ({cols}) — "
            "pass `fk_column_name` to pick one."
        )
    rel = rels[0]

    # The FK field lives on whichever side holds a column of that name.
    fk_field = None
    if rel.fk_column_name:
        for side in (rel.to_table_id, rel.from_table_id):
            fk_field = (await db.execute(
                _select(Field).where(Field.table_id == side, Field.name == rel.fk_column_name)
            )).scalar_one_or_none()
            if fk_field:
                break

    # Detach form child grids bound to this relationship.
    detached: list[str] = []
    for f in (await db.execute(_select(Form).where(Form.app_id == app_id))).scalars().all():
        atts = list(f.data_grid_attachments or [])
        kept = [a for a in atts if not (isinstance(a, dict) and a.get("relationship_id") == rel.id)]
        if len(kept) != len(atts):
            f.data_grid_attachments = kept or None
            flag_modified(f, "data_grid_attachments")
            detached.append(f.name)

    column_result = "none"
    if fk_field is not None:
        table = await db.get(_TableModel, fk_field.table_id)
        if keep_column:
            from app.services.share_guard import assert_table_not_replica
            assert_table_not_replica(table, "change this table's columns")
            if table:
                await ProvisioningService(db).drop_fk_constraint(table.physical_table_name, fk_field.name)
            fk_field.related_table_id = None
            column_result = "kept"
        else:
            await FieldService(db, acting_app_id=app_id).delete_field(
                field_id=fk_field.id, actor_id=actor_id or "system",
            )
            column_result = "dropped"

    await DesignerService(db).delete_relationship(rel.id)
    await _commit_schema(db)
    return {
        "deleted": True,
        "relationship_type": rel.relationship_type,
        "fk_column_name": rel.fk_column_name,
        "fk_column": column_result,
        "detached_from_forms": detached,
    }


@register("ai_builder.save_workflow_steps")
async def save_workflow_steps(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Replace ALL steps on an existing workflow with a new graph.

    The workflow itself is created (with a trigger) via create_workflow; this
    tool fills in what it actually does. Pass the complete list of nodes —
    re-running replaces the previous step set.

    input_data:
      workflow_name – required (display name of the existing workflow in this app)
      nodes         – required, list of node dicts. Each node:
                        {
                          "id": "n1",                # any local id; remapped to UUID server-side
                          "node_type": "action|if_else|switch|loop|end",
                          "label": "Send welcome email",
                          "action_type": "send_email",    # for node_type=='action'
                          "action_config": { ... },       # action-type-specific
                          "next_step_id": "n2",           # id of the next node, or null
                          "branches": [{"label":"yes","condition":"...","next_step_id":"n3"}],
                          "loop_config": {"items_field":"...","item_var":"...","body_step_id":"n4"}
                        }
                      The FIRST node should typically have node_type=='action'; the engine
                      starts from the first action node it finds.
    """
    workflow_name = (input_data.get("workflow_name") or "").strip()
    nodes_in = input_data.get("nodes")
    if not workflow_name or not isinstance(nodes_in, list) or not nodes_in:
        raise ValidationError(
            "save_workflow_steps requires `workflow_name` and a non-empty `nodes` list."
        )

    # Resolve the workflow strictly within this app.
    from sqlalchemy import select
    from app.models.workflow import Workflow
    workflow = (await db.execute(
        select(Workflow).where(
            Workflow.app_id == app_id, Workflow.name == workflow_name
        )
    )).scalar_one_or_none()
    if not workflow:
        raise NotFoundError(f"Workflow '{workflow_name}' not found in this app.")

    parsed_nodes: list[WorkflowNodeIn] = []
    for raw in nodes_in:
        try:
            parsed_nodes.append(WorkflowNodeIn(**raw))
        except Exception as exc:
            raise ValidationError(f"Bad workflow node: {exc}")
    _validate_action_types(parsed_nodes)
    # Link Run Tool nodes to a real tool_id (the agent references tools by name).
    await _resolve_workflow_tool_nodes(db, app_id, parsed_nodes)

    workflow_service = WorkflowService(db)

    # Atomicity guarantee: save_graph runs inside a SAVEPOINT and we verify
    # at least one non-trigger step landed before committing. Without this,
    # a mid-save crash would clear the existing steps (delete_all_for_workflow
    # runs first) and then leave the workflow stepless.
    async with db.begin_nested():
        supplied_fg = input_data.get("flow_graph")
        if not (isinstance(supplied_fg, dict) and supplied_fg.get("nodes")):
            supplied_fg = _synthesize_flow_graph(parsed_nodes)
        await workflow_service.save_graph(
            workflow_id=workflow.id,
            nodes=parsed_nodes,
            flow_graph=supplied_fg,
            actor_id=actor_id,
        )
        from sqlalchemy import func, select as _select
        from app.models.workflow import WorkflowStep as _WorkflowStep
        step_count = await db.scalar(
            _select(func.count())
            .select_from(_WorkflowStep)
            .where(
                _WorkflowStep.workflow_id == workflow.id,
                _WorkflowStep.node_type != "trigger",
            )
        )
        if not step_count:
            raise PikeException(
                code="WORKFLOW_STEPS_NOT_PERSISTED",
                message=(
                    "save_workflow_steps: save_graph returned without "
                    "persisting any workflow_steps rows. The previous step "
                    "set has been preserved (savepoint rollback)."
                ),
                status_code=500,
            )

    return {
        "workflow_id": workflow.id,
        "workflow_name": workflow.name,
        "step_count": len(parsed_nodes),
    }


@register("ai_builder.insert_records")
async def insert_records(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Insert one or more records into an existing table.

    Use this for seed data after creating a table — gives demos and prototypes
    realistic rows on first open. Each record dict maps column names to values
    matching the field types (numbers / dates / booleans, not just strings).

    File / image / svg column values:
      For columns of type `file`, `image`, or `svg`, you cannot inline base64
      bytes directly. Reference a user-uploaded attachment by its filename
      with an `@` prefix, e.g.:
          {"image": "@inspection.jpg", "pole_number": "P-42"}
      The tool resolves `@inspection.jpg` to the attachment's bytes before
      writing. For svg columns specifically, the backend wraps the raster
      into a standalone `<svg>` document with the image embedded — no SVG
      knowledge required from you.

      Shortcuts:
        - `"@"` alone (no filename) uses the only attachment if exactly one
          is present. Convenient when the user attached a single photo.
        - If no attachment matches, the literal string is passed through
          and the field's type validation decides whether to accept it.

    input_data:
      table_name – required
      records    – required, list of {column_name: value} dicts
    """
    table_name = (input_data.get("table_name") or "").strip()
    records = input_data.get("records") or []
    if not table_name or not isinstance(records, list) or not records:
        raise ValidationError(
            "insert_records requires `table_name` and a non-empty `records` list."
        )

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    # Resolve human FK values → parent record ids in place, so seed data like
    # {"category_id": "Electronics"} actually links to the Electronics row.
    # (Seed parent tables before children so the parents exist to resolve.)
    await _resolve_fk_values(db, table_id, [r for r in records if isinstance(r, dict)])
    record_service = RecordService(db, acting_app_id=app_id)
    inserted: list[dict] = []
    errors: list[dict] = []
    for idx, row in enumerate(records):
        if not isinstance(row, dict):
            errors.append({"index": idx, "error": "Each record must be a dict."})
            continue
        try:
            # Swap any `@filename` references for the attachment's data URI
            # BEFORE the record service runs — so `_coerce_value` / the svg
            # normalizer see real image bytes, not a sentinel string.
            resolved = _resolve_attachment_refs(row)
            created = await record_service.create_record(
                table_id=table_id, data=resolved, actor_id=actor_id,
            )
            inserted.append({"id": created.get("id")})
        except PikeException as exc:
            await _recover(db)
            errors.append({"index": idx, "error": f"{exc.code}: {exc.message}"})
        except Exception as exc:
            await _recover(db)
            errors.append({"index": idx, "error": str(exc)})

    return {
        "table_id": table_id,
        "table_name": table_name,
        "inserted": len(inserted),
        "failed": len(errors),
        "errors": errors[:20],  # cap so loop responses stay readable
    }


_CSV_TYPE_SAMPLE_LIMIT = 100  # rows examined for type inference per column


def _slugify_column(name: str) -> str:
    """Turn a CSV header into a safe column slug. Pure ASCII, snake_case."""
    import re
    s = re.sub(r"[^0-9a-zA-Z]+", "_", (name or "").strip().lower()).strip("_")
    if not s:
        s = "column"
    if s[0].isdigit():
        s = f"col_{s}"
    return s[:60]


def _infer_csv_type(samples: list[str]) -> str:
    """Pick a Pike field_type from a sample of values for a column.

    Order of preference: boolean → integer → number → date → email → text.
    Empty strings are skipped. If everything is empty, defaults to text.
    """
    import re
    bool_set = {"true", "false", "yes", "no", "y", "n", "0", "1"}
    int_re = re.compile(r"^-?\d+$")
    num_re = re.compile(r"^-?\d+(\.\d+)?$")
    date_re = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")
    email_re = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    non_empty = [s.strip() for s in samples if s and s.strip()]
    if not non_empty:
        return "text"

    all_bool = all(s.lower() in bool_set for s in non_empty)
    if all_bool:
        # Plain "0/1" alone is usually integer, not boolean — only flip if
        # we actually saw a textual boolean (true/false/yes/no/y/n).
        if any(s.lower() in {"true", "false", "yes", "no", "y", "n"} for s in non_empty):
            return "boolean"
    if all(int_re.match(s) for s in non_empty):
        return "integer"
    if all(num_re.match(s) for s in non_empty):
        return "number"
    if all(date_re.match(s) for s in non_empty):
        return "date"
    if all(email_re.match(s) for s in non_empty):
        return "email"
    return "text"


def _coerce_csv_value(raw: str, field_type: str) -> Any:
    """Convert a CSV string into the typed value RecordService expects."""
    if raw is None:
        return None
    s = raw.strip()
    if s == "":
        return None
    if field_type == "integer":
        try:
            return int(s)
        except ValueError:
            return None
    if field_type == "number":
        try:
            return float(s)
        except ValueError:
            return None
    if field_type == "boolean":
        return s.lower() in {"true", "yes", "y", "1"}
    return s


def _resolve_attachment_refs(row: dict) -> dict:
    """Replace `@<filename>` string values with the matching user-uploaded
    attachment's data URI (`data:<mime>;base64,<bytes>`).

    Lets the agent reference attached files in record payloads without
    inlining base64 itself — which Claude can't do for vision-sourced
    images. Looked-up bytes come from current_attachments() (set by the
    agent loop's contextvar). If the value isn't an `@…` reference, it
    passes through untouched.

    Special cases:
      - `@` (just the prefix, no name) and there's exactly ONE attachment:
        uses that attachment. Convenient for the common "I attached one
        photo, insert it" case.
      - No matching attachment found: the value passes through unchanged
        so the backend's field-type coercer (which has rules for svg
        columns and others) gets a chance to validate or reject.
    """
    from app.system_tools.registry import current_attachments
    atts = current_attachments() or []
    if not atts:
        return row
    out = dict(row)
    for k, v in row.items():
        if not isinstance(v, str) or not v.startswith('@'):
            continue
        target = v[1:].strip().lower()
        match = None
        if target:
            for att in atts:
                if (att.get('name') or '').lower() == target:
                    match = att
                    break
        else:
            # Bare `@`: the one file attached on this turn, else the one
            # file attached earlier in the conversation.
            now = [a for a in atts if not a.get('earlier')]
            pool = now or atts
            if len(pool) == 1:
                match = pool[0]
        if not match:
            continue
        mime = match.get('type') or 'application/octet-stream'
        b64 = match.get('data') or ''
        out[k] = f'data:{mime};base64,{b64}'
    return out


def _find_attachment(name: str | None) -> dict | None:
    """Look up a user-uploaded attachment by name (case-insensitive).

    Covers files attached earlier in the conversation too (flagged `earlier`
    by the agent loop, listed after this turn's). If `name` is None, returns
    the one CSV/XLSX attached on this turn, else the one attached earlier.
    Returns None if no match.
    """
    from app.system_tools.registry import current_attachments
    atts = current_attachments()
    if not atts:
        return None

    def _is_spreadsheet(att: dict) -> bool:
        mime = (att.get("type") or "").lower()
        n = (att.get("name") or "").lower()
        return (
            mime in ("text/csv", "application/csv",
                     "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                     "application/vnd.ms-excel")
            or n.endswith(".csv") or n.endswith(".xlsx") or n.endswith(".xls")
        )

    if name:
        wanted = name.strip().lower()
        for att in atts:
            if (att.get("name") or "").lower() == wanted:
                return att
        return None

    # No name given — the only spreadsheet attached on this turn; failing
    # that, the only one attached earlier in the conversation.
    sheets = [a for a in atts if _is_spreadsheet(a)]
    now = [a for a in sheets if not a.get("earlier")]
    if len(now) == 1:
        return now[0]
    if not now and len({(a.get("name") or "").lower() for a in sheets}) == 1:
        return sheets[0]
    return None


@register("ai_builder.import_records_from_csv")
async def import_records_from_csv(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a new table from a user-attached CSV/XLSX file and bulk-insert
    every row. Combines `create_table_with_fields` + `insert_records` so a
    user-uploaded file becomes a usable Pike table in a single call.

    The handler reads the RAW attachment bytes (not just the text summary
    Claude saw in the user message). Field types are inferred from sample
    values per column — text / integer / number / date / boolean / email.

    input_data:
      attachment_name – optional file name to import. If omitted AND the
                        user attached exactly one CSV/XLSX, that one is used.
      table_name      – optional. If omitted, derived from the filename.
      description     – optional table description.
      field_overrides – optional list of {"name": "<slug>", "field_type": "..."}
                        entries that override the inferred type for a column.
      max_rows        – optional cap (default 5000). Larger files are truncated.
      sheet_name      – Excel only: the worksheet to import. Required when the
                        workbook has more than one non-empty sheet — call once
                        per sheet. The table name defaults to the sheet name.
    """
    import base64
    import csv as _csv
    import io as _io
    import os as _os

    att = _find_attachment(input_data.get("attachment_name"))
    if not att:
        name = input_data.get("attachment_name")
        raise ValidationError(
            "import_records_from_csv: no matching attachment found. "
            + (f"No file named '{name}' was attached in this conversation (or it has "
               "expired — files are kept for 7 days). Ask the user to attach it again." if name
               else "Ask the user to attach a CSV/XLSX file, or pass "
                    "`attachment_name` if several were attached.")
        )

    # Decode raw bytes.
    try:
        raw_bytes = base64.b64decode(att["data"])
    except Exception as exc:
        raise ValidationError(
            f"import_records_from_csv: attachment '{att.get('name')}' is not "
            f"valid base64: {exc}"
        )

    # Parse to rows (list[list[str]]).
    fname = att.get("name") or "upload.csv"
    fname_lower = fname.lower()
    rows: list[list[str]] = []
    if fname_lower.endswith(".csv") or (att.get("type") or "").lower() in ("text/csv", "application/csv"):
        decoded = raw_bytes.decode("utf-8", errors="replace")
        rows = [[str(c) for c in r] for r in _csv.reader(_io.StringIO(decoded))]
    elif fname_lower.endswith((".xlsx", ".xls")):
        from app.services.attachment_parser import read_workbook_sheets

        try:
            sheets = read_workbook_sheets(raw_bytes)
        except Exception as exc:  # noqa: BLE001 — e.g. a legacy binary .xls
            raise ValidationError(
                f"import_records_from_csv: could not read '{fname}' as an .xlsx workbook "
                f"({exc}). Save it as .xlsx or CSV and attach it again."
            ) from exc
        wanted = str(input_data.get("sheet_name") or "").strip()
        names = [sh["name"] for sh in sheets]
        if wanted:
            sheet = next((sh for sh in sheets if sh["name"] == wanted), None) or next(
                (sh for sh in sheets if sh["name"].strip().lower() == wanted.lower()), None,
            )
            if not sheet:
                raise ValidationError(
                    f"import_records_from_csv: '{fname}' has no non-empty sheet named "
                    f"'{wanted}'. Sheets: {', '.join(names) or 'none'}."
                )
        elif len(sheets) > 1:
            raise ValidationError(
                f"import_records_from_csv: '{fname}' has {len(sheets)} sheets with data: "
                f"{', '.join(names)}. Call this tool once per sheet you need, passing "
                "`sheet_name` (and a `table_name` for each)."
            )
        else:
            sheet = sheets[0] if sheets else None
        rows = sheet["rows"] if sheet else []
        if sheet and len(sheets) > 1 and not input_data.get("table_name"):
            input_data = {**input_data, "table_name": sheet["name"]}
    else:
        raise ValidationError(
            f"import_records_from_csv: '{fname}' is not a CSV or XLSX file."
        )

    if len(rows) < 1:
        raise ValidationError(f"import_records_from_csv: '{fname}' is empty.")
    header_row = rows[0]
    data_rows = rows[1:]
    if not header_row or all(not (h or "").strip() for h in header_row):
        raise ValidationError(
            f"import_records_from_csv: '{fname}' has no header row."
        )

    # Cap rows so a 50k-row file doesn't choke the loop.
    max_rows = int(input_data.get("max_rows") or 5000)
    truncated_count = max(0, len(data_rows) - max_rows)
    data_rows = data_rows[:max_rows]

    # Build column metadata. Dedupe slugs.
    slug_seen: dict[str, int] = {}
    columns: list[dict] = []
    for idx, header in enumerate(header_row):
        slug = _slugify_column(header)
        n = slug_seen.get(slug, 0)
        slug_seen[slug] = n + 1
        if n:
            slug = f"{slug}_{n + 1}"
        samples = [
            r[idx] for r in data_rows[:_CSV_TYPE_SAMPLE_LIMIT]
            if idx < len(r)
        ]
        columns.append({
            "header": header,
            "name": slug,
            "field_type": _infer_csv_type(samples),
        })

    # Apply field_overrides (match by slug).
    overrides = input_data.get("field_overrides") or []
    if isinstance(overrides, list):
        by_name = {c["name"]: c for c in columns}
        for ov in overrides:
            if not isinstance(ov, dict):
                continue
            target = by_name.get(_slugify_column(str(ov.get("name") or "")))
            if target and ov.get("field_type"):
                target["field_type"] = str(ov["field_type"])

    # Derive a table name if the agent didn't supply one.
    table_name = (input_data.get("table_name") or "").strip()
    if not table_name:
        base = _os.path.splitext(fname)[0]
        table_name = base.replace("_", " ").replace("-", " ").strip().title() or "Imported"

    # Create table + fields.
    org_id = await _resolve_org_id(db, app_id)
    table_service = TableService(db, acting_app_id=app_id)
    table = await table_service.create_table(
        app_id=app_id,
        org_id=org_id,
        data=TableCreate(
            name=table_name,
            display_name=table_name,
            description=input_data.get("description") or None,
        ),
        actor_id=actor_id or "system",
    )
    field_service = FieldService(db, acting_app_id=app_id)
    created_fields: list[dict] = []
    for idx, col in enumerate(columns):
        try:
            field = await field_service.create_field(
                table_id=table.id,
                data=FieldCreate(
                    name=col["name"],
                    # CSV header is the perfect human label — preserve it.
                    label=(col.get("header") or "").strip() or _humanize(col["name"]),
                    field_type=col["field_type"],
                    is_required=False,
                    is_unique=False,
                    is_indexed=False,
                    display_order=idx,
                ),
                actor_id=actor_id or "system",
            )
            created_fields.append({
                "id": field.id, "name": field.name,
                "field_type": field.field_type, "csv_header": col["header"],
            })
        except PikeException as exc:
            created_fields.append({
                "name": col["name"], "field_type": col["field_type"],
                "csv_header": col["header"],
                "error": f"{exc.code}: {exc.message}",
            })

    # Bulk-insert rows, coercing CSV strings to typed values.
    record_service = RecordService(db, acting_app_id=app_id)
    name_by_idx = {i: c["name"] for i, c in enumerate(columns)}
    type_by_idx = {i: c["field_type"] for i, c in enumerate(columns)}
    record_dicts: list[dict] = []
    for row in data_rows:
        record: dict = {}
        for i, raw in enumerate(row):
            if i not in name_by_idx:
                break
            record[name_by_idx[i]] = _coerce_csv_value(raw, type_by_idx[i])
        record_dicts.append(record)

    inserted_rows: list[dict] = []
    errors: list[dict] = []
    if record_dicts:
        try:
            inserted_rows = await record_service.bulk_create_records(
                table_id=table.id, rows=record_dicts, actor_id=actor_id,
            )
        except PikeException as exc:
            await _recover(db)
            errors.append({"phase": "bulk_insert", "error": f"{exc.code}: {exc.message}"})
        except Exception as exc:
            await _recover(db)
            errors.append({"phase": "bulk_insert", "error": str(exc)})

    return {
        "table_id": table.id,
        "table_name": table.name,
        "physical_table_name": table.physical_table_name,
        "source_file": fname,
        "fields": created_fields,
        "rows_inserted": len(inserted_rows),
        "rows_in_file": len(data_rows) + truncated_count,
        "rows_truncated": truncated_count,
        "errors": errors,
    }


_INT_FIELD_TYPES = ("integer", "bigint", "smallint")
_FLOAT_FIELD_TYPES = ("number", "real", "double_precision")
_DECIMAL_FIELD_TYPES = ("decimal", "currency")


def _coerce_json_value(value: Any, field_type: str) -> Any:
    """Convert a JSON value from an HTML app's dataset into what the target
    column stores. Raises ValueError when it can't, so the caller can report the
    column instead of letting one bad cell fail the whole batch in Postgres."""
    import json as _json
    from decimal import Decimal
    from app.services.type_inference import coerce_value

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if field_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        out = coerce_value(str(value), "boolean")
    elif field_type in _INT_FIELD_TYPES:
        num = float(value) if not isinstance(value, bool) else int(value)
        if not float(num).is_integer():
            raise ValueError(f"{value!r} is not a whole number")
        return int(num)
    elif field_type in _FLOAT_FIELD_TYPES:
        return float(value)
    elif field_type in _DECIMAL_FIELD_TYPES:
        return Decimal(str(value))
    elif field_type in ("date", "datetime", "timestamptz"):
        out = coerce_value(str(value), "datetime" if field_type == "timestamptz" else field_type)
    elif field_type in ("json", "jsonb"):
        return _json.dumps(value)
    elif isinstance(value, (dict, list)):
        return _json.dumps(value)
    else:
        return value if isinstance(value, str) else str(value)
    if out is None:
        raise ValueError(f"{value!r} is not a valid {field_type}")
    return out


async def _dataset_field_mapping(
    db: AsyncSession, table_id: str, table_name: str, ds: dict, field_map: Any,
) -> tuple[dict[str, str], list[str], dict[str, str]]:
    """Match an HTML-app dataset's keys to a table's fields.

    Returns ({js_key: field_name}, unmatched js keys, {field_name: field_type}).
    `field_map` entries win; other keys match the suggested field name, the
    slugified key, then the field label. Shared by load_html_dataset and the
    page tools, so the page reads back exactly the columns that were loaded.
    """
    fields, _ = await FieldRepository(db).list_by_table(table_id, limit=2000)
    type_by_name = {f.name.lower(): f.field_type for f in fields if f.field_type not in ("formula",)}
    name_by_label = {(f.label or "").strip().lower(): f.name.lower() for f in fields if f.label}

    explicit = field_map or {}
    if not isinstance(explicit, dict):
        raise ValidationError("`field_map` must be an object of {js_key: field_name}.")
    unknown = [f for f in explicit.values() if f and str(f).lower() not in type_by_name]
    if unknown:
        raise ValidationError(
            f"field_map targets fields that don't exist in '{table_name}': {', '.join(map(str, unknown))}. "
            f"Fields: {', '.join(sorted(type_by_name))}. Add them first with add_field."
        )

    mapping: dict[str, str] = {}
    skipped: list[str] = []
    for col in ds["columns"]:
        key = col["key"]
        if key in explicit:
            if explicit[key]:
                mapping[key] = str(explicit[key]).lower()
            continue
        for cand in (col["field"], _slugify_column(key), key.lower()):
            if cand in type_by_name:
                mapping[key] = cand
                break
        else:
            target = name_by_label.get((col.get("label") or "").lower())
            if target:
                mapping[key] = target
            else:
                skipped.append(key)
    if not mapping:
        raise ValidationError(
            f"No dataset key matches a field in '{table_name}'. Pass `field_map`. "
            f"Dataset keys: {', '.join(c['key'] for c in ds['columns'])}."
        )

    return mapping, skipped, type_by_name


@register("ai_builder.load_html_dataset")
async def load_html_dataset(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Copy one dataset from an attached HTML app into an EXISTING table.

    The rows were split out of the file when it was attached and are held
    server-side under `import_id` (shown in the attachment summary), so they
    never pass through the model. Create or pick the table first, then call this.

    input_data:
      import_id   – required, from the "[HTML app attachment: … — import_id: …]" summary
      dataset     – required, the dataset name (the JS variable, e.g. "RECORDS")
      table_name  – required, the target table (name or display name)
      field_map   – optional {js_key: field_name}. Keys left out are matched to a
                    field automatically (suggested field name, then label); map a
                    key to null to skip it.
      upsert_key  – optional field name. Rows whose value in this field already
                    exists in the table are UPDATED instead of inserted — use it
                    when loading into a table that already has this data.
    """
    from app.services import html_app_import

    import_id = (input_data.get("import_id") or "").strip()
    var = (input_data.get("dataset") or "").strip()
    table_name = (input_data.get("table_name") or "").strip()
    if not import_id or not var or not table_name:
        raise ValidationError("load_html_dataset requires `import_id`, `dataset` and `table_name`.")

    imp = await html_app_import.get_import(db, app_id=app_id, import_id=import_id)
    ds = html_app_import.find_dataset(imp, var)
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    mapping, skipped, type_by_name = await _dataset_field_mapping(
        db, table_id, table_name, ds, input_data.get("field_map"),
    )

    upsert_key = (input_data.get("upsert_key") or "").strip().lower() or None
    if upsert_key and upsert_key not in mapping.values():
        raise ValidationError(
            f"upsert_key '{upsert_key}' is not one of the fields being loaded: "
            f"{', '.join(sorted(set(mapping.values())))}."
        )

    column_errors: dict[str, list[str]] = {}
    rows: list[dict] = []
    for src in ds["rows"]:
        row: dict[str, Any] = {}
        for key, target in mapping.items():
            try:
                row[target] = _coerce_json_value(src.get(key), type_by_name[target])
            except (ValueError, TypeError, ArithmeticError) as exc:
                row[target] = None
                errs = column_errors.setdefault(target, [])
                if len(errs) < 5:
                    errs.append(str(exc))
        rows.append(row)

    duplicates = 0
    if upsert_key:
        # Two source rows with one key would both look new to the batch lookup
        # and both be inserted — keep the last, as a re-import would.
        by_key: dict[Any, dict] = {}
        keyless: list[dict] = []
        for row in rows:
            k = row.get(upsert_key)
            if k is None:
                keyless.append(row)
            else:
                duplicates += k in by_key
                by_key[k] = row
        rows = list(by_key.values()) + keyless

    record_service = RecordService(db, acting_app_id=app_id)
    written = 0
    errors: list[str] = []
    for start in range(0, len(rows), 1000):
        chunk = rows[start:start + 1000]
        try:
            written += len(await record_service.bulk_create_records(
                table_id=table_id, rows=chunk, actor_id=actor_id, upsert_key=upsert_key,
            ))
        except PikeException as exc:
            await _recover(db)
            errors.append(f"rows {start + 1}-{start + len(chunk)}: {exc.code}: {exc.message}")
        except Exception as exc:
            await _recover(db)
            errors.append(f"rows {start + 1}-{start + len(chunk)}: {exc}")

    result: dict[str, Any] = {
        "table_name": table_name,
        "dataset": var,
        "rows_in_dataset": len(ds["rows"]),
        "rows_written": written,
        "mapping": mapping,
    }
    if upsert_key:
        result["upsert_key"] = upsert_key
        if duplicates:
            result["duplicate_keys_merged"] = duplicates
    if skipped:
        result["skipped_keys"] = skipped
        result["hint"] = ("Some dataset keys matched no field and were not loaded. Add fields for them "
                          "(add_field) and load again with the same upsert_key, or map them in field_map.")
    if column_errors:
        result["column_errors"] = column_errors
        result.setdefault("hint", "Some values didn't fit their field type and were stored empty — "
                                  "change the field type (update_field) and load again with an upsert_key.")
    if errors:
        result["errors"] = errors
    return result


@register("ai_builder.update_field")
async def update_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Update an existing field on an existing table — rename, change type,
    toggle required/unique/indexed, change formula, etc.

    input_data:
      table_name    – required
      field_name    – required (current name to look up the field)
      new_name      – optional (renames the column)
      field_type    – optional (changes the SQL type via ProvisioningService)
      is_required   – optional bool
      is_unique     – optional bool
      is_indexed    – optional bool
      formula       – optional (for formula fields)
      label         – optional (display label)
    """
    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    if not table_name or not field_name:
        raise ValidationError("update_field requires `table_name` and `field_name`.")

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    field_repo = FieldRepository(db)
    fields, _ = await field_repo.list_by_table(table_id)
    match = next((f for f in fields if f.name.lower() == field_name.lower()), None)
    if not match:
        raise NotFoundError(f"Field '{field_name}' not found on table '{table_name}'.")

    field_service = FieldService(db, acting_app_id=app_id)
    updates: dict = {}
    if "new_name" in input_data and input_data["new_name"]:
        updates["name"] = str(input_data["new_name"]).strip()
    for k in ("field_type", "is_required", "is_unique", "is_indexed", "formula", "label"):
        if k in input_data:
            updates[k] = input_data[k]
    if "field_type" in updates:
        updates["field_type"] = _normalize_column_type(updates["field_type"])
    # default_value / auto_populate: an explicit null or "" clears them.
    for k in ("default_value", "auto_populate"):
        if k in input_data and input_data[k] in (None, "", [], {}):
            updates[k] = None
    updates.update(_fill_kwargs(input_data))
    if not updates:
        raise ValidationError("update_field: nothing to update.")

    field = await field_service.update_field(
        field_id=match.id,
        data=FieldUpdate(**updates),
        actor_id=actor_id or "system",
    )
    await _commit_schema(db)
    return {
        "field_id": field.id,
        "field_name": field.name,
        "field_type": field.field_type,
    }


@register("ai_builder.set_user_field")
async def set_user_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Make a column hold a user and (optionally) default it to the logged-in
    user and copy that user's name / email into other columns — in ONE call.

    This is the answer to "default user_id to the current user and fill
    user_name and user_email". The server applies it on every create path
    (forms, grid "Add record", REST API, imports, workflows); changing the
    user later refreshes the copied columns.

    input_data:
      table_name               – required
      field_name               – required, the user column (created if missing)
      default_to_current_user  – optional bool, default true
      fill                     – optional {"full_name": <column>, "email": <column>, "id": <column>}
      create_missing_targets   – optional bool, default true (creates text columns)
      convert_to_user_type     – optional bool, default false: an existing
                                 text/uuid column keeps its type and is marked
                                 as storing a user; true changes it to 'user'.
    """
    from app.schemas.field import AutoPopulateRule

    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip().lower()
    if not table_name or not field_name:
        raise ValidationError("set_user_field requires `table_name` and `field_name`.")
    default_to_me = input_data.get("default_to_current_user", True) is not False
    fill = input_data.get("fill") or {}
    if not isinstance(fill, dict):
        raise ValidationError("set_user_field: `fill` must be an object like {\"full_name\": \"user_name\", \"email\": \"user_email\"}.")
    bad = [k for k in fill if k not in ("full_name", "email", "id")]
    if bad:
        raise ValidationError(
            f"set_user_field: unknown fill source(s) {', '.join(bad)} — use full_name, email or id."
        )
    create_targets = input_data.get("create_missing_targets", True) is not False

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    field_repo = FieldRepository(db)
    field_service = FieldService(db, acting_app_id=app_id)
    fields, _ = await field_repo.list_by_table(table_id)
    by_name = {f.name.lower(): f for f in fields}
    created: list[str] = []

    user_field = by_name.get(field_name)
    if user_field is None:
        user_field = await field_service.create_field(
            table_id=table_id,
            data=FieldCreate(name=field_name, label=_humanize(field_name), field_type="user"),
            actor_id=actor_id or "system",
        )
        created.append(field_name)
    elif user_field.field_type not in ("user", "text", "uuid"):
        raise ValidationError(
            f"set_user_field: '{field_name}' is a {user_field.field_type} column; a user "
            "column must be user, text or uuid."
        )

    targets: dict[str, str] = {}
    for src, target in fill.items():
        tname = str(target or "").strip().lower()
        if not tname:
            continue
        if tname not in by_name and tname not in created:
            if not create_targets:
                raise NotFoundError(f"Column '{tname}' not found on '{table_name}'.")
            await field_service.create_field(
                table_id=table_id,
                data=FieldCreate(name=tname, label=_humanize(tname), field_type="text"),
                actor_id=actor_id or "system",
            )
            created.append(tname)
        targets[src] = tname

    is_user_type = user_field.field_type == "user" or bool(input_data.get("convert_to_user_type"))
    updates: dict[str, Any] = {}
    if input_data.get("convert_to_user_type") and user_field.field_type != "user":
        updates["field_type"] = "user"
    if default_to_me:
        updates["default_value"] = "{{current_user}}"
    if targets:
        updates["auto_populate"] = [
            AutoPopulateRule(
                source_column=src, target_field_name=tgt,
                source=None if is_user_type else "user",
            )
            for src, tgt in targets.items()
        ]
    if updates:
        await field_service.update_field(
            user_field.id, FieldUpdate(**updates), actor_id=actor_id or "system",
        )
    await _commit_schema(db)
    return {
        "table_id": table_id,
        "field_name": field_name,
        "field_type": "user" if is_user_type else user_field.field_type,
        "default_to_current_user": default_to_me,
        "fills": targets,
        "created_columns": created,
        "applies": (
            "Server-side on every new record — forms, grid 'Add record', REST API, "
            "imports and workflows. Changing the user later refreshes the filled columns."
        ),
    }


@register("ai_builder.delete_field")
async def delete_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Drop a column from a table. Cascade-removes the underlying DDL column too.
    Be careful: this is destructive.

    input_data:
      table_name – required
      field_name – required (column to drop)
    """
    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    if not table_name or not field_name:
        raise ValidationError("delete_field requires `table_name` and `field_name`.")

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    field_repo = FieldRepository(db)
    fields, _ = await field_repo.list_by_table(table_id)
    match = next((f for f in fields if f.name.lower() == field_name.lower()), None)
    if not match:
        raise NotFoundError(f"Field '{field_name}' not found on table '{table_name}'.")
    if match.is_system:
        raise ValidationError(
            f"delete_field: '{field_name}' is a system column and cannot be removed."
        )

    field_service = FieldService(db, acting_app_id=app_id)
    await field_service.delete_field(field_id=match.id, actor_id=actor_id or "system")
    await _commit_schema(db)
    return {"deleted": True, "field_name": field_name, "table_name": table_name}


@register("ai_builder.delete_table")
async def delete_table(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete a table and its physical DB backing. Destructive — all rows go too.

    input_data:
      table_name – required (display name of the table to drop)
    """
    table_name = (input_data.get("table_name") or "").strip()
    if not table_name:
        raise ValidationError("delete_table requires `table_name`.")

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    table_service = TableService(db, acting_app_id=app_id)
    await table_service.delete_table(table_id=table_id, actor_id=actor_id or "system")
    await _commit_schema(db)
    return {"deleted": True, "table_name": table_name}


# ── Record picker (a form's "Switch record") ─────────────────────────────────
# Stored in forms.layout_config["picker"] = {title_field, detail_fields,
# search_fields}, by column name so it survives export/import. Read by
# RecordSwitcher; unset keys fall back to the table's title column / column
# order / every text column.

_PICKER_SKIP_TYPES = {"file", "svg", "rich_text", "relation", "multi_select", "uuid", "json"}
_PICKER_TEXTY = {"text", "email", "url", "phone", "textarea", "string", "varchar", "long_text",
                 "select", "sequence", "lookup"}


async def _picker_columns(db: AsyncSession, table_id: str) -> list[Any]:
    from sqlalchemy import select as _select
    from app.models.field import Field

    rows = (await db.execute(
        _select(Field).where(Field.table_id == table_id).order_by(Field.display_order)
    )).scalars().all()
    return [
        f for f in rows
        if not f.is_system and not f.is_primary_key and not f.related_table_id
        and f.field_type not in _PICKER_SKIP_TYPES
    ]


async def _default_picker(db: AsyncSession, table_id: str) -> dict[str, Any]:
    """A record picker that reads well: the table's title column, then what
    tells records apart at a glance — a status, a number or code, a date —
    and search over the identifying text columns."""
    from app.services.record_service import RecordService

    cols = await _picker_columns(db, table_id)
    title = await RecordService(db).title_column(table_id)
    names = {f.name.lower(): f for f in cols}
    title = title if title in names else (cols[0].name if cols else None)

    def rank(f: Any) -> int:
        n = f.name.lower()
        if f.field_type in ("select", "lookup") or n in ("status", "stage", "state"):
            return 0
        if f.field_type == "sequence" or n.endswith(("_number", "_no", "_code", "_id_text")) or n in ("code", "number"):
            return 1
        if f.field_type in ("date", "datetime"):
            return 2
        if f.field_type in _PICKER_TEXTY:
            return 3
        return 4
    rest = [f for f in cols if f.name.lower() != (title or "").lower()]
    details = [f.name for f in sorted(rest, key=lambda f: (rank(f), f.display_order))][:3]
    search = [n for n in [title, *details] if n and names.get(n.lower()) is not None
              and names[n.lower()].field_type in _PICKER_TEXTY]
    search += [f.name for f in cols if f.field_type in _PICKER_TEXTY and f.name not in search][:max(0, 6 - len(search))]
    return {"title_field": title, "detail_fields": details, "search_fields": search}


async def _checked_picker(db: AsyncSession, table_id: str, picker: dict) -> dict[str, Any]:
    """`picker` with every name checked against the table's columns."""
    from sqlalchemy import select as _select
    from app.models.field import Field

    real = {
        n.lower(): n for n in (await db.execute(
            _select(Field.name).where(Field.table_id == table_id)
        )).scalars().all()
    }

    def one(name: Any, key: str) -> str | None:
        if name in (None, ""):
            return None
        hit = real.get(str(name).strip().lower())
        if not hit:
            raise ValidationError(f"record_picker.{key}: the table has no column '{name}'.")
        return hit

    out: dict[str, Any] = {}
    if "title_field" in picker:
        out["title_field"] = one(picker.get("title_field"), "title_field")
    for key, cap in (("detail_fields", 3), ("search_fields", 12)):
        if key in picker:
            vals = picker.get(key) or []
            if not isinstance(vals, list):
                raise ValidationError(f"record_picker.{key} must be a list of column names.")
            if len(vals) > cap:
                raise ValidationError(f"record_picker.{key}: at most {cap} columns.")
            out[key] = [c for c in (one(v, key) for v in vals) if c]
    return out


@register("ai_builder.update_form_layout")
async def update_form_layout(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Update a form's layout — multi-step pages, child sections, success behavior.

    Use after create_form when the user wants more than a flat field list.

    input_data:
      form_name        – required (display name of the existing form)
      steps_config     – optional list, e.g. [{"step": 1, "title": "Basics"}, ...]
      child_sections   – optional list of child-table sections to render inline
      success_config   – optional dict, e.g. {"action": "redirect", "url": "..."}
      is_public        – optional bool
      description      – optional
      related_layout   – optional 'below' | 'tabs': where related grids show.
                         'below' (the default for every form) puts them under
                         the header fields on one page; 'tabs' keeps each grid
                         on its own tab. Only set 'tabs' when the user asks.
      link_child_grids – optional bool: point every child grid at its table's
                         record page (Form Builder › Related Grids › "Rows open
                         on"), fixing missing or wrong targets.
      child_grid_pages – optional [{grid_name, page_name}]: set one grid's
                         target explicitly. page_name '' clears it. The page
                         must be a record page for that grid's table.
      record_picker    – optional {title_field, detail_fields (≤3),
                         search_fields}: what the form's "Switch record" list
                         shows and searches, by column name. Keys you omit are
                         kept; `"auto"` instead of an object recomputes all three.
    """
    from sqlalchemy import select
    from app.models.form import Form

    form_name = (input_data.get("form_name") or "").strip()
    if not form_name:
        raise ValidationError("update_form_layout requires `form_name`.")
    related = (input_data.get("related_layout") or "").strip().lower()
    if related and related not in ("below", "tabs"):
        raise ValidationError("update_form_layout: `related_layout` must be 'below' or 'tabs'.")

    form = (await db.execute(
        select(Form).where(Form.app_id == app_id, Form.name == form_name)
    )).scalar_one_or_none()
    if not form:
        raise NotFoundError(f"Form '{form_name}' not found in this app.")

    updates: dict = {}
    for k in ("description", "is_public", "steps_config", "success_config", "child_sections"):
        if k in input_data:
            updates[k] = input_data[k]
    if related:
        updates["layout_config"] = {**(form.layout_config or {}), "related": related}
    picker_in = input_data.get("record_picker")
    if picker_in is not None:
        if picker_in == "auto":
            picker = await _default_picker(db, form.table_id)
        elif isinstance(picker_in, dict):
            current = dict((form.layout_config or {}).get("picker") or {})
            picker = {**current, **await _checked_picker(db, form.table_id, picker_in)}
        else:
            raise ValidationError("update_form_layout: `record_picker` must be an object or 'auto'.")
        base = updates.get("layout_config") or dict(form.layout_config or {})
        updates["layout_config"] = {**base, "picker": picker}
    linked: list[dict] = []
    if input_data.get("link_child_grids") or input_data.get("child_grid_pages"):
        atts, linked = await _child_grid_targets(
            db, app_id, form,
            auto=bool(input_data.get("link_child_grids")),
            explicit=input_data.get("child_grid_pages") or [],
        )
        updates["data_grid_attachments"] = atts
    if not updates:
        raise ValidationError("update_form_layout: nothing to update.")

    form_service = FormService(db)
    updated = await form_service.update_form(
        form_id=form.id,
        data=FormUpdate(**updates),
        actor_id=actor_id,
    )
    return {
        "form_id": updated.id,
        "form_name": updated.name,
        "is_public": updated.is_public,
        "related_layout": (updated.layout_config or {}).get("related") or "below",
        **({"child_grids": linked} if linked else {}),
        **({"record_picker": (updated.layout_config or {}).get("picker")} if picker_in is not None else {}),
    }


async def _child_grid_targets(
    db: AsyncSession, app_id: str, form: Any, *, auto: bool, explicit: list,
) -> tuple[list[dict], list[dict]]:
    """A form's child-grid attachments with their row targets set, and a
    report per grid. `explicit` ([{grid_name, page_name}]) wins; `auto` fills
    every other grid from its table's record page, replacing a target that is
    missing or not a record page for that table."""
    from sqlalchemy import select as _select
    from app.models.data_grid import DataGrid

    atts = [dict(a) for a in (form.data_grid_attachments or []) if isinstance(a, dict)]
    grid_ids = [a.get("data_grid_id") for a in atts if a.get("data_grid_id")]
    grids = {
        g.id: g for g in (await db.execute(
            _select(DataGrid).where(DataGrid.id.in_(grid_ids))
        )).scalars().all()
    } if grid_ids else {}
    pages_by_table = await _record_pages_by_table(db, app_id)

    wanted: dict[str, str] = {}
    for item in explicit:
        if not isinstance(item, dict):
            continue
        gname = str(item.get("grid_name") or "").strip().lower()
        if gname:
            wanted[gname] = str(item.get("page_name") or "").strip()
    known = {(g.name or "").lower() for g in grids.values()} | {
        (a.get("label") or "").lower() for a in atts
    }
    missing = [g for g in wanted if g not in known]
    if missing:
        raise NotFoundError(f"No child grid named {', '.join(missing)} on form '{form.name}'.")

    report: list[dict] = []
    for a in atts:
        grid = grids.get(a.get("data_grid_id"))
        if grid is None:
            continue
        name = grid.name
        current = a.get("record_page_id")
        key = next((k for k in (name.lower(), (a.get("label") or "").lower()) if k in wanted), None)
        if key is not None:
            page_name = wanted[key]
            if not page_name:
                a.pop("record_page_id", None)
                report.append({"grid": name, "rows_open_on": None})
                continue
            page_id = await _resolve_dashboard_id_by_name(db, app_id, page_name)
            page_table, _ = await _record_page_table_id(db, page_id)
            if page_table != grid.table_id:
                raise ValidationError(
                    f"'{page_name}' is not a record page for {name}'s table — pick a page "
                    "whose form opens that table's records (create_record_page builds one)."
                )
            a["record_page_id"] = page_id
            report.append({"grid": name, "rows_open_on": page_name})
            continue
        if not auto:
            continue
        valid = current and (await _record_page_table_id(db, current))[0] == grid.table_id
        target = current if valid else pages_by_table.get(grid.table_id)
        if target:
            a["record_page_id"] = target
        else:
            a.pop("record_page_id", None)
        page_name = None
        if target:
            from app.models.report import Dashboard as _Dashboard
            page = await db.get(_Dashboard, target)
            page_name = page.name if page else target
        report.append({
            "grid": name,
            "rows_open_on": page_name,
            **({} if target else {"note": "no record page for this table — build one with create_record_page"}),
        })
    return atts, report


_VALIDATION_RULE_TYPES = {
    "required", "min_value", "max_value", "min_length", "max_length",
    "regex", "unique", "cross_field", "custom_sql",
}


@register("ai_builder.create_validation_rule")
async def create_validation_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Attach a validation rule to a table — runs on create / update / delete
    of a record. Common cases: prevent duplicate emails, enforce min/max
    numeric ranges, regex-match phone numbers, etc.

    input_data:
      table_name     – required
      name           – required (rule display name)
      rule_type      – required: one of required | min_value | max_value |
                                  min_length | max_length | regex | unique |
                                  cross_field | custom_sql
      error_message  – required (shown to the user on failure)
      field_name     – optional column the rule applies to (omit for table-wide
                       cross_field / custom_sql rules)
      trigger        – optional 'create' | 'update' | 'delete' | 'all' (default 'all')
      rule_config    – optional rule-type-specific config (regex pattern, min/max,
                       custom SQL, comparison expressions, etc)
      is_active      – optional bool (default true)
    """
    table_name = (input_data.get("table_name") or "").strip()
    name = (input_data.get("name") or "").strip()
    rule_type = (input_data.get("rule_type") or "").strip()
    error_message = (input_data.get("error_message") or "").strip()
    if not table_name or not name or not rule_type or not error_message:
        raise ValidationError(
            "create_validation_rule requires `table_name`, `name`, `rule_type`, and `error_message`."
        )
    if rule_type not in _VALIDATION_RULE_TYPES:
        raise ValidationError(
            f"create_validation_rule: `rule_type` must be one of {sorted(_VALIDATION_RULE_TYPES)}."
        )
    trigger = input_data.get("trigger") or "all"
    if trigger not in ("create", "update", "delete", "all"):
        raise ValidationError(
            "create_validation_rule: `trigger` must be 'create', 'update', 'delete', or 'all'."
        )

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)

    if not input_data.get("force_duplicate"):
        from app.models.table_validation_rule import TableValidationRule as _ValidationRule
        warning = await _check_duplicate_name(
            db, _ValidationRule, name,
            kind="validation_rule",
            update_hint="delete the existing rule and recreate (no system update tool exists)",
            table_id=table_id,
        )
        if warning:
            return warning

    repo = ValidationRuleRepository(db)
    rule = await repo.create(
        table_id,
        ValidationRuleCreate(
            name=name,
            field_name=input_data.get("field_name"),
            trigger=trigger,
            rule_type=rule_type,
            rule_config=input_data.get("rule_config"),
            error_message=error_message,
            is_active=bool(input_data.get("is_active", True)),
        ),
    )
    return {
        "rule_id": rule.id,
        "rule_name": rule.name,
        "rule_type": rule.rule_type,
        "trigger": rule.trigger,
        "table_id": table_id,
    }


# ── Icons: app + dashboard branding ────────────────────────────────────────


# Common lucide-react icon names the platform recognizes. Storing the name
# as a string; the frontend renders the matching React component.
_KNOWN_ICONS = {
    "LayoutDashboard", "Users", "Briefcase", "Building", "Calendar", "Settings",
    "ShoppingCart", "Package", "FileText", "Mail", "Phone", "Globe", "Home",
    "Heart", "Star", "Database", "BarChart2", "PieChart", "TrendingUp",
    "Activity", "DollarSign", "Tag", "Truck", "Wrench", "Sparkles", "Box",
    "Folder", "Bookmark", "Coffee", "Map", "Target", "Zap",
}


def _validate_icon_color(color: str | None) -> str | None:
    if not color:
        return None
    color = color.strip()
    if not color:
        return None
    # Accept #RGB, #RRGGBB, #RRGGBBAA, or named CSS-ish values
    import re as _re
    if not _re.match(r"^#?[0-9a-fA-F]{3,8}$|^[a-zA-Z]+$", color):
        raise ValidationError(
            f"icon_color '{color}' isn't a valid hex (#6C63FF) or named color."
        )
    return color if color.startswith("#") or color.isalpha() else f"#{color}"


@register("ai_builder.update_app_icon")
async def update_app_icon(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Set the icon + color shown for this app in the sidebar and apps list.

    Use this after building so the app isn't represented by the default
    LayoutDashboard icon — pick something matching the app's purpose
    (Users for CRM, Briefcase for sales, Package for inventory, etc).

    input_data:
      icon        – required, a lucide-react icon name (case-sensitive,
                    PascalCase). Examples: Users, Briefcase, Package,
                    ShoppingCart, FileText, Mail, Database, BarChart2,
                    Sparkles, Calendar, Globe, Building, DollarSign.
      icon_color  – optional, hex color (#6C63FF) or CSS color name.
    """
    from sqlalchemy import update as _update
    from app.models.app import App

    icon = (input_data.get("icon") or "").strip()
    if not icon:
        raise ValidationError("update_app_icon requires `icon`.")
    if icon not in _KNOWN_ICONS:
        raise ValidationError(
            f"update_app_icon: `icon` should be a known lucide-react name "
            f"(PascalCase). Common choices: {sorted(list(_KNOWN_ICONS))[:12]}…"
        )
    icon_color = _validate_icon_color(input_data.get("icon_color"))

    await db.execute(
        _update(App)
        .where(App.id == app_id)
        .values(icon=icon, icon_color=icon_color)
    )
    await db.commit()
    return {"app_id": app_id, "icon": icon, "icon_color": icon_color}


@register("ai_builder.configure_portal")
async def configure_portal(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Configure the PUBLISHED PORTAL's chrome — what end users see around the
    app's pages at its published URL.

    Takes effect immediately; no republish needed. Every setting is optional and
    only the ones you pass are changed, so this is safe to call more than once.
    Pass an empty string to clear `home_page` or `shell_page`.

    input_data:
      nav_mode        – optional: "sidebar" (default: a page list down the left),
                        "tabs" (pages as tabs in the header — good for ≤6 pages),
                        or "none" (no built-in navigation at all).
      theme           – optional: the palette the portal OPENS in, so the app
                        has a look of its own instead of inheriting whatever
                        the viewer last picked elsewhere. Light: "light",
                        "lavender", "sky", "sage", "blush", "sand". Dark:
                        "dark", "midnight", "ocean", "forest", "rose",
                        "amber". Or "system" to follow the device. It is a
                        DEFAULT, not a lock — where `show_theme_toggle` is on,
                        a user's own pick still wins and is remembered.
      home_page       – optional: name or id of the page the portal opens on.
                        Defaults to the first visible page, which silently moves
                        when pages are renamed or reordered — so set it
                        explicitly for any app with a real landing page. A hidden
                        page is allowed. "" clears it.
      shell_page      – optional: name or id of a CUSTOM page to render as chrome
                        around every other page. Prefer create_custom_page with
                        variant="shell", which builds one and sets this in a
                        single call. While a shell is set, `nav_mode` is ignored —
                        the shell provides the navigation. "" clears it.
      shell_position  – optional: "top" (a band above the page, the default) or
                        "left" (a rail beside it).
      shell_size      – optional: band height / rail width in px (32–320,
                        default 64).
      show_search, show_notifications, show_ai_chat, show_theme_toggle,
      show_all_apps, show_version_badge, show_breadcrumb
                      – optional booleans, all true by default. Turn off what a
                        focused single-purpose portal doesn't need.
                        `show_breadcrumb` is the trail above the page, built
                        from where the user has actually been, with every step
                        clickable. It shows nothing on the home page. It's the
                        only way out of a drill-down on a device with no
                        browser chrome — an installed PWA, a kiosk, most
                        tablets — so leave it on.
      hide_pages      – optional list of page names (or ids) to take OUT of the
                        portal's sidebar / tabs. They stay reachable from link
                        buttons, drill-downs and record targets — for the
                        DETAIL screens, so the sidebar lists only the main
                        ones. Unlike the settings above it is stored on each
                        page, so it reaches end users with the next publish.
      show_pages      – optional list of page names (or ids) to put back in
                        the navigation.
    """
    from sqlalchemy import select
    from app.models.report import Dashboard

    async def _resolve_page(value: str, *, custom_only: bool) -> str:
        """A page name or id → its id. Scoped to this app, so a stray id can't
        point the portal at another app's page."""
        rows = (await db.execute(
            select(Dashboard).where(Dashboard.app_id == app_id)
        )).scalars().all()
        hit = next(
            (d for d in rows if d.id == value or d.name.strip().lower() == value.lower()),
            None,
        )
        if not hit:
            names = ", ".join(sorted(d.name for d in rows)) or "(no pages yet)"
            raise NotFoundError(f"Page '{value}' not found in this app. Pages: {names}")
        if custom_only and getattr(hit, "page_kind", "standard") != "custom":
            raise ValidationError(
                f"Page '{hit.name}' is a standard widget page, so it cannot be the "
                "portal shell. A shell must be a custom (AI-built) page — build one "
                'with create_custom_page(variant="shell").'
            )
        return hit.id

    patch: dict[str, Any] = {}

    if "nav_mode" in input_data and input_data["nav_mode"] is not None:
        nav_mode = str(input_data["nav_mode"]).strip().lower()
        if nav_mode not in _PORTAL_NAV_MODES:
            raise ValidationError(
                f"configure_portal: `nav_mode` must be one of {list(_PORTAL_NAV_MODES)}, "
                f"got '{nav_mode}'."
            )
        patch["nav_mode"] = nav_mode

    if "theme" in input_data and input_data["theme"] is not None:
        theme = str(input_data["theme"]).strip().lower()
        if theme not in _PORTAL_THEMES:
            raise ValidationError(
                f"configure_portal: `theme` must be one of {list(_PORTAL_THEMES)}, "
                f"got '{theme}'."
            )
        patch["theme"] = theme

    for key, field, custom_only in (
        ("home_page", "home_page_id", False),
        ("shell_page", "shell_page_id", True),
    ):
        if key not in input_data:
            continue
        raw = input_data[key]
        value = "" if raw is None else str(raw).strip()
        patch[field] = await _resolve_page(value, custom_only=custom_only) if value else None

    if "shell_position" in input_data and input_data["shell_position"] is not None:
        pos = str(input_data["shell_position"]).strip().lower()
        if pos not in _PORTAL_SHELL_POSITIONS:
            raise ValidationError(
                f"configure_portal: `shell_position` must be one of "
                f"{list(_PORTAL_SHELL_POSITIONS)}, got '{pos}'."
            )
        patch["shell_position"] = pos

    if "shell_size" in input_data and input_data["shell_size"] is not None:
        try:
            size = int(input_data["shell_size"])
        except (TypeError, ValueError):
            raise ValidationError("configure_portal: `shell_size` must be a number of pixels.")
        if not _SHELL_SIZE_MIN <= size <= _SHELL_SIZE_MAX:
            raise ValidationError(
                f"configure_portal: `shell_size` must be between {_SHELL_SIZE_MIN} and "
                f"{_SHELL_SIZE_MAX} px — below that a band can't hold a button, above it "
                "it's a page rather than chrome."
            )
        patch["shell_size"] = size

    for flag in _PORTAL_FLAGS:
        if flag in input_data and input_data[flag] is not None:
            patch[flag] = bool(input_data[flag])

    # Page visibility: (key, hidden?) — resolved up front so a typo in either
    # list fails the call before anything is written.
    visibility: list[tuple[Dashboard, bool]] = []
    for key, hidden in (("hide_pages", True), ("show_pages", False)):
        raw = input_data.get(key)
        if raw is None:
            continue
        if isinstance(raw, str):
            raw = [raw]
        if not isinstance(raw, list):
            raise ValidationError(f"configure_portal: `{key}` must be a list of page names.")
        for value in raw:
            value = str(value or "").strip()
            if not value:
                continue
            page_id = await _resolve_page(value, custom_only=False)
            page = await db.get(Dashboard, page_id)
            visibility.append((page, hidden))
    clash = {p.name for p, h in visibility if h} & {p.name for p, h in visibility if not h}
    if clash:
        raise ValidationError(
            f"configure_portal: {sorted(clash)} is in both `hide_pages` and "
            "`show_pages` — pick one."
        )

    if not patch and not visibility:
        raise ValidationError(
            "configure_portal: pass at least one setting to change "
            f"(nav_mode, theme, home_page, shell_page, shell_position, shell_size, "
            f"{', '.join(_PORTAL_FLAGS)}, hide_pages, show_pages)."
        )

    hidden_now: list[str] = []
    shown_now: list[str] = []
    if visibility:
        from datetime import datetime as _dt
        from sqlalchemy.orm.attributes import flag_modified as _flag_modified

        for page, hidden in visibility:
            layout = dict(page.layout or {})
            _set_layout_hidden(layout, hidden)
            page.layout = layout
            page.updated_at = _dt.utcnow()
            _flag_modified(page, "layout")
            (hidden_now if hidden else shown_now).append(page.name)
        await db.commit()

    if patch:
        portal = await _merge_portal_config(db, app_id, patch)
    else:
        from app.models.app import App
        app = await db.get(App, app_id)
        portal = dict(((app.config or {}) if app else {}).get("portal") or {})

    parts: list[str] = []
    if patch:
        parts.append(
            f"Published portal updated: {', '.join(f'{k}={v!r}' for k, v in patch.items())}."
        )
    if hidden_now:
        parts.append(f"Hidden from navigation: {', '.join(hidden_now)}.")
    if shown_now:
        parts.append(f"Back in navigation: {', '.join(shown_now)}.")
    if visibility:
        parts.append(
            "Page visibility is stored on the pages, so it reaches end users with "
            "the next publish_app — the portal settings above apply immediately."
        )
    hint = " ".join(parts)
    if portal.get("shell_page_id") and "nav_mode" in patch:
        hint += (
            " NOTE: a shell page is set, so nav_mode is stored but not used — the "
            "shell provides the navigation. Clear the shell to use it."
        )
    result: dict[str, Any] = {"app_id": app_id, "portal": portal, "hint": hint}
    if hidden_now:
        result["hidden_pages"] = hidden_now
    if shown_now:
        result["shown_pages"] = shown_now
    return result


@register("ai_builder.update_dashboard_icon")
async def update_dashboard_icon(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Set the icon shown for a dashboard/page in the app sidebar.

    Stored on the dashboard's layout JSON so the existing tab layout is
    preserved. Use distinct icons across pages so users can scan-navigate.

    input_data:
      dashboard_name – required (display name of the existing dashboard)
      icon           – required, lucide-react icon name (PascalCase)
      icon_color     – optional, hex color or CSS name
    """
    from datetime import datetime as _dt
    from sqlalchemy import select
    from app.models.report import Dashboard

    dashboard_name = (input_data.get("dashboard_name") or "").strip()
    icon = (input_data.get("icon") or "").strip()
    if not dashboard_name or not icon:
        raise ValidationError("update_dashboard_icon requires `dashboard_name` and `icon`.")
    if icon not in _KNOWN_ICONS:
        raise ValidationError(
            f"update_dashboard_icon: `icon` should be a known lucide-react name "
            f"(PascalCase). Common choices: {sorted(list(_KNOWN_ICONS))[:12]}…"
        )
    icon_color = _validate_icon_color(input_data.get("icon_color"))

    dashboard = (await db.execute(
        select(Dashboard).where(
            Dashboard.app_id == app_id, Dashboard.name == dashboard_name
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(f"Dashboard '{dashboard_name}' not found in this app.")

    layout = dict(dashboard.layout or {})
    layout["icon"] = icon
    if icon_color is not None:
        layout["iconColor"] = icon_color
    dashboard.layout = layout
    dashboard.updated_at = _dt.utcnow()
    from sqlalchemy.orm.attributes import flag_modified as _flag_modified
    _flag_modified(dashboard, "layout")
    await db.commit()
    await db.refresh(dashboard)
    return {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "icon": icon,
        "icon_color": icon_color,
    }


# ── Updates / surgical removals on existing components ─────────────────────


@register("ai_builder.update_report")
async def update_report(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Modify an existing report — rename, change report_type, swap chart sub-shape,
    update config (group_by, filters, etc), or repoint at a different table.

    USE THIS INSTEAD OF create_report when the user is editing an existing chart
    or report. Recreating produces duplicates with stale IDs that break dashboard
    widget references.

    input_data:
      report_name   – required (current display name to look up the report)
      new_name      – optional (renames it)
      report_type   – optional: table | summary | chart | map | kanban | schedule | timesheet
      chart_type    – optional: bar | line | pie | area (folded into config.chart_type)
      table_name    – optional (repoint at a different source table)
      config        – optional dict, MERGED into the existing config (not replaced)
                       — chart_type and group_by etc are applied on top of
                       what's already there.
    """
    from sqlalchemy import select
    from app.models.report import Report

    report_name = (input_data.get("report_name") or "").strip()
    if not report_name:
        raise ValidationError("update_report requires `report_name`.")

    report = (await db.execute(
        select(Report).where(Report.app_id == app_id, Report.name == report_name)
    )).scalar_one_or_none()
    if not report:
        raise NotFoundError(f"Report '{report_name}' not found in this app.")

    updates: dict = {}
    new_name = (input_data.get("new_name") or "").strip()
    if new_name:
        updates["name"] = new_name
    new_report_type = (input_data.get("report_type") or "").strip()
    if new_report_type:
        if new_report_type not in _REPORT_TYPES:
            raise ValidationError(
                f"update_report: `report_type` must be one of {sorted(_REPORT_TYPES)}."
            )
        updates["report_type"] = new_report_type

    # Merge config (don't replace) so partial updates work intuitively.
    config_merge = input_data.get("config")
    chart_type = (input_data.get("chart_type") or "").strip()
    effective_report_type = new_report_type or report.report_type
    merged: dict | None = None
    if config_merge is not None or chart_type:
        merged = dict(report.config or {})
        if isinstance(config_merge, dict):
            merged.update(config_merge)
        if effective_report_type == "chart":
            if chart_type:
                if chart_type not in _CHART_TYPES:
                    raise ValidationError(
                        f"update_report: chart `chart_type` must be one of {sorted(_CHART_TYPES)}."
                    )
                merged["chart_type"] = chart_type
            group_by = str(merged.get("group_by") or "").strip()
            if not group_by:
                raise ValidationError(
                    "update_report: chart reports require `config.group_by` — "
                    "the column to bucket records by. (x_key/y_keys are not "
                    "consumed by the chart renderer, so they don't fix this.)"
                )
            merged["group_by"] = group_by
        if effective_report_type == "map":
            if not (merged.get("lat_field") and merged.get("lng_field")):
                raise ValidationError(
                    "update_report: map reports require `config.lat_field` and "
                    "`config.lng_field`."
                )
        updates["config"] = merged

    table_name = (input_data.get("table_name") or "").strip()
    new_table_id: str | None = None
    if table_name:
        new_table_id = await _resolve_table_id_by_name(db, app_id, table_name)
        updates["table_id"] = new_table_id

    # Cross-check chart group_by against the source table's columns, and
    # mirror table_id + x_field/y_field into config so the Charts page sees
    # a configured chart (it reads config.table_id / x_field / y_field /
    # y_aggregation rather than the top-level table_id + group_by).
    if effective_report_type == "chart":
        effective_cfg = merged if merged is not None else (report.config or {})
        gb = str((effective_cfg or {}).get("group_by") or "").strip()
        effective_table_id = new_table_id or report.table_id
        if gb and effective_table_id:
            field_repo = FieldRepository(db)
            fields, _ = await field_repo.list_by_table(effective_table_id)
            field_names = {f.name for f in fields}
            if gb not in field_names:
                raise ValidationError(
                    f"update_report: `config.group_by='{gb}'` is not a column on "
                    f"the source table. Real columns are: {sorted(field_names)}."
                )
        elif gb and not effective_table_id:
            raise ValidationError(
                "update_report: chart has no source table. Pass `table_name` so "
                "the chart has something to query."
            )
        if merged is not None and effective_table_id:
            merged.setdefault("table_id", effective_table_id)
            if gb:
                merged.setdefault("x_field", gb)
            merged.setdefault("y_field", merged.get("y_field") or "count")
            merged.setdefault("y_aggregation", merged.get("y_aggregation") or "count")
            updates["config"] = merged

    # Map — same column-existence check as create_report: hallucinated
    # lat/lng columns silently render a blank map.
    if effective_report_type == "map":
        effective_cfg = merged if merged is not None else (report.config or {})
        effective_table_id = new_table_id or report.table_id
        if effective_table_id:
            field_repo = FieldRepository(db)
            fields, _ = await field_repo.list_by_table(effective_table_id)
            field_names = {f.name for f in fields}
            lat = (effective_cfg or {}).get("lat_field")
            lng = (effective_cfg or {}).get("lng_field")
            missing = [c for c in (lat, lng) if c and c not in field_names]
            if missing:
                raise ValidationError(
                    f"update_report: map columns {missing} are not on the "
                    f"source table. Real columns are: {sorted(field_names)}. "
                    "Add the columns with `add_field` (field_type='number') "
                    "or point lat_field/lng_field at existing numeric columns."
                )

    # Kanban — validate/promote column_field, title_field, column_order,
    # secondary_fields against the source table. Same shape as create_report.
    if effective_report_type == "kanban":
        effective_cfg = merged if merged is not None else (report.config or {})
        effective_table_id = new_table_id or report.table_id
        if effective_table_id:
            field_repo = FieldRepository(db)
            fields, _ = await field_repo.list_by_table(effective_table_id)
            field_by_name = {f.name: f for f in fields}
            field_names = set(field_by_name.keys())

            cf = str(
                (effective_cfg or {}).get("column_field")
                or (effective_cfg or {}).get("group_by")
                or ""
            ).strip()
            if cf and cf not in field_names:
                raise ValidationError(
                    f"update_report: `config.column_field='{cf}'` is not a column "
                    f"on the source table. Real columns are: {sorted(field_names)}."
                )
            tf = str((effective_cfg or {}).get("title_field") or "").strip()
            if tf and tf not in field_names:
                raise ValidationError(
                    f"update_report: `config.title_field='{tf}'` is not a column "
                    f"on the source table. Real columns are: {sorted(field_names)}."
                )
            sec_in = (effective_cfg or {}).get("secondary_fields") or []
            if sec_in and not isinstance(sec_in, list):
                raise ValidationError(
                    "update_report: `config.secondary_fields` must be a list."
                )
            for s in sec_in or []:
                if str(s).strip() and str(s).strip() not in field_names:
                    raise ValidationError(
                        f"update_report: secondary_field '{s}' is not a column "
                        f"on the source table. Real columns are: {sorted(field_names)}."
                    )
            # If the column_field is a lookup, remap any label-shaped
            # column_order entries to the lookup option's `value` so we
            # don't render duplicate swimlanes (label vs. underlying value).
            if cf:
                col_meta = field_by_name.get(cf)
                col_lookup_id = (
                    col_meta.formula
                    if col_meta and (col_meta.field_type or "").lower() == "lookup"
                    else None
                )
                if col_lookup_id:
                    from app.models.lookup import Lookup
                    lookup_row = await db.get(Lookup, col_lookup_id)
                    lookup_options = (lookup_row.options if lookup_row else None) or []
                    valid_values = {str(o.get("value")) for o in lookup_options if "value" in o}
                    label_to_value = {
                        str(o.get("label")): str(o.get("value"))
                        for o in lookup_options
                        if o.get("label") is not None and o.get("value") is not None
                    }
                    raw_order = (effective_cfg or {}).get("column_order") or []
                    if isinstance(raw_order, list):
                        remapped: list[str] = []
                        for v in raw_order:
                            s = str(v)
                            if s in valid_values:
                                remapped.append(s)
                            elif s in label_to_value:
                                remapped.append(label_to_value[s])
                            else:
                                raise ValidationError(
                                    f"update_report: kanban column_order entry "
                                    f"{s!r} doesn't match any option on lookup "
                                    f"field '{cf}'."
                                )
                        seen: set[str] = set()
                        deduped = [v for v in remapped if not (v in seen or seen.add(v))]
                        if not deduped and lookup_options:
                            deduped = [str(o["value"]) for o in lookup_options if "value" in o]
                        if merged is not None:
                            merged["column_order"] = deduped

            if merged is not None:
                merged.setdefault("table_id", effective_table_id)
                if cf:
                    merged["column_field"] = cf
                if tf:
                    merged["title_field"] = tf
                merged.setdefault("column_order", merged.get("column_order") or [])
                merged.setdefault("secondary_fields", merged.get("secondary_fields") or [])
                updates["config"] = merged

    # Schedule — validate/promote date_field, title_field, end_date_field
    # against the source table. Mirrors create_report's schedule branch so
    # editing a schedule doesn't leave required slots empty.
    if effective_report_type == "schedule":
        effective_cfg = merged if merged is not None else (report.config or {})
        effective_table_id = new_table_id or report.table_id
        if effective_table_id:
            field_repo = FieldRepository(db)
            fields, _ = await field_repo.list_by_table(effective_table_id)
            field_names = {f.name for f in fields}
            for slot in ("date_field", "end_date_field", "title_field"):
                v = str((effective_cfg or {}).get(slot) or "").strip()
                if v and v not in field_names:
                    raise ValidationError(
                        f"update_report: schedule `config.{slot}='{v}'` is not "
                        f"a column on the source table. Real columns are: "
                        f"{sorted(field_names)}."
                    )
            if merged is not None:
                merged.setdefault("table_id", effective_table_id)
                updates["config"] = merged

    if not updates:
        raise ValidationError("update_report: nothing to update.")

    report_service = ReportService(db)
    updated = await report_service.update_report(
        report_id=report.id, data=ReportUpdate(**updates), actor_id=actor_id,
    )
    return {
        "report_id": updated.id,
        "report_name": updated.name,
        "report_type": updated.report_type,
        "chart_type": (updated.config or {}).get("chart_type"),
        "table_id": updated.table_id,
    }


@register("ai_builder.update_workflow")
async def update_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Modify an existing workflow's metadata — rename, change description,
    flip trigger_type / table_id / cron_expression / is_active.

    Does NOT change the workflow's STEPS — for that, call save_workflow_steps.
    For attaching ADDITIONAL triggers, call add_workflow_trigger.

    USE THIS INSTEAD OF create_workflow when editing an existing workflow.

    input_data:
      workflow_name    – required
      new_name         – optional
      description      – optional
      table_name       – optional (repoint at a different table for record_* triggers)
      trigger_type     – optional: manual | record_created | record_updated |
                                    record_deleted | scheduled | webhook
      cron_expression  – optional (required when switching to trigger_type='scheduled')
      is_active        – optional bool
    """
    from sqlalchemy import select
    from app.models.workflow import Workflow

    workflow_name = (input_data.get("workflow_name") or "").strip()
    if not workflow_name:
        raise ValidationError("update_workflow requires `workflow_name`.")

    workflow = (await db.execute(
        select(Workflow).where(Workflow.app_id == app_id, Workflow.name == workflow_name)
    )).scalar_one_or_none()
    if not workflow:
        raise NotFoundError(f"Workflow '{workflow_name}' not found in this app.")

    updates: dict = {}
    new_name = (input_data.get("new_name") or "").strip()
    if new_name:
        updates["name"] = new_name
    if "description" in input_data:
        updates["description"] = input_data.get("description")
    if "is_active" in input_data:
        updates["is_active"] = bool(input_data.get("is_active"))

    table_name = (input_data.get("table_name") or "").strip()
    if table_name:
        updates["table_id"] = await _resolve_table_id_by_name(db, app_id, table_name)

    new_trigger = (input_data.get("trigger_type") or "").strip()
    if new_trigger:
        updates["trigger_type"] = new_trigger

    cron_expression = input_data.get("cron_expression")
    if cron_expression is not None:
        updates["cron_expression"] = cron_expression

    # Cross-field validation: if switching to scheduled, cron must be set
    # (either now or already on the row).
    effective_trigger = new_trigger or workflow.trigger_type
    effective_cron = (
        cron_expression if cron_expression is not None else workflow.cron_expression
    )
    if effective_trigger == "scheduled" and not effective_cron:
        raise ValidationError(
            "update_workflow: switching to `scheduled` trigger requires a `cron_expression`."
        )

    if not updates:
        raise ValidationError("update_workflow: nothing to update.")

    workflow_service = WorkflowService(db)
    updated = await workflow_service.update_workflow(
        workflow_id=workflow.id, data=WorkflowUpdate(**updates), actor_id=actor_id,
    )
    return {
        "workflow_id": updated.id,
        "workflow_name": updated.name,
        "trigger_type": updated.trigger_type,
        "cron_expression": updated.cron_expression,
        "is_active": updated.is_active,
    }


@register("ai_builder.remove_dashboard_widget")
async def remove_dashboard_widget(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Surgically remove ONE widget from a dashboard. Match by widget title,
    by source_name (the report/form/table it points at), or by widget_type.

    Use this when the user says "remove the chart from the sales page" — don't
    rebuild the whole dashboard.

    input_data:
      dashboard_name – required
      title          – optional (widget title to match)
      source_name    – optional (name of the report/form/table the widget points at)
      widget_type    – optional (e.g. 'link'). Buttons carry no title, so this
                       is how they are found; `title` then matches a button's
                       label as well as a title.
      all_matches    – optional bool. Remove EVERY matching widget instead of
                       the first — e.g. widget_type='link' clears a page's
                       buttons in one call.
      At least one of `title`, `source_name` or `widget_type` must be
      provided; every one passed must match. Without `all_matches` only the
      FIRST match is removed (call again to remove more).
    """
    from datetime import datetime as _dt
    from sqlalchemy import select
    from app.models.report import Dashboard

    dashboard_name = (input_data.get("dashboard_name") or "").strip()
    title = (input_data.get("title") or "").strip()
    source_name = (input_data.get("source_name") or "").strip()
    widget_type = (input_data.get("widget_type") or "").strip()
    all_matches = bool(input_data.get("all_matches"))
    if not dashboard_name:
        raise ValidationError("remove_dashboard_widget requires `dashboard_name`.")
    if not title and not source_name and not widget_type:
        raise ValidationError(
            "remove_dashboard_widget requires at least one of `title`, `source_name` "
            "or `widget_type` to identify the widget."
        )

    dashboard = (await db.execute(
        select(Dashboard).where(
            Dashboard.app_id == app_id, Dashboard.name == dashboard_name
        )
    )).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(f"Dashboard '{dashboard_name}' not found in this app.")

    # Resolve source_name → source_id for matching.
    source_id_to_match: str | None = None
    if source_name:
        # Try report first (most common), then form, then table.
        from app.models.form import Form
        from app.models.report import Report
        report = (await db.execute(
            select(Report).where(Report.app_id == app_id, Report.name == source_name)
        )).scalar_one_or_none()
        if report:
            source_id_to_match = report.id
        else:
            form = (await db.execute(
                select(Form).where(Form.app_id == app_id, Form.name == source_name)
            )).scalar_one_or_none()
            if form:
                source_id_to_match = form.id
            else:
                # Fall back to table lookup
                try:
                    source_id_to_match = await _resolve_table_id_by_name(db, app_id, source_name)
                except NotFoundError:
                    raise NotFoundError(
                        f"remove_dashboard_widget: no report / form / table named '{source_name}'."
                    )

    layout: dict = dict(dashboard.layout or {})
    tabs = list(layout.get("tabs") or [])
    removed: list[dict] = []

    for tab in tabs:
        rows = list(tab.get("rows") or [])
        new_rows = []
        for row in rows:
            cells = list(row.get("cells") or [])
            kept_cells = []
            for cell in cells:
                w = cell.get("widget")
                if (
                    (all_matches or not removed)
                    and w and _widget_matches(w, title, source_id_to_match, widget_type)
                ):
                    removed.append(w)
                    continue  # drop this cell
                kept_cells.append(cell)
            # Drop the whole row if it ends up empty (no cells with widgets).
            if kept_cells and any(c.get("widget") for c in kept_cells):
                if len(kept_cells) != len(cells) and not any(c.get("span") for c in kept_cells):
                    # Equal-slot row: one slot per remaining cell, or the gap
                    # the removed widget left stays on the page.
                    row["columns"] = len(kept_cells)
                row["cells"] = kept_cells
                new_rows.append(row)
        tab["rows"] = new_rows
    layout["tabs"] = tabs

    if not removed:
        raise NotFoundError(
            "remove_dashboard_widget: no widget on this dashboard matched the given "
            "title / source_name / widget_type."
        )
    removed_widget = removed[0]

    dashboard.layout = layout
    dashboard.updated_at = _dt.utcnow()
    from sqlalchemy.orm.attributes import flag_modified as _flag_modified
    _flag_modified(dashboard, "layout")
    await db.commit()
    await db.refresh(dashboard)
    return {
        "dashboard_id": dashboard.id,
        "dashboard_name": dashboard.name,
        "removed_widget_id": removed_widget.get("id"),
        "removed_widget_title": removed_widget.get("title"),
        "removed_widget_type": removed_widget.get("type"),
        "removed_count": len(removed),
    }


def _widget_matches(
    widget: dict, title: str, source_id: str | None, widget_type: str = "",
) -> bool:
    """Every filter that is set must pass; any one alone is sufficient.

    `title` also matches a button's label: link and action widgets carry their
    text on the button and usually have no title at all.
    """
    if title:
        label = str((widget.get("config") or {}).get("button_label") or "")
        names = {(widget.get("title") or "").strip().lower(), label.strip().lower()}
        if title.lower() not in names:
            return False
    if source_id and widget.get("source_id") != source_id:
        return False
    if widget_type and _widget_kind(widget) != widget_type:
        return False
    return bool(title or source_id or widget_type)


async def _resolve_tool_ids_by_names(
    db: AsyncSession, app_id: str, names: list[str]
) -> list[str]:
    """Look up tool IDs by display name, allowing user tools in this app AND
    platform system tools (app_id IS NULL, is_system=true).

    Used by create_agent to attach tools by name. Raises NotFoundError if any
    name doesn't resolve. Preserves caller order so the agent's tool list
    reflects the order it asked for.
    """
    from sqlalchemy import or_, select as _select
    from app.models.tool import Tool
    cleaned = [n.strip() for n in names if isinstance(n, str) and n.strip()]
    if not cleaned:
        return []
    rows = (await db.execute(
        _select(Tool).where(
            Tool.name.in_(cleaned),
            or_(Tool.app_id == app_id, Tool.is_system.is_(True)),
        )
    )).scalars().all()
    by_name: dict[str, str] = {t.name: t.id for t in rows}
    missing = [n for n in cleaned if n not in by_name]
    if missing:
        raise NotFoundError(
            f"Tool(s) not found in this app or system tools: {missing}. "
            "Pass the exact tool name (e.g. 'ai_builder.create_form' for system "
            "tools, or the display name for tools created in this app)."
        )
    return [by_name[n] for n in cleaned]


async def _resolve_workflow_tool_nodes(
    db: AsyncSession, app_id: str, parsed_nodes: list
) -> None:
    """Resolve each `action_type='tool'` node's tool reference to a real
    `action_config.tool_id`, mutating the node in place.

    The agent knows tools by NAME, not by UUID, so it routinely puts a name (or
    nothing) where the engine expects `tool_id` — which then fails at run time
    with "Tool: tool_id is required". Here we accept a reference under
    `tool_id`, `tool_name`, or `tool` (id OR display name), look it up among this
    app's tools + platform system tools, and rewrite `tool_id` to the real id.
    Unresolved references raise so the agent fixes the step (or creates the tool
    first) instead of shipping a workflow that dies on its first run.
    """
    from sqlalchemy import or_, select as _select
    from app.models.tool import Tool

    problems: list[str] = []
    for n in parsed_nodes:
        if (n.node_type or "").strip() != "action" or (n.action_type or "").strip() != "tool":
            continue
        cfg = dict(n.action_config or {})
        ref = str(cfg.get("tool_id") or cfg.get("tool_name") or cfg.get("tool") or "").strip()
        if not ref:
            problems.append(f"node {n.id!r} ({n.label or 'Run Tool'}): no tool specified")
            continue
        row = (await db.execute(
            _select(Tool).where(
                or_(Tool.id == ref, Tool.name == ref),
                or_(Tool.app_id == app_id, Tool.is_system.is_(True)),
            )
        )).scalars().first()
        if not row:
            problems.append(f"node {n.id!r} ({n.label or 'Run Tool'}): tool {ref!r} not found")
            continue
        cfg["tool_id"] = row.id
        cfg.pop("tool_name", None)
        cfg.pop("tool", None)

        # Require that the node maps every REQUIRED input of the tool's schema.
        # Otherwise the tool runs with missing inputs and fails at run time (e.g.
        # an invoice parser called with an empty file_base64). A present key with
        # a non-empty template/value counts as mapped; we can't check the token
        # resolves, only that the author wired something.
        schema = row.input_schema if isinstance(row.input_schema, dict) else {}
        required = schema.get("required") or []
        input_map = cfg.get("input") if isinstance(cfg.get("input"), dict) else {}
        missing_inputs = [
            k for k in required
            if k not in input_map
            or (isinstance(input_map[k], str) and not input_map[k].strip())
        ]
        if missing_inputs:
            problems.append(
                f"node {n.id!r} ({n.label or 'Run Tool'}): tool {row.name!r} requires "
                f"input(s) {missing_inputs}, but action_config.input doesn't map them. "
                "Map each required input to a value or template "
                "(e.g. {{record.field}} or {{context.some_key}})."
            )
            continue

        n.action_config = cfg

    if problems:
        raise ValidationError(
            "Run Tool node(s) aren't ready to run:\n  - "
            + "\n  - ".join(problems)
            + "\n  Set action_config.tool_id to the tool's exact display name or id, "
            "and map all of the tool's required inputs. Create the tool first with "
            "create_tool if it doesn't exist."
        )


@register("ai_builder.create_agent")
async def create_agent(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a user-defined agent in this app. The agent shows up on the
    Agents page and can be opened in a chat widget; users invoke it the same
    way they invoke the App Builder system agent.

    The optional `tool_names` list attaches existing tools at creation time.
    Each name is resolved against (a) tools in this app and (b) platform
    system tools (`ai_builder.*` etc) — anything else raises. Attach more
    tools later through the Agents page if needed.

    input_data:
      name           – required (display name shown in the agent list)
      description    – optional one-liner shown under the name
      system_prompt  – optional but strongly recommended (defines the agent's role)
      model          – optional Anthropic model id (default Haiku 4.5 — fast & cheap)
      max_tokens     – optional output cap (default 2048)
      tool_names     – optional list of tool names to attach
    """
    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("create_agent requires `name`.")

    tool_names = input_data.get("tool_names") or []
    if tool_names and not isinstance(tool_names, list):
        raise ValidationError("create_agent: `tool_names` must be a list of strings.")

    if not input_data.get("force_duplicate"):
        from app.models.agent import Agent as _Agent
        warning = await _check_duplicate_name(
            db, _Agent, name,
            kind="agent",
            update_hint=(
                "open the Agents page in the UI to edit name, prompt, model, "
                "or attached tools (no system tool exists to update agents)"
            ),
            app_id=app_id,
        )
        if warning:
            return warning

    agent_service = AgentService(db)
    agent = await agent_service.create_agent(
        app_id=app_id,
        data=AgentCreate(
            name=name,
            description=input_data.get("description") or None,
            system_prompt=input_data.get("system_prompt") or None,
            model=input_data.get("model") or "claude-haiku-4-5-20251001",
            max_tokens=int(input_data.get("max_tokens") or 2048),
        ),
        actor_id=actor_id,
    )

    attached_ids: list[str] = []
    if tool_names:
        attached_ids = await _resolve_tool_ids_by_names(db, app_id, tool_names)
        await agent_service.set_tools(agent.id, attached_ids)

    return {
        "agent_id": agent.id,
        "agent_name": agent.name,
        "model": agent.model,
        "tools_attached": len(attached_ids),
    }


@register("ai_builder.create_tool")
async def create_tool(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a user-defined tool in this app. The tool can then be attached to
    agents (via create_agent's `tool_names` or from the Agents page) and
    invoked by them.

    `code` is the executable body Pike runs when an agent calls the tool —
    sandboxed Python that receives the `input_data` dict (matching the
    declared `input_schema`) and returns a JSON-serializable result. Keep
    `input_schema` strict so the agent passes correctly-shaped inputs.

    input_data:
      name          – required (the tool's identifier; agents reference this name)
      description   – optional but strongly recommended (Claude reads this to
                      decide when to invoke the tool)
      code          – optional executable body (defaults to empty for stubs)
      input_schema  – optional JSON Schema dict describing accepted inputs
    """
    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("create_tool requires `name`.")

    schema = input_data.get("input_schema")
    if schema is not None and not isinstance(schema, dict):
        raise ValidationError("create_tool: `input_schema` must be a JSON object.")

    if not input_data.get("force_duplicate"):
        from app.models.tool import Tool as _Tool
        warning = await _check_duplicate_name(
            db, _Tool, name,
            kind="tool",
            update_hint="call update_tool to change its description, code or input_schema",
            app_id=app_id,
        )
        if warning:
            return warning

    tool_service = ToolService(db)
    tool = await tool_service.create_tool(
        app_id=app_id,
        data=ToolCreate(
            name=name,
            description=input_data.get("description") or None,
            code=input_data.get("code") or "",
            input_schema=schema,
        ),
        actor_id=actor_id,
    )

    return {
        "tool_id": tool.id,
        "tool_name": tool.name,
    }


async def _user_tool_by_name(db: AsyncSession, app_id: str, name: str):
    """This app's own tool called `name` (case-insensitive). System tools are
    not the builder's to change."""
    from sqlalchemy import func, select as _select
    from app.models.tool import Tool as _Tool

    if not name:
        raise ValidationError("Pass the tool's `name`.")
    tool = (await db.execute(
        _select(_Tool).where(
            _Tool.app_id == app_id, _Tool.is_system.is_(False),
            func.lower(_Tool.name) == name.lower(),
        )
    )).scalars().first()
    if tool is None:
        raise NotFoundError(f"No tool named '{name}' in this app.")
    return tool


@register("ai_builder.update_tool")
async def update_tool(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Change a tool in place — its name, description, code or input_schema.
    Only the keys you pass change.

    input_data:
      name          – required, the tool's current name
      new_name      – optional
      description   – optional
      code          – optional
      input_schema  – optional JSON Schema object
    """
    from app.schemas.tool import ToolUpdate

    tool = await _user_tool_by_name(db, app_id, (input_data.get("name") or "").strip())
    updates: dict[str, Any] = {}
    if (new_name := (input_data.get("new_name") or "").strip()):
        updates["name"] = new_name
    for key in ("description", "code"):
        if key in input_data:
            updates[key] = input_data[key]
    if "input_schema" in input_data:
        if input_data["input_schema"] is not None and not isinstance(input_data["input_schema"], dict):
            raise ValidationError("update_tool: `input_schema` must be a JSON object.")
        updates["input_schema"] = input_data["input_schema"]
    if not updates:
        raise ValidationError("update_tool: pass at least one of new_name, description, code, input_schema.")
    updated = await ToolService(db).update_tool(tool.id, ToolUpdate(**updates), actor_id=actor_id)
    await db.commit()
    return {"tool_id": updated.id, "tool_name": updated.name, "updated": sorted(updates)}


@register("ai_builder.delete_tool")
async def delete_tool(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete one of this app's tools. Agents that had it lose it (reported).
    A workflow step that calls it would break, so those are refused unless
    `force=true` — remove or change those steps first.

    input_data:
      name  – required, the tool's name
      force – optional bool, delete even when workflow steps call it
    """
    from sqlalchemy import select as _select
    from app.models.agent import Agent
    from app.models.agent_tool import AgentTool
    from app.models.workflow import Workflow, WorkflowStep

    tool = await _user_tool_by_name(db, app_id, (input_data.get("name") or "").strip())
    steps = (await db.execute(
        _select(Workflow.name, WorkflowStep.label, WorkflowStep.action_config)
        .join(WorkflowStep, WorkflowStep.workflow_id == Workflow.id)
        .where(Workflow.app_id == app_id)
    )).all()
    used_by = sorted({
        f"{wf} › {label or 'step'}" for wf, label, cfg in steps
        if isinstance(cfg, dict) and cfg.get("tool_id") == tool.id
    })
    if used_by and not input_data.get("force"):
        raise ValidationError(
            f"Tool '{tool.name}' is called by workflow step(s): {', '.join(used_by)}. "
            "Remove or change those steps first, or pass force=true to delete anyway "
            "(the steps will then fail)."
        )
    agents = (await db.execute(
        _select(Agent.name).join(AgentTool, AgentTool.agent_id == Agent.id)
        .where(AgentTool.tool_id == tool.id)
    )).scalars().all()
    name = tool.name
    await ToolService(db).delete_tool(tool.id, actor_id=actor_id)
    await db.commit()
    return {
        "deleted": True,
        "tool_name": name,
        "removed_from_agents": sorted(agents),
        "workflow_steps_now_broken": used_by,
    }


@register("ai_builder.run_workflow")
async def run_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Fire an existing workflow by name and return its run result.

    Why this exists: workflows are the supported, audited path for Pike-side
    side effects (create/update/delete records, send emails). User-defined
    tools can issue outbound HTTP directly, but writing records belongs in a
    workflow so the changes show up in run history and audit logs. The App
    Builder packages such actions into a workflow with a `manual` trigger;
    this tool is how the agent fires that workflow during conversation.

    The agent must resolve the workflow by its display name within the
    current app — cross-app invocation is not allowed. The optional `record`
    payload becomes the workflow's initial trigger record (workflows read it
    as `{{trigger.<field>}}` in their step configs).

    input_data:
      workflow_name  – required (display name of an existing workflow in this app)
      record         – optional dict payload exposed to workflow steps as the
                       trigger record (e.g. {"name": "Acme", "stage": "new"})
    """
    from sqlalchemy import select as _select
    from app.models.workflow import Workflow as _Workflow
    from app.workflow.engine import run_workflow_by_id

    workflow_name = (input_data.get("workflow_name") or "").strip()
    if not workflow_name:
        raise ValidationError("run_workflow requires `workflow_name`.")

    workflow = (await db.execute(
        _select(_Workflow).where(
            _Workflow.app_id == app_id, _Workflow.name == workflow_name
        )
    )).scalar_one_or_none()
    if not workflow:
        raise NotFoundError(
            f"Workflow '{workflow_name}' not found in this app. "
            "Use ai_builder.inspect_schema to list existing workflows."
        )

    record = input_data.get("record") or {}
    if not isinstance(record, dict):
        raise ValidationError("run_workflow: `record` must be a JSON object.")

    result = await run_workflow_by_id(
        db, workflow_id=workflow.id, record=record, trigger_type="manual",
    )
    return {
        "workflow_id": workflow.id,
        "workflow_name": workflow.name,
        "run": result,
    }


# ── DataGrid ───────────────────────────────────────────────────────────────


async def _ensure_grid_default_view(
    db: AsyncSession, *, app_id: str, actor_id: str | None,
    grid: Any, table_id: str, table_name: str,
) -> str | None:
    """Make sure a freshly created grid resolves to a saved view, creating one
    if the table has none.

    A grid with no view renders with an empty Views menu: there is nothing for
    the user to switch back to after they filter or hide a column, and nothing
    the app author can hand out as "the standard list". `create_grid` hides the
    audit columns on the grid itself, but that is a grid-level override — the
    view is the object users actually pick, so it has to exist.

    Returns the id of the view the grid will resolve to, or None if nothing
    was needed. Never raises: a grid without a view is still a usable grid, so
    a failure here must not fail `create_data_grid`.
    """
    import uuid as _uuid
    from datetime import datetime as _dt
    from sqlalchemy import select as _select
    from app.models.saved_view import TableSavedView
    from app.services.data_grid_service import DEFAULT_HIDDEN_SYSTEM_COLUMNS

    if grid.default_view_id:
        return grid.default_view_id

    views = (await db.execute(
        _select(TableSavedView).where(TableSavedView.table_id == table_id)
    )).scalars().all()
    # A table-level default already answers the question — `effective_view`
    # falls through to it, and pinning it onto this grid would freeze a choice
    # the table owner may re-point later.
    existing_default = next((v for v in views if v.is_default), None)
    if existing_default:
        return existing_default.id

    taken = {(v.name or "").strip().lower() for v in views}
    candidates = [f"All {table_name}", f"{grid.name} — Default", f"{grid.name} View"]
    name = next(
        (c for c in candidates if c.strip().lower() not in taken),
        f"{grid.name} {_uuid.uuid4().hex[:6]}",
    )

    fields, _ = await FieldRepository(db).list_by_table(table_id)
    field_names = {(f.name or "") for f in fields}
    hidden = [c for c in DEFAULT_HIDDEN_SYSTEM_COLUMNS if c in field_names]

    view = TableSavedView(
        id=str(_uuid.uuid4()),
        table_id=table_id,
        app_id=app_id,
        name=name,
        config={
            "view_type": "grid",
            "filters": {},
            "sort_col": None,
            "sort_dir": "asc",
            "hidden_cols": hidden,
            "col_order": None,
        },
        is_default=True,
        created_by=actor_id,
        created_at=_dt.utcnow(),
        updated_at=_dt.utcnow(),
    )
    try:
        # Flush the view on its own BEFORE pointing the grid at it. Doing both
        # in one flush raises `data_grids_default_view_id_fkey`: the unit of
        # work orders statements from mapper *relationships*, and there is no
        # relationship between DataGrid and TableSavedView — only the bare
        # `default_view_id` FK column (models/data_grid.py) — so it has no edge
        # telling it the INSERT must precede the UPDATE, and emits them in the
        # wrong order. That failure was silent: the `except` below swallowed it,
        # so every grid came out viewless and this helper never once did its job.
        db.add(view)
        await db.flush()
        grid.default_view_id = view.id
        grid.updated_at = _dt.utcnow()
        await db.commit()
    except Exception:
        # The grid itself is already committed. Failing the whole tool call now
        # would report "create failed" for a grid that exists, and the retry
        # would come back as a duplicate-name warning. A viewless grid is the
        # lesser problem, so drop the view and say so in the result.
        #
        # `rollback()` EXPIRES EVERY INSTANCE IN THE SESSION, not just the view
        # — callers hold ORM objects across this helper (`create_record_page`
        # keeps `page` and `form` alive either side of it) and their next
        # attribute read would become a lazy reload, i.e. implicit IO inside an
        # AsyncSession, i.e. MissingGreenlet, surfacing to the user as "Tool ...
        # raised: greenlet_spawn has not been called". (`expire_on_commit=False`
        # is set on every sessionmaker, which is why the commit path never had
        # this problem; nothing covers rollback.) Awaiting a reload of `grid`
        # here puts the one object this function touched back in a readable
        # state before returning to a caller that is about to read `grid.id`.
        await db.rollback()
        import structlog

        structlog.get_logger(__name__).warning(
            "create_data_grid: default view could not be created",
            grid_id=getattr(grid, "id", None), table_id=table_id,
        )
        try:
            await db.refresh(grid)
        except Exception:  # noqa: BLE001 — the grid row is gone; nothing to restore
            pass
        return None
    await db.refresh(grid)
    return view.id


async def create_data_grid(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a DataGrid backed by an existing table.

    A DataGrid is the modern way to expose a table on a Page (the page
    "Table" widget no longer exists). Grids support per-column overrides
    (display label, type override, lookup binding, linked form, width,
    hidden), save modes (cell|row|batch), and a default saved view.

    input_data:
      table_name      – required, display name of the underlying table
      name            – required, grid display name
      description     – optional
      is_editable     – optional bool (default False — grids start read-only;
                        flip to True to allow inline editing)
      save_mode       – optional 'cell'|'row'|'batch' (default 'cell')
      freeze_first_column – optional bool (default False). Pins the leading
                        column so a row stays identifiable while the grid
                        scrolls sideways. Only worth turning on for a grid
                        with enough columns to scroll.
      show_totals_row – optional bool (default False). Adds the totals band
                        under the rows, where a user can put a sum / average /
                        count on any numeric column. The figures cover the
                        page on screen, not the whole table — turn it on when
                        that is what the grid is for.
      default_view_id – optional saved view id to use by default. LEAVE IT OUT
                        and the handler guarantees one: if the table has no
                        `is_default` saved view yet it creates a clean grid view
                        ("All <Table>") with the system/audit columns hidden and
                        pins the grid to it. You never need to call
                        create_saved_view just to give a grid a default.
      column_overrides – optional dict `{column_name: {display_label?, field_type_override?,
                         lookup_id?, linked_form_id?, width?, hidden?, sort_order?,
                         lookup_field_map?, form_field_map?}}`.
                         lookup_field_map / form_field_map are lists of
                         `{source, target}` that copy a lookup column (or a
                         linked-form field) into another grid column — set them
                         for multi-column lookups / cross-table linked forms so
                         the extra data lands in the right grid columns.
    """
    from app.services.data_grid_service import DataGridService
    from app.schemas.data_grid import DataGridCreate

    table_name = (input_data.get("table_name") or "").strip()
    name = (input_data.get("name") or "").strip()
    if not table_name or not name:
        raise ValidationError("create_data_grid requires `table_name` and `name`.")

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)

    if not input_data.get("force_duplicate"):
        from app.models.data_grid import DataGrid as _DG
        warning = await _check_duplicate_name(
            db, _DG, name,
            kind="data_grid",
            update_hint="rename via the DataGrid builder UI",
            app_id=app_id,
        )
        if warning:
            return warning

    grid = await DataGridService(db).create_grid(
        app_id,
        DataGridCreate(
            table_id=table_id,
            name=name,
            description=input_data.get("description"),
            is_editable=bool(input_data.get("is_editable", False)),
            save_mode=(input_data.get("save_mode") or "cell"),
            freeze_first_column=bool(input_data.get("freeze_first_column", False)),
            show_totals_row=bool(input_data.get("show_totals_row", False)),
            default_view_id=input_data.get("default_view_id") or None,
            column_overrides=input_data.get("column_overrides") or {},
        ),
        actor_id=actor_id,
    )
    default_view_id = await _ensure_grid_default_view(
        db, app_id=app_id, actor_id=actor_id,
        grid=grid, table_id=table_id, table_name=table_name,
    )
    return {
        "grid_id": grid.id,
        "grid_name": grid.name,
        "table_id": table_id,
        "is_editable": grid.is_editable,
        "save_mode": grid.save_mode,
        "freeze_first_column": grid.freeze_first_column,
        "show_totals_row": grid.show_totals_row,
        "default_view_id": default_view_id,
    }


# ── Rules engine — unified across validation / default / visibility / formula ──


async def create_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a rule in the unified Rules library.

    Replaces `create_validation_rule` (which writes to the legacy
    table_validation_rules table). Rules live in their own library; bind
    them via `ai_builder.bind_rule` to form fields, grid columns, or
    workflow branches.

    input_data:
      name          – required
      kind          – required: 'validation' | 'default' | 'visibility' | 'formula'
      description   – optional
      severity      – optional 'error' | 'warning' | 'info' (validation only, default 'error')
      table_name    – optional, scopes the rule to a table (used by builder UI)
      params_schema – optional JSON schema of `:param_name` placeholders
      error_message_template – optional, for validation
      # one of the following is required depending on kind:
      predicate_sql         – validation: SELECT-only SQL returning rows on FAIL
      default_value_template – default: literal or {{record.col}}/{{user_id}}/{{now}}/...
      predicate_json        – visibility: {field_id, operator, value}
      formula_set_json      – formula: [{field: <column>, expression: <Pike formula>}];
                              needs table_name, bound to the table for you
      formula_expression    – formula: one Pike formula for the `apply_to` column
                              (stored as a field assignment)
      default_set_json      – default: [{field: <column>, value: <template>}] —
                              sets several columns at once
      condition_json        – optional "when" gate {all|any: [{field, operator, value}]}
      apply_to              – default: 'table' (every new record on table_name)
                              or a column name (binds to that grid column) —
                              creates the binding so bind_rule isn't needed
    """
    from app.services.rule_service import RuleService
    from app.schemas.rule import RuleCreate

    name = (input_data.get("name") or "").strip()
    kind = (input_data.get("kind") or "validation").strip()
    if not name:
        raise ValidationError("create_rule requires `name`.")
    if kind not in ("validation", "default", "visibility", "formula"):
        raise ValidationError(
            "create_rule: `kind` must be 'validation', 'default', 'visibility', or 'formula'."
        )

    table_id = None
    if input_data.get("table_name"):
        table_id = await _resolve_table_id_by_name(db, app_id, input_data["table_name"])
    apply_to = (input_data.get("apply_to") or "").strip()
    if kind == "default":
        if not table_id:
            raise ValidationError(
                "create_rule: default rules need `table_name` — the table whose new "
                "records get the default."
            )
        if not input_data.get("default_value_template") and not input_data.get("default_set_json"):
            raise ValidationError(
                "create_rule: a default rule needs `default_set_json` "
                "([{field, value}]) or `default_value_template` + apply_to=<column>."
            )
        if input_data.get("default_value_template") and not input_data.get("default_set_json") \
                and (not apply_to or apply_to == "table"):
            raise ValidationError(
                "create_rule: `default_value_template` fills ONE bound column — pass "
                "apply_to=<column name>, or use default_set_json=[{field, value}] instead."
            )
    bind_target: tuple[str, str] | None = None
    if apply_to:
        if not table_id:
            raise ValidationError("create_rule: `apply_to` needs `table_name`.")
        if apply_to.lower() == "table":
            bind_target = ("table", table_id)
        else:
            col = await _field_id_on_table(db, table_id, apply_to)
            if not col:
                raise NotFoundError(
                    f"create_rule: column '{apply_to}' not found on '{input_data['table_name']}'."
                )
            bind_target = ("grid_column", col)

    # Formula rules are stored as field assignments ({field, expression}) —
    # what the Rules editor shows and edits, and what applies on every read and
    # save of the table. A single expression for one `apply_to` column used to
    # be saved as `formula_expression` bound to that grid column by field id:
    # the editor showed the rule as empty (and saving it there wiped the
    # formula), and the evaluator, which matched those bindings by column name,
    # never applied it.
    formula_expression = input_data.get("formula_expression")
    formula_set = input_data.get("formula_set_json")
    if kind == "formula":
        if formula_set is not None and not isinstance(formula_set, list):
            raise ValidationError(
                "create_rule: `formula_set_json` must be a list of {field, expression}."
            )
        expr = (formula_expression or "").strip()
        if expr and not formula_set and bind_target and bind_target[0] == "grid_column":
            formula_set = [{"field": apply_to, "expression": expr}]
            formula_expression = None
        if formula_set:
            if not table_id:
                raise ValidationError(
                    "create_rule: formula field assignments need `table_name` — the "
                    "table whose columns they compute."
                )
            normalised: list[dict] = []
            for entry in formula_set:
                field_key = str((entry or {}).get("field") or "").strip()
                expression = str((entry or {}).get("expression") or "").strip()
                if not field_key or not expression:
                    raise ValidationError(
                        "create_rule: every formula assignment needs `field` and `expression`."
                    )
                col_name = await _field_name_on_table(db, table_id, field_key)
                if not col_name:
                    raise NotFoundError(
                        f"create_rule: column '{field_key}' not found on '{input_data['table_name']}'."
                    )
                normalised.append({"field": col_name, "expression": expression})
            formula_set = normalised
            bind_target = ("table", table_id)

    # Optional: source the rule's SQL from a saved View (validation/formula).
    view_id = None
    if input_data.get("view_name"):
        view_id = await _resolve_view_id_by_name(db, app_id, input_data["view_name"])

    if not input_data.get("force_duplicate"):
        from app.models.rule import Rule as _Rule
        warning = await _check_duplicate_name(
            db, _Rule, name,
            kind="rule",
            update_hint="rename via the Rules editor",
            app_id=app_id,
        )
        if warning:
            return warning

    rule = await RuleService(db).create_rule(
        app_id,
        RuleCreate(
            name=name,
            description=input_data.get("description"),
            kind=kind,
            severity=input_data.get("severity") or "error",
            predicate_sql=input_data.get("predicate_sql") or "",
            default_value_template=input_data.get("default_value_template"),
            predicate_json=input_data.get("predicate_json"),
            formula_expression=formula_expression,
            formula_set_json=formula_set or None,
            error_message_template=input_data.get("error_message_template"),
            params_schema=input_data.get("params_schema"),
            default_set_json=input_data.get("default_set_json"),
            condition_json=input_data.get("condition_json"),
            table_id=table_id,
            view_id=view_id,
        ),
        actor_id=actor_id,
    )
    result: dict[str, Any] = {
        "rule_id": rule.id,
        "rule_name": rule.name,
        "kind": rule.kind,
        "table_id": rule.table_id,
        "view_id": rule.view_id,
    }
    if bind_target:
        binding = await RuleService(db).create_binding(
            rule_id=rule.id, scope=bind_target[0], scope_id=bind_target[1],
            params=None, strict=True,
        )
        result["binding"] = {"scope": binding.scope, "scope_id": binding.scope_id}
    elif kind == "default":
        result["applies"] = (
            "Unbound default rules apply to every new record on this table written "
            "through THIS app (forms, grid, API, imports, workflows). Rules are "
            "app-level; other apps using the table aren't affected."
        )
    return result


async def _field_name_on_table(db: AsyncSession, table_id: str, name_or_id: str) -> str | None:
    """The column name of a field on `table_id`, given its name or id."""
    from app.models.field import Field as _Field
    from sqlalchemy import func as _func, select as _select

    key = (name_or_id or "").strip()
    row = (await db.execute(
        _select(_Field.name).where(
            _Field.table_id == table_id,
            (_Field.id == key) | (_func.lower(_Field.name) == key.lower()),
        ).limit(1)
    )).first()
    return row[0] if row else None


async def _field_id_on_table(db: AsyncSession, table_id: str, name_or_id: str) -> str | None:
    from app.models.field import Field as _Field
    from sqlalchemy import func as _func, select as _select

    key = (name_or_id or "").strip()
    row = (await db.execute(
        _select(_Field.id).where(
            _Field.table_id == table_id,
            (_Field.id == key) | (_func.lower(_Field.name) == key.lower()),
        ).limit(1)
    )).first()
    return row[0] if row else None


async def create_view(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a reusable SQL View (the Views page): a saved SELECT query.

    Views can be run by users and referenced by rules — pass the view's name as
    `view_name` to `ai_builder.create_rule` to back a validation or formula rule
    with this query. A formula view should return one scalar per row and may use
    :id / :<column> placeholders that bind to the record at evaluation time.

    input_data:
      name       – required
      sql_query  – required, a single SELECT statement
    """
    from app.services.view_service import ViewService
    from app.schemas.view import ViewCreate

    name = (input_data.get("name") or "").strip()
    sql_query = (input_data.get("sql_query") or "").strip()
    if not name:
        raise ValidationError("create_view requires `name`.")
    if not sql_query:
        raise ValidationError("create_view requires `sql_query`.")
    if not sql_query.lstrip().lower().startswith("select"):
        raise ValidationError("create_view: `sql_query` must be a SELECT statement.")

    if not input_data.get("force_duplicate"):
        from app.models.view import View as _View
        warning = await _check_duplicate_name(
            db, _View, name,
            kind="view",
            update_hint="edit it on the Views page",
            app_id=app_id,
        )
        if warning:
            return warning

    view = await ViewService(db).create_view(app_id, ViewCreate(name=name, sql_query=sql_query))
    await db.commit()
    return {
        "view_id": view.id,
        "view_name": view.name,
        "next_step": (
            "Reference this view from a rule: ai_builder.create_rule with "
            f"kind='formula' (or 'validation') and view_name='{view.name}', then "
            "bind_rule to a grid column / form field."
        ),
    }


async def bind_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Attach a rule to a target (form field, grid column, workflow step, or table).

    input_data:
      rule_name  – required, the rule to bind
      scope      – required: 'form_field' | 'grid_column' | 'workflow_step' | 'table'
      scope_id   – required: id matching the scope. For 'grid_column' use the
                   column name (matches how the backend reads bindings); for
                   'form_field' use the FormField id; for 'workflow_step' use
                   the WorkflowStep id; for 'table' use the table id.
      params     – optional dict mapping rule `:param_name` placeholders to
                   context expressions (see RuleBinding.params schema).
      table_name – optional: resolves names for you — 'table' scope binds this
                   table; 'grid_column' resolves `field_name`/`scope_id` as a
                   column of this table.
      field_name – optional column name (grid_column / form_field)
      form_name  – optional form name (form_field: with field_name, resolves
                   the FormField id)
    """
    from app.services.rule_service import RuleService
    from app.models.rule import Rule as _Rule
    from sqlalchemy import select as _select

    rule_name = (input_data.get("rule_name") or "").strip()
    scope = (input_data.get("scope") or "").strip()
    scope_id = (input_data.get("scope_id") or "").strip()
    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    form_name = (input_data.get("form_name") or "").strip()
    if not rule_name or not scope:
        raise ValidationError("bind_rule requires `rule_name` and `scope`.")
    if scope not in ("form_field", "grid_column", "workflow_step", "table"):
        raise ValidationError(
            "bind_rule: `scope` must be 'form_field', 'grid_column', 'workflow_step', or 'table'."
        )

    rule = (await db.execute(
        _select(_Rule).where(_Rule.app_id == app_id, _Rule.name == rule_name)
    )).scalar_one_or_none()
    if rule is None:
        raise NotFoundError(
            f"Rule '{rule_name}' not found in this app. Use create_rule first."
        )

    scope_id = await _resolve_binding_scope_id(
        db, app_id, rule, scope=scope, scope_id=scope_id,
        table_name=table_name, field_name=field_name, form_name=form_name,
    )
    binding = await RuleService(db).create_binding(
        rule_id=rule.id, scope=scope, scope_id=scope_id,
        params=input_data.get("params"), strict=True,
    )
    return {
        "binding_id": binding.id,
        "rule_id": rule.id,
        "rule_name": rule.name,
        "scope": binding.scope,
        "scope_id": binding.scope_id,
    }


async def _resolve_binding_scope_id(
    db: AsyncSession, app_id: str, rule, *, scope: str, scope_id: str,
    table_name: str, field_name: str, form_name: str,
) -> str:
    """Turn the names the model knows into the ids a binding needs."""
    from app.models.form import Form as _Form, FormField as _FormField
    from app.models.field import Field as _Field
    from sqlalchemy import func as _func, select as _select

    table_id = None
    if table_name:
        table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    elif rule.table_id:
        table_id = rule.table_id

    if scope == "table":
        if table_name:
            return table_id
        if scope_id:
            # Accept a table name in scope_id too.
            from app.models.table import Table as _Table
            if await db.get(_Table, scope_id) is not None:
                return scope_id
            return await _resolve_table_id_by_name(db, app_id, scope_id)
        if table_id:
            return table_id
        raise ValidationError("bind_rule: 'table' scope needs `table_name`.")

    if scope == "grid_column":
        col = field_name or scope_id
        if not col:
            raise ValidationError("bind_rule: 'grid_column' scope needs `field_name`.")
        if table_id:
            fid = await _field_id_on_table(db, table_id, col)
            if not fid:
                raise NotFoundError(f"bind_rule: column '{col}' not found on the rule's table.")
            return fid
        return col

    if scope == "form_field":
        if form_name and field_name:
            form = (await db.execute(
                _select(_Form).where(_Form.app_id == app_id, _func.lower(_Form.name) == form_name.lower())
            )).scalars().first()
            if not form:
                raise NotFoundError(f"bind_rule: form '{form_name}' not found.")
            ff = (await db.execute(
                _select(_FormField.id)
                .join(_Field, _Field.id == _FormField.field_id)
                .where(_FormField.form_id == form.id, _func.lower(_Field.name) == field_name.lower())
            )).first()
            if not ff:
                raise NotFoundError(
                    f"bind_rule: field '{field_name}' is not on form '{form_name}' — add it to the form first."
                )
            return ff[0]
        if not scope_id:
            raise ValidationError("bind_rule: 'form_field' scope needs `form_name` + `field_name`.")
        return scope_id

    if not scope_id:
        raise ValidationError(f"bind_rule: '{scope}' scope needs `scope_id`.")
    return scope_id


# ── DataGrid + Form attachment management ──────────────────────────────────


async def _resolve_parent_child_relationship_id(
    db: AsyncSession, app_id: str, parent_table_id: str, child_table_id: str,
) -> str:
    """Find the one-to-many relationship linking a parent table to a child table.

    Shared by attach_data_grid_to_form and create_record_page — both need the
    relationship whose FK lives on the child so the runtime can filter the
    embedded grid by `<fk_column> = <current parent record id>`.

    Raises ValidationError when there is no match (pointing at
    create_relationship) or more than one (the caller must disambiguate).
    """
    from sqlalchemy import select as _select
    from app.models.relationship import TableRelationship

    # By the table pair, not by app: a relationship is part of the org's data
    # model, and one drawn in the org DB Designer is stamped with whichever app
    # granted the edit — not necessarily the app being built.
    rels = (await db.execute(
        _select(TableRelationship).where(
            TableRelationship.from_table_id.in_((parent_table_id, child_table_id)),
            TableRelationship.to_table_id.in_((parent_table_id, child_table_id)),
            TableRelationship.fk_column_name.isnot(None),
        )
    )).scalars().all()
    candidates = [
        r for r in rels
        if r.relationship_type in ("one_to_many", "many_to_one")
        and {r.from_table_id, r.to_table_id} == {parent_table_id, child_table_id}
    ]
    if len(candidates) == 0:
        raise ValidationError(
            "No one-to-many relationship found between form table and grid table. "
            "Create the relationship via ai_builder.create_relationship first."
        )
    if len(candidates) > 1:
        raise ValidationError(
            "Multiple relationships match — pass `relationship_id` explicitly."
        )
    return candidates[0].id


async def attach_data_grid_to_form(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Embed a DataGrid into a Form as a related-record section.

    Replaces the deprecated child_sections feature. The form's table must be
    the parent of a one-to-many relationship; the chosen DataGrid must be
    defined on the child table. At runtime the form renderer filters the
    embedded grid by `<fk_column> = <current parent record id>`.

    input_data:
      form_name      – required
      grid_name      – required, DataGrid to embed
      relationship_id – optional; auto-resolved if exactly one one-to-many
                        relationship exists between form table and grid table
      label          – optional override label
      tab_index      – optional, tab to place the attachment on
    """
    import uuid as _uuid
    from sqlalchemy import select as _select
    from app.models.form import Form
    from app.models.data_grid import DataGrid

    form_name = (input_data.get("form_name") or "").strip()
    grid_name = (input_data.get("grid_name") or "").strip()
    if not form_name or not grid_name:
        raise ValidationError("attach_data_grid_to_form requires `form_name` and `grid_name`.")

    form = (await db.execute(
        _select(Form).where(Form.app_id == app_id, Form.name == form_name)
    )).scalar_one_or_none()
    if not form:
        raise NotFoundError(f"Form '{form_name}' not found in this app.")

    grid = (await db.execute(
        _select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == grid_name)
    )).scalar_one_or_none()
    if not grid:
        raise NotFoundError(f"DataGrid '{grid_name}' not found in this app.")

    rel_id = input_data.get("relationship_id")
    if not rel_id:
        # Auto-resolve: find a one-to-many between form.table_id and grid.table_id.
        rel_id = await _resolve_parent_child_relationship_id(
            db, app_id, form.table_id, grid.table_id,
        )

    current = list(form.data_grid_attachments or [])
    new_attachment = {
        "id": str(_uuid.uuid4()),
        "relationship_id": rel_id,
        "data_grid_id": grid.id,
    }
    if input_data.get("label"):
        new_attachment["label"] = input_data["label"]
    if input_data.get("tab_index") is not None:
        new_attachment["tab_index"] = input_data["tab_index"]
    # Rows drill into the grid table's record page, when it has one.
    record_page_id = (await _record_pages_by_table(db, app_id)).get(grid.table_id)
    if record_page_id:
        new_attachment["record_page_id"] = record_page_id
    form.data_grid_attachments = current + [new_attachment]
    await db.commit()
    return {
        "form_id": form.id,
        "form_name": form.name,
        "attachment_id": new_attachment["id"],
        "grid_id": grid.id,
        "relationship_id": rel_id,
        "rows_open": record_page_id,
    }


async def update_data_grid(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Update an existing DataGrid's settings.

    input_data:
      grid_name        – required
      new_name         – optional rename
      description      – optional
      is_editable      – optional bool
      save_mode        – optional 'cell'|'row'|'batch'
      freeze_first_column – optional bool. Pin the leading column while the
                         grid scrolls sideways. Both this and the totals row
                         are off unless someone turns them on, so send them
                         explicitly when the user asks for either.
      show_totals_row  – optional bool. Show the totals band under the rows
                         (per-column sum / average / count over the page on
                         screen).
      default_view_id  – optional saved view
      column_overrides – optional dict, MERGED per column: a column you don't
                         mention keeps its current settings, and a column you do
                         mention is replaced outright. Per-column keys may
                         include lookup_field_map / form_field_map (lists of
                         `{source, target}`) to map a lookup column or a linked
                         form's field into another grid column.
                         This used to replace the whole dict, which meant that
                         labelling one column silently un-hid `id`,
                         `created_at`, `created_by` and the rest of the audit
                         columns that `create_data_grid` hides — every AI-built
                         grid that was ever updated ended up showing them.
      replace_column_overrides – optional bool. True restores the old
                         whole-dict replacement, for a deliberate reset.
    """
    from sqlalchemy import select as _select
    from app.services.data_grid_service import DataGridService
    from app.schemas.data_grid import DataGridUpdate
    from app.models.data_grid import DataGrid

    grid_name = (input_data.get("grid_name") or "").strip()
    if not grid_name:
        raise ValidationError("update_data_grid requires `grid_name`.")

    grid = (await db.execute(
        _select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == grid_name)
    )).scalar_one_or_none()
    if not grid:
        raise NotFoundError(f"DataGrid '{grid_name}' not found in this app.")

    patch: dict[str, Any] = {}
    if input_data.get("new_name"):
        patch["name"] = input_data["new_name"]
    if "description" in input_data:
        patch["description"] = input_data["description"]
    if "is_editable" in input_data:
        patch["is_editable"] = bool(input_data["is_editable"])
    if input_data.get("save_mode"):
        patch["save_mode"] = input_data["save_mode"]
    # Membership test, not truthiness: `false` is the value that turns either
    # of these back off, and `if input_data.get(...)` would drop it.
    if "freeze_first_column" in input_data:
        patch["freeze_first_column"] = bool(input_data["freeze_first_column"])
    if "show_totals_row" in input_data:
        patch["show_totals_row"] = bool(input_data["show_totals_row"])
    if "default_view_id" in input_data:
        patch["default_view_id"] = input_data["default_view_id"]
    if "column_overrides" in input_data:
        incoming = dict(input_data["column_overrides"] or {})
        if input_data.get("replace_column_overrides"):
            merged = incoming
        else:
            # Per-column merge, not a per-key one: a column the caller names is
            # replaced outright (so dropping `hidden` still un-hides it), but a
            # column they don't name is left exactly as it was.
            merged = dict(grid.column_overrides or {})
            merged.update(incoming)
        # Re-assert the create-time default for any system column that has no
        # entry at all. A column deliberately un-hidden through the grid builder
        # keeps an explicit entry, so this only ever repairs an omission.
        from app.services.data_grid_service import DEFAULT_HIDDEN_SYSTEM_COLUMNS
        for col in DEFAULT_HIDDEN_SYSTEM_COLUMNS:
            merged.setdefault(col, {"hidden": True})
        patch["column_overrides"] = merged

    updated = await DataGridService(db).update_grid(
        grid.id, DataGridUpdate(**patch), actor_id=actor_id,
    )
    return {
        "grid_id": updated.id,
        "grid_name": updated.name,
        "freeze_first_column": updated.freeze_first_column,
        "show_totals_row": updated.show_totals_row,
    }


# ── Record pages (master-detail) ───────────────────────────────────────────


def _singular(name: str) -> str:
    """Rough English singular, used only for default page/form naming.

    'Companies' → 'Company', 'NDAs' → 'NDA', 'Addresses' → 'Address'. Callers
    pass explicit names when they want something better than this guess.
    """
    n = (name or "").strip()
    if len(n) < 3 or not n.endswith(("s", "S")):
        return n
    low = n.lower()
    if low.endswith("ies"):
        return n[:-3] + ("Y" if n[-3].isupper() else "y")
    if low.endswith(("sses", "ches", "shes", "xes", "zes")):
        return n[:-2]
    if low.endswith(("ss", "us", "is")):
        return n
    return n[:-1]


async def _find_or_create_grid(
    db: AsyncSession, app_id: str, actor_id: str | None,
    *, table_name: str, grid_name: str,
) -> tuple[str, bool]:
    """Return (grid_id, created). Reuses a same-named grid so re-runs are safe."""
    from sqlalchemy import select as _select
    from app.models.data_grid import DataGrid

    existing = (await db.execute(
        _select(DataGrid).where(DataGrid.app_id == app_id, DataGrid.name == grid_name)
    )).scalar_one_or_none()
    if existing:
        return existing.id, False
    result = await create_data_grid(
        db=db, app_id=app_id, actor_id=actor_id,
        input_data={
            "table_name": table_name,
            "name": grid_name,
            # Child grids are the point of a record page — make them editable so
            # users can add/edit related rows without leaving the parent record.
            "is_editable": True,
        },
    )
    return result["grid_id"], True


async def create_record_page(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Build a MASTER-DETAIL record page: one parent record with its related
    child tables as tabs underneath it.

    This is the layout users expect from a relational app — open a Company and
    see its NDAs, Opportunities, Contacts and Touchpoints as tabs — instead of a
    separate top-level screen per table. It composes the existing primitives in
    one call: a parent Form whose `steps_config` holds the tabs, a DataGrid per
    child attached via `data_grid_attachments` with a `tab_index`, and the pages
    that surface them. Doing it by hand takes a dozen sequential calls.

    Every child MUST already be linked to the parent by a one-to-many
    relationship (the FK lives on the child) — call create_relationship first.

    input_data:
      parent_table     – required, display name of the parent table (e.g. 'Companies')
      children         – required list of child table names, in tab order, OR a
                         list of {table_name, label} dicts to override tab labels
      form_name        – optional, defaults to the parent table name
      page_name        – optional record page name, defaults to singular parent
                         ('Companies' → 'Company')
      details_tab_label – optional, defaults to 'Details'
      list_page        – optional bool (default True). Also builds/reuses a list
                         page holding the parent grid, with each row wired to
                         open the record page.
      list_page_name   – optional, defaults to the parent table name

    Returns form_id / page_id / tabs / attached / skipped so you can report what
    was built without a second inspect_schema.
    """
    import uuid as _uuid
    from sqlalchemy import select as _select
    from app.models.form import Form
    from app.models.report import Dashboard

    parent_table = (input_data.get("parent_table") or "").strip()
    raw_children = input_data.get("children")
    if not parent_table or not isinstance(raw_children, list) or not raw_children:
        raise ValidationError(
            "create_record_page requires `parent_table` and a non-empty `children` list."
        )

    # children may be plain names or {table_name, label} dicts.
    children: list[dict] = []
    for item in raw_children:
        if isinstance(item, str):
            children.append({"table_name": item.strip(), "label": None})
        elif isinstance(item, dict):
            tname = str(item.get("table_name") or item.get("name") or "").strip()
            if tname:
                children.append({"table_name": tname, "label": item.get("label") or None})
    if not children:
        raise ValidationError("create_record_page: `children` contained no table names.")

    parent_table_id = await _resolve_table_id_by_name(db, app_id, parent_table)
    form_name = (input_data.get("form_name") or "").strip() or parent_table
    details_label = (input_data.get("details_tab_label") or "").strip() or "Details"

    # ── 1. Form (reuse a same-named one so re-runs refine instead of duplicate)
    form = (await db.execute(
        _select(Form).where(Form.app_id == app_id, Form.name == form_name)
    )).scalar_one_or_none()
    form_created = False
    if form is None:
        created = await create_form(
            db=db, app_id=app_id, actor_id=actor_id,
            input_data={"table_name": parent_table, "name": form_name},
        )
        form = (await db.execute(
            _select(Form).where(Form.app_id == app_id, Form.id == created["form_id"])
        )).scalar_one()
        form_created = True
    elif form.table_id != parent_table_id:
        raise ValidationError(
            f"Form '{form_name}' already exists but is backed by a different table. "
            "Pass a different `form_name`."
        )

    # ── 2. Tabs. Details first (form fields default to step_number=0), then one
    #        tab per child in the given order.
    existing_tabs = list(form.steps_config or [])
    tabs: list[dict] = [{
        "id": (existing_tabs[0].get("id") if existing_tabs else None) or str(_uuid.uuid4()),
        "label": details_label,
    }]
    for idx, child in enumerate(children):
        label = child["label"] or child["table_name"]
        prior = existing_tabs[idx + 1] if len(existing_tabs) > idx + 1 else None
        tabs.append({
            "id": (prior.get("id") if prior else None) or str(_uuid.uuid4()),
            "label": label,
        })

    # ── 3. Child grids + attachments. Rebuild the attachment list from scratch
    #        so re-running doesn't stack duplicates on the same tabs.
    attached: list[dict] = []
    skipped: list[dict] = []
    attachments: list[dict] = []
    # Where each child's rows drill to: its own record page, when it has one.
    pages_by_table = await _record_pages_by_table(db, app_id)
    child_ids: dict[str, str] = {}
    prior_by_grid = {
        a.get("data_grid_id"): a for a in (form.data_grid_attachments or []) if a.get("data_grid_id")
    }
    for idx, child in enumerate(children):
        child_name = child["table_name"]
        try:
            child_table_id = await _resolve_table_id_by_name(db, app_id, child_name)
            rel_id = await _resolve_parent_child_relationship_id(
                db, app_id, parent_table_id, child_table_id,
            )
        except PikeException as exc:
            skipped.append({"table_name": child_name, "reason": str(exc.message)})
            continue
        grid_id, grid_created = await _find_or_create_grid(
            db, app_id, actor_id, table_name=child_name, grid_name=child_name,
        )
        prior = prior_by_grid.get(grid_id)
        entry = {
            "id": (prior.get("id") if prior else None) or str(_uuid.uuid4()),
            "relationship_id": rel_id,
            "data_grid_id": grid_id,
            "label": child["label"] or child_name,
            "tab_index": idx + 1,
        }
        drill = pages_by_table.get(child_table_id) or (prior or {}).get("record_page_id")
        if drill:
            entry["record_page_id"] = drill
        attachments.append(entry)
        child_ids[child_name] = child_table_id
        attached.append({
            "table_name": child_name,
            "grid_id": grid_id,
            "grid_created": grid_created,
            "tab_index": idx + 1,
            "tab_label": tabs[idx + 1]["label"],
        })

    form.steps_config = tabs
    form.data_grid_attachments = attachments
    # The record page's "Switch record" list: set once, from the table, so it
    # names and tells records apart well. A picker already configured (by the
    # user or an earlier call) is left alone.
    if not (form.layout_config or {}).get("picker"):
        from sqlalchemy.orm.attributes import flag_modified as _fm
        form.layout_config = {**(form.layout_config or {}), "picker": await _default_picker(db, parent_table_id)}
        _fm(form, "layout_config")
    await db.commit()

    # ── 4. Record page holding the form widget.
    page_name = (input_data.get("page_name") or "").strip() or _singular(parent_table)
    page = (await db.execute(
        _select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == page_name)
    )).scalar_one_or_none()
    page_created = page is None
    form_widget: dict[str, Any] = {}
    if page is None:
        await create_dashboard(
            db=db, app_id=app_id, actor_id=actor_id,
            input_data={
                "name": page_name,
                "description": f"Record page for {parent_table}",
                # Only meaningful with a ?record= — opened from the nav it is an
                # empty form. Rows of the list page are the way in.
                "hidden": True,
            },
        )
        form_widget = await add_dashboard_widget(
            db=db, app_id=app_id, actor_id=actor_id,
            input_data={
                "dashboard_name": page_name,
                "widget_type": "form",
                "source_name": form_name,
                "title": page_name,
                "col_span": 4,
                # Tells the form widget to take its record from the ?record= URL
                # param instead of making the user search for one.
                "config": {"record_source": "url"},
            },
        )
        page = (await db.execute(
            _select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == page_name)
        )).scalar_one()

    # ── 4b. Every form showing this table as a child grid now drills into this
    #        page — e.g. the Order page's Lines rows, once Lines has its own page.
    # (Adding the page's form widget already wired them; a re-run catches the rest.)
    linked_from = list(dict.fromkeys(
        list(form_widget.get("rows_drill_from") or [])
        + await _point_child_grids_at(db, app_id, parent_table_id, page.id)
    ))

    # ── 5. List page: the parent grid, with each row wired to open the record page.
    list_page_name = None
    parent_grid_id = None
    if input_data.get("list_page", True):
        list_page_name = (input_data.get("list_page_name") or "").strip() or parent_table
        parent_grid_id, _ = await _find_or_create_grid(
            db, app_id, actor_id, table_name=parent_table, grid_name=parent_table,
        )
        existing_list = (await db.execute(
            _select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == list_page_name)
        )).scalar_one_or_none()
        if existing_list is None:
            await create_dashboard(
                db=db, app_id=app_id, actor_id=actor_id,
                input_data={"name": list_page_name, "description": f"All {parent_table}"},
            )
            await add_dashboard_widget(
                db=db, app_id=app_id, actor_id=actor_id,
                input_data={
                    "dashboard_name": list_page_name,
                    "widget_type": "data_grid",
                    "source_name": parent_table,
                    "title": parent_table,
                    "col_span": 4,
                    # Row-open affordance → record page, carrying ?record=<row id>.
                    "config": {"record_page_id": page.id},
                },
            )

    if page_created:
        # The record page is hidden from the nav, so the way back to the rows
        # has to be on the page itself. Added last so it can fall back to the
        # list page, which only exists from step 5 on.
        back_config: dict[str, Any] = {"link_type": "back", "align": "left"}
        if list_page_name:
            back_config["target_page"] = list_page_name
        await add_dashboard_widget(
            db=db, app_id=app_id, actor_id=actor_id,
            input_data={
                "dashboard_name": page_name,
                "widget_type": "link",
                "col_span": 4,
                "position": "top",
                "config": {**back_config, "button_variant": "outline"},
            },
        )

    # Children with children of their own and no record page yet: their rows
    # on this page have nowhere to drill to until one is built.
    needs_page: list[str] = []
    for child_name, child_table_id in child_ids.items():
        if child_table_id not in pages_by_table and child_table_id != parent_table_id \
                and await _child_tables_of(db, child_table_id):
            needs_page.append(child_name)

    hint = (
        f"Record page built. Do NOT create separate pages or forms for "
        f"{', '.join(c['table_name'] for c in children)} — they live as tabs on "
        f"the '{page_name}' record page."
    ) if not skipped else (
        "Some children were skipped because no one-to-many relationship links "
        "them to the parent. Call create_relationship for each, then re-run "
        "create_record_page."
    )
    if needs_page:
        hint += (
            f" {', '.join(needs_page)} {'has' if len(needs_page) == 1 else 'have'} child "
            "tables of its own: call create_record_page for "
            f"{'it' if len(needs_page) == 1 else 'each'} too (parent_table=<that table>, "
            "children=<its child tables>, list_page=false) so its rows here drill down "
            "to their own lines."
        )

    return {
        "form_id": form.id,
        "form_name": form.name,
        "form_created": form_created,
        "page_id": page.id,
        "page_name": page_name,
        "list_page_name": list_page_name,
        "parent_grid_id": parent_grid_id,
        "tabs": [t["label"] for t in tabs],
        "attached": attached,
        "skipped": skipped,
        "rows_drill_from": linked_from,
        "record_picker": (form.layout_config or {}).get("picker"),
        "children_needing_record_page": needs_page,
        "hint": hint,
    }


async def _point_child_grids_at(
    db: AsyncSession, app_id: str, table_id: str, page_id: str,
) -> list[str]:
    """Set `record_page_id` on every child-grid attachment in the app whose
    grid shows `table_id` and has no drill target yet. Returns the names of the
    forms changed."""
    from sqlalchemy import select as _select
    from sqlalchemy.orm.attributes import flag_modified
    from app.models.data_grid import DataGrid
    from app.models.form import Form

    grid_ids = set((await db.execute(
        _select(DataGrid.id).where(DataGrid.app_id == app_id, DataGrid.table_id == table_id)
    )).scalars().all())
    if not grid_ids:
        return []
    changed: list[str] = []
    for f in (await db.execute(_select(Form).where(Form.app_id == app_id))).scalars().all():
        atts = list(f.data_grid_attachments or [])
        touched = False
        for i, a in enumerate(atts):
            if isinstance(a, dict) and a.get("data_grid_id") in grid_ids and not a.get("record_page_id"):
                atts[i] = {**a, "record_page_id": page_id}
                touched = True
        if touched:
            f.data_grid_attachments = atts
            flag_modified(f, "data_grid_attachments")
            changed.append(f.name)
    if changed:
        await db.commit()
    return changed


# ── Removing what the builder creates ────────────────────────────────────────
# Each refuses while something still uses the thing (naming every use) unless
# force=true, so a delete never silently breaks a page, form or workflow.

def _in_use(kind: str, name: str, uses: list[str]) -> ValidationError:
    return ValidationError(
        f"{kind} '{name}' is still used by: {'; '.join(uses)}. Change those first, or pass "
        "force=true to delete anyway (they will then break)."
    )


@register("ai_builder.delete_agent")
async def delete_agent(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete one of this app's agents (its chat history goes too). Workflow
    agent steps that run it block the delete unless force=true.

    input_data: name (required), force (optional bool)
    """
    from sqlalchemy import func, select as _select
    from app.models.agent import Agent
    from app.models.workflow import Workflow, WorkflowStep
    from app.services.agent_service import AgentService

    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("delete_agent requires `name`.")
    agent = (await db.execute(_select(Agent).where(
        Agent.app_id == app_id, Agent.is_system.is_(False), func.lower(Agent.name) == name.lower(),
    ))).scalars().first()
    if agent is None:
        raise NotFoundError(f"No agent named '{name}' in this app.")
    steps = (await db.execute(
        _select(Workflow.name, WorkflowStep.label, WorkflowStep.action_config)
        .join(WorkflowStep, WorkflowStep.workflow_id == Workflow.id)
        .where(Workflow.app_id == app_id)
    )).all()
    uses = sorted({f"workflow {wf} › {label or 'step'}" for wf, label, cfg in steps
                   if isinstance(cfg, dict) and cfg.get("agent_id") == agent.id})
    if uses and not input_data.get("force"):
        raise _in_use("Agent", agent.name, uses)
    agent_name = agent.name
    await AgentService(db).delete_agent(agent.id, actor_id=actor_id)
    await db.commit()
    return {"deleted": True, "agent_name": agent_name, "now_broken": uses}


@register("ai_builder.delete_lookup")
async def delete_lookup(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete one of this app's lookups (picklists). Columns, form fields and
    grid columns that use it block the delete unless force=true. The built-in
    Roles lookup and lookups made in another app can't be deleted here.

    input_data: name (required), force (optional bool)
    """
    from sqlalchemy import func, select as _select
    from app.models.data_grid import DataGrid
    from app.models.field import Field
    from app.models.form import Form, FormField
    from app.models.lookup import Lookup
    from app.models.table import Table as _TableModel
    from app.services.lookup_service import LookupService

    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("delete_lookup requires `name`.")
    lookup = (await db.execute(_select(Lookup).where(
        Lookup.app_id == app_id, func.lower(Lookup.name) == name.lower(),
    ))).scalars().first()
    if lookup is None:
        raise NotFoundError(f"No lookup named '{name}' made in this app.")
    if lookup.description == _SYSTEM_LOOKUP_DESCRIPTION:
        raise ValidationError("The Roles lookup is maintained by the app's roles and can't be deleted.")

    from app.models.app import App
    org_id = (await db.execute(_select(App.org_id).where(App.id == app_id))).scalar_one()
    uses: list[str] = []
    # Lookups are org-wide like tables, so any of the org's columns may use it.
    for tname, fname, ftype, formula, link in (await db.execute(
        _select(_TableModel.name, Field.name, Field.field_type, Field.formula, Field.link_config)
        .join(_TableModel, _TableModel.id == Field.table_id)
        .where(_TableModel.org_id == org_id)
    )).all():
        if (ftype == "lookup" and formula == lookup.id) or (
            isinstance(link, dict) and link.get("lookup_id") == lookup.id
        ):
            uses.append(f"column {tname}.{fname}")
    for form_name, label in (await db.execute(
        _select(Form.name, FormField.label).join(Form, Form.id == FormField.form_id)
        .where(Form.app_id == app_id, FormField.lookup_id == lookup.id)
    )).all():
        uses.append(f"form {form_name} › {label or 'field'}")
    for grid_name, overrides in (await db.execute(
        _select(DataGrid.name, DataGrid.column_overrides).where(DataGrid.app_id == app_id)
    )).all():
        for col, ov in (overrides or {}).items():
            if isinstance(ov, dict) and ov.get("lookup_id") == lookup.id:
                uses.append(f"grid {grid_name} › {col}")
    if uses and not input_data.get("force"):
        raise _in_use("Lookup", lookup.name, uses)
    lookup_name = lookup.name
    await LookupService(db).delete(lookup)
    await db.commit()
    return {"deleted": True, "lookup_name": lookup_name, "now_broken": uses}


@register("ai_builder.delete_data_grid")
async def delete_data_grid(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete a data grid (the table and its rows stay). Pages that show it
    and forms that embed it block the delete unless force=true, which also
    takes those widgets and form child grids away.

    input_data: name (required), force (optional bool)
    """
    from sqlalchemy import func, select as _select
    from sqlalchemy.orm.attributes import flag_modified
    from app.models.data_grid import DataGrid
    from app.models.form import Form
    from app.models.report import Dashboard
    from app.services.data_grid_service import DataGridService

    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("delete_data_grid requires `name`.")
    grid = (await db.execute(_select(DataGrid).where(
        DataGrid.app_id == app_id, func.lower(DataGrid.name) == name.lower(),
    ))).scalars().first()
    if grid is None:
        raise NotFoundError(f"No data grid named '{name}' in this app.")

    pages = [d for d in (await db.execute(_select(Dashboard).where(Dashboard.app_id == app_id))).scalars().all()
             if any(w.get("type") == "data_grid" and w.get("source_id") == grid.id for _r, w in _iter_widgets(d))]
    forms = [f for f in (await db.execute(_select(Form).where(Form.app_id == app_id))).scalars().all()
             if any(isinstance(a, dict) and a.get("data_grid_id") == grid.id for a in (f.data_grid_attachments or []))]
    uses = [f"page {d.name}" for d in pages] + [f"form {f.name} (child grid)" for f in forms]
    if uses and not input_data.get("force"):
        raise _in_use("Data grid", grid.name, uses)

    for d in pages:
        layout = dict(d.layout or {})
        for tab in layout.get("tabs", []) or []:
            for row in tab.get("rows", []) or []:
                row["cells"] = [c for c in row.get("cells", []) or []
                                if not ((c or {}).get("widget") or {}).get("source_id") == grid.id]
            tab["rows"] = [r for r in tab.get("rows", []) or [] if r.get("cells")]
        d.layout = layout
        flag_modified(d, "layout")
    for f in forms:
        f.data_grid_attachments = [a for a in f.data_grid_attachments or []
                                   if not (isinstance(a, dict) and a.get("data_grid_id") == grid.id)] or None
        flag_modified(f, "data_grid_attachments")
    grid_name = grid.name
    await DataGridService(db).delete_grid(grid.id, actor_id)
    return {"deleted": True, "grid_name": grid_name, "removed_from": uses}


@register("ai_builder.delete_saved_view")
async def delete_saved_view(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete a saved view of a table (in this app). Grids that opened with it
    fall back to the table's default view.

    input_data: table_name (required), view_name (required)
    """
    from sqlalchemy import func, select as _select
    from app.models.saved_view import TableSavedView

    table_name = (input_data.get("table_name") or "").strip()
    view_name = (input_data.get("view_name") or "").strip()
    if not table_name or not view_name:
        raise ValidationError("delete_saved_view requires `table_name` and `view_name`.")
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    view = (await db.execute(_select(TableSavedView).where(
        TableSavedView.app_id == app_id, TableSavedView.table_id == table_id,
        func.lower(TableSavedView.name) == view_name.lower(),
    ))).scalars().first()
    if view is None:
        raise NotFoundError(f"No saved view '{view_name}' on '{table_name}' in this app.")
    await db.delete(view)
    await db.commit()
    return {"deleted": True, "view_name": view_name, "table_name": table_name}


@register("ai_builder.delete_custom_role")
async def delete_custom_role(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete a custom role. Built-in roles (Viewer, Contributor, Admin) can't
    be deleted. Members and pending invites holding the role must move to
    another role first: pass reassign_to=<role name> to move them as part of
    the delete.

    input_data: name (required), reassign_to (optional role name)
    """
    from sqlalchemy import func, select as _select
    from app.models.app import App
    from app.models.app_invite import AppInvite
    from app.models.app_membership import AppMembership
    from app.models.role import Role
    from app.services.custom_role_service import CustomRoleService

    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("delete_custom_role requires `name`.")
    roles = (await db.execute(_select(Role).where(Role.app_id == app_id))).scalars().all()
    role = next((r for r in roles if r.name.lower() == name.lower()), None)
    if role is None:
        raise NotFoundError(f"No role named '{name}' in this app.")
    if role.is_builtin:
        raise ValidationError(f"'{role.name}' is a built-in role and can't be deleted.")

    members = (await db.execute(_select(AppMembership).where(AppMembership.role_id == role.id))).scalars().all()
    invites = (await db.execute(_select(AppInvite).where(AppInvite.role_id == role.id))).scalars().all()
    moved_to = None
    if members or invites:
        target_name = (input_data.get("reassign_to") or "").strip()
        if not target_name:
            raise ValidationError(
                f"Role '{role.name}' is held by {len(members)} member(s) and {len(invites)} invite(s). "
                "Pass reassign_to=<another role> to move them as part of the delete."
            )
        target = next((r for r in roles if r.name.lower() == target_name.lower() and r.id != role.id), None)
        if target is None:
            raise NotFoundError(f"No other role named '{target_name}' in this app.")
        for m in members:
            m.role_id = target.id
        for i in invites:
            i.role_id = target.id
        await db.flush()
        moved_to = target.name
    org_id = (await db.execute(_select(App.org_id).where(App.id == app_id))).scalar_one()
    role_name = role.name
    await CustomRoleService(db).delete_role(role.id, org_id=org_id, actor_id=actor_id)
    await db.commit()
    return {"deleted": True, "role_name": role_name, "members_moved": len(members),
            "invites_moved": len(invites), "moved_to": moved_to}


# ── Rules cleanup ──────────────────────────────────────────────────────────


async def link_records(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Fill a link column on EXISTING rows by matching a key — in place.

    After importing related sheets (Parts with a vendor_code, Vendors with a
    vendor_code), create the link (create_relationship / add_link_field), then
    call this to point every part at its vendor. One UPDATE: rows keep their
    ids, history, comments and attachments. Never delete and re-insert rows to
    set a link.

    input_data:
      table_name    – required, the table holding the link column (Parts)
      link_field    – required, the link column (vendor_id)
      match_column  – required, the key on this table (vendor_code)
      target_column – key on the linked table (default: same as match_column)
      overwrite     – optional bool; default only fills rows not yet linked
    """
    from app.db.routing import commit_data_sessions
    from app.models.field import Field
    from app.services.record_service import RecordService
    from sqlalchemy import select as _select

    table_name = (input_data.get("table_name") or "").strip()
    link_field = (input_data.get("link_field") or "").strip()
    match_column = (input_data.get("match_column") or "").strip()
    target_column = (input_data.get("target_column") or match_column).strip()
    overwrite = bool(input_data.get("overwrite", False))
    if not (table_name and link_field and match_column):
        raise ValidationError("link_records requires `table_name`, `link_field` and `match_column`.")

    visible = await TableRepository(db).list_accessible_by_app(app_id)
    child = _table_named(visible, table_name)
    if not child:
        raise NotFoundError(f"Table '{table_name}' not found in this organization.")
    child_fields = (await db.execute(_select(Field).where(Field.table_id == child.id))).scalars().all()
    by_name = {f.name.lower(): f for f in child_fields}
    link = by_name.get(link_field.lower())
    if not link:
        raise NotFoundError(f"link_records: '{table_name}' has no column '{link_field}'.")
    target_table_id = link.related_table_id or (link.link_config or {}).get("table_id")
    if not target_table_id:
        raise ValidationError(
            f"link_records: '{link.name}' is not a link to another table — create it with "
            "create_relationship or add_link_field(links_to='table') first."
        )
    match = by_name.get(match_column.lower())
    if not match:
        raise NotFoundError(f"link_records: '{table_name}' has no column '{match_column}'.")
    parent_fields = (await db.execute(_select(Field).where(Field.table_id == target_table_id))).scalars().all()
    target = {f.name.lower(): f for f in parent_fields}.get(target_column.lower())
    if not target:
        raise NotFoundError(
            f"link_records: the linked table has no column '{target_column}'. "
            f"Columns: {', '.join(sorted(f.name for f in parent_fields))}."
        )

    svc = RecordService(db, acting_app_id=app_id)
    cphys = await svc._get_physical_name(child.id)
    pphys = await svc._get_physical_name(target_table_id)
    session = await svc._data_db(child.id)
    lcol, mcol, tcol = f'"{link.name}"', f'"{match.name}"', f'"{target.name}"'
    key_c = f"BTRIM(CAST(c.{mcol} AS text))"
    key_p = f"BTRIM(CAST(p.{tcol} AS text))"

    dup = (await session.execute(text(
        f"SELECT {key_p} AS k FROM {pphys} p WHERE NULLIF({key_p}, '') IS NOT NULL "
        f"GROUP BY 1 HAVING COUNT(*) > 1 LIMIT 10"
    ))).scalars().all()
    if dup:
        raise ValidationError(
            f"link_records: '{target.name}' repeats on the linked table ({', '.join(map(str, dup))}), "
            "so those rows can't be matched to one record. Fix the duplicates or match on a unique column."
        )

    link_type = (await session.execute(text(
        "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
        "WHERE a.attrelid = CAST(:rel AS regclass) AND a.attname = :col AND NOT a.attisdropped"
    ), {"rel": cphys, "col": link.name})).scalar() or "text"
    has_updated_at = bool((await session.execute(text(
        "SELECT 1 FROM pg_attribute WHERE attrelid = CAST(:rel AS regclass) "
        "AND attname = 'updated_at' AND NOT attisdropped"
    ), {"rel": cphys})).scalar())
    only_unlinked = "" if overwrite else f" AND c.{lcol} IS NULL"
    stamp = ", updated_at = now()" if has_updated_at else ""
    try:
        result = await session.execute(text(
            f"UPDATE {cphys} AS c SET {lcol} = CAST(p.id AS {link_type}){stamp} "
            f"FROM {pphys} AS p WHERE NULLIF({key_c}, '') IS NOT NULL AND {key_c} = {key_p}{only_unlinked}"
        ))
    except Exception as exc:  # noqa: BLE001 — e.g. a read-only shared table
        raise ValidationError(f"link_records: could not update '{table_name}': {exc}") from exc
    linked = result.rowcount or 0

    unmatched = (await session.execute(text(
        f"SELECT DISTINCT {key_c} FROM {cphys} c WHERE NULLIF({key_c}, '') IS NOT NULL "
        f"AND NOT EXISTS (SELECT 1 FROM {pphys} p WHERE {key_p} = {key_c}) LIMIT 20"
    ))).scalars().all()
    still_unlinked = (await session.execute(text(
        f"SELECT COUNT(*) FROM {cphys} c WHERE c.{lcol} IS NULL"
    ))).scalar() or 0
    await commit_data_sessions(db)
    await db.commit()
    return {
        "table_name": child.name,
        "link_field": link.name,
        "linked_rows": linked,
        "rows_still_unlinked": int(still_unlinked),
        "unmatched_values": [str(v) for v in unmatched],
        "note": (
            "Rows were updated in place (same ids, history kept). Unmatched values "
            "have no record with that key on the linked table."
        ),
    }


async def update_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Change an existing rule in place — fix its formula, condition, message or
    name — instead of creating a second rule beside it.

    input_data:
      rule_name              – required, the rule to change
      new_name, description, severity, error_message_template, predicate_sql,
      default_set_json, default_value_template, condition_json – as create_rule
      formula_set_json       – formula: [{field, expression}] (replaces the set)
      formula_expression     – formula: single expression ('' clears it)
    Only the keys you pass change. Formulas are checked against the rule's
    table: unknown columns and names without curly brackets are refused.
    """
    from sqlalchemy import select as _select
    from app.models.rule import Rule
    from app.schemas.rule import RuleUpdate
    from app.services.rule_service import RuleService

    name = (input_data.get("rule_name") or "").strip()
    if not name:
        raise ValidationError("update_rule requires `rule_name`.")
    rule = (await db.execute(
        _select(Rule).where(Rule.app_id == app_id, Rule.name == name)
    )).scalar_one_or_none()
    if not rule:
        raise NotFoundError(f"Rule '{name}' not found.")

    changes: dict[str, Any] = {}
    for key in ("description", "severity", "error_message_template", "predicate_sql",
                "default_set_json", "default_value_template", "condition_json",
                "formula_expression"):
        if key in input_data:
            changes[key] = input_data[key]
    if input_data.get("new_name"):
        changes["name"] = str(input_data["new_name"]).strip()
    if "formula_set_json" in input_data:
        fset = input_data["formula_set_json"] or []
        if not isinstance(fset, list):
            raise ValidationError("update_rule: `formula_set_json` must be a list of {field, expression}.")
        if rule.table_id and fset:
            fixed = []
            for entry in fset:
                col = await _field_name_on_table(db, rule.table_id, str((entry or {}).get("field") or ""))
                if not col:
                    raise NotFoundError(
                        f"update_rule: column '{(entry or {}).get('field')}' not found on the rule's table."
                    )
                fixed.append({"field": col, "expression": str((entry or {}).get("expression") or "").strip()})
            fset = fixed
        changes["formula_set_json"] = fset
    if not changes:
        raise ValidationError("update_rule: pass at least one thing to change.")

    updated = await RuleService(db).update_rule(rule.id, RuleUpdate(**changes), actor_id=actor_id)
    return {
        "rule_id": updated.id,
        "rule_name": updated.name,
        "changed": sorted(changes),
        "formula_set_json": updated.formula_set_json,
        "formula_expression": updated.formula_expression,
    }


async def delete_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete a rule by name. Cascades to remove all of its bindings."""
    from sqlalchemy import select as _select
    from app.services.rule_service import RuleService
    from app.models.rule import Rule

    name = (input_data.get("rule_name") or "").strip()
    if not name:
        raise ValidationError("delete_rule requires `rule_name`.")
    rule = (await db.execute(
        _select(Rule).where(Rule.app_id == app_id, Rule.name == name)
    )).scalar_one_or_none()
    if not rule:
        raise NotFoundError(f"Rule '{name}' not found.")
    await RuleService(db).delete_rule(rule.id, actor_id=actor_id)
    return {"deleted_rule_name": name}


async def unbind_rule(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Remove a rule binding (rule keeps existing, just unattach from scope).

    input_data: rule_name, scope, scope_id (same semantics as bind_rule).
    """
    from sqlalchemy import select as _select
    from app.services.rule_service import RuleService
    from app.models.rule import Rule, RuleBinding

    rule_name = (input_data.get("rule_name") or "").strip()
    scope = (input_data.get("scope") or "").strip()
    scope_id = (input_data.get("scope_id") or "").strip()
    if not rule_name or not scope or not scope_id:
        raise ValidationError("unbind_rule requires `rule_name`, `scope`, `scope_id`.")

    rule = (await db.execute(
        _select(Rule).where(Rule.app_id == app_id, Rule.name == rule_name)
    )).scalar_one_or_none()
    if not rule:
        raise NotFoundError(f"Rule '{rule_name}' not found.")
    binding = (await db.execute(
        _select(RuleBinding).where(
            RuleBinding.rule_id == rule.id,
            RuleBinding.scope == scope,
            RuleBinding.scope_id == scope_id,
        )
    )).scalar_one_or_none()
    if not binding:
        return {"warning": "no_binding_found", "rule_name": rule_name, "scope": scope, "scope_id": scope_id}
    await RuleService(db).delete_binding(binding.id)
    return {"unbound": True, "rule_name": rule_name, "scope": scope, "scope_id": scope_id}


# ── Resource deletions ────────────────────────────────────────────────────


async def delete_form(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    from sqlalchemy import select as _select
    from app.services.form_service import FormService
    from app.models.form import Form
    name = (input_data.get("form_name") or "").strip()
    if not name:
        raise ValidationError("delete_form requires `form_name`.")
    form = (await db.execute(_select(Form).where(Form.app_id == app_id, Form.name == name))).scalar_one_or_none()
    if not form:
        raise NotFoundError(f"Form '{name}' not found.")
    await FormService(db).delete_form(form.id, actor_id=actor_id)
    return {"deleted_form_name": name}


async def delete_report(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    from sqlalchemy import select as _select
    from app.services.report_service import ReportService
    from app.models.report import Report
    name = (input_data.get("report_name") or "").strip()
    if not name:
        raise ValidationError("delete_report requires `report_name`.")
    report = (await db.execute(_select(Report).where(Report.app_id == app_id, Report.name == name))).scalar_one_or_none()
    if not report:
        raise NotFoundError(f"Report '{name}' not found.")
    await ReportService(db).delete_report(report.id, actor_id=actor_id)
    return {"deleted_report_name": name}


async def delete_dashboard(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    from sqlalchemy import select as _select
    from app.models.report import Dashboard
    name = (input_data.get("dashboard_name") or "").strip()
    if not name:
        raise ValidationError("delete_dashboard requires `dashboard_name`.")
    dashboard = (await db.execute(_select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == name))).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(f"Page '{name}' not found.")
    await db.delete(dashboard)
    await db.commit()
    return {"deleted_dashboard_name": name}


async def delete_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    from sqlalchemy import select as _select
    from app.services.workflow_service import WorkflowService
    from app.models.workflow import Workflow
    name = (input_data.get("workflow_name") or "").strip()
    if not name:
        raise ValidationError("delete_workflow requires `workflow_name`.")
    wf = (await db.execute(_select(Workflow).where(Workflow.app_id == app_id, Workflow.name == name))).scalar_one_or_none()
    if not wf:
        raise NotFoundError(f"Workflow '{name}' not found.")
    await WorkflowService(db).delete_workflow(wf.id, actor_id=actor_id)
    return {"deleted_workflow_name": name}


async def delete_workflow_trigger(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete one trigger from a workflow by name (the workflow itself stays)."""
    from sqlalchemy import select as _select
    from app.models.workflow import Workflow, WorkflowTrigger
    workflow_name = (input_data.get("workflow_name") or "").strip()
    trigger_name = (input_data.get("trigger_name") or "").strip()
    if not workflow_name or not trigger_name:
        raise ValidationError("delete_workflow_trigger requires `workflow_name` and `trigger_name`.")
    wf = (await db.execute(_select(Workflow).where(Workflow.app_id == app_id, Workflow.name == workflow_name))).scalar_one_or_none()
    if not wf:
        raise NotFoundError(f"Workflow '{workflow_name}' not found.")
    trig = (await db.execute(_select(WorkflowTrigger).where(
        WorkflowTrigger.workflow_id == wf.id, WorkflowTrigger.name == trigger_name,
    ))).scalar_one_or_none()
    if not trig:
        raise NotFoundError(f"Trigger '{trigger_name}' not found on workflow '{workflow_name}'.")
    await db.delete(trig)
    await db.commit()
    return {"deleted_trigger_name": trigger_name, "workflow_name": workflow_name}


# ── Granular form/page editing ────────────────────────────────────────────


async def add_form_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Append a single field to an existing form.

    input_data:
      form_name        – required
      field_name       – required, column name on the form's table
      label            – optional display label
      is_required      – optional bool
      step_number      – optional tab index (default 0)
      col_span         – optional 1|2|3|4 (default 2)
    """
    from sqlalchemy import select as _select
    from app.services.form_service import FormService
    from app.schemas.form import FormFieldCreate
    from app.models.form import Form, FormField
    from app.models.field import Field as _Field

    form_name = (input_data.get("form_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    if not form_name or not field_name:
        raise ValidationError("add_form_field requires `form_name` and `field_name`.")

    form = (await db.execute(_select(Form).where(Form.app_id == app_id, Form.name == form_name))).scalar_one_or_none()
    if not form:
        raise NotFoundError(f"Form '{form_name}' not found.")
    field = (await db.execute(_select(_Field).where(_Field.table_id == form.table_id, _Field.name == field_name))).scalar_one_or_none()
    if not field:
        raise NotFoundError(f"Field '{field_name}' not found on the form's table.")

    # Compute display_order = max + 1 across existing form fields.
    existing = (await db.execute(_select(FormField).where(FormField.form_id == form.id))).scalars().all()
    next_order = max((ff.display_order for ff in existing), default=-1) + 1

    ff = await FormService(db).add_form_field(form.id, FormFieldCreate(
        field_id=field.id,
        display_order=next_order,
        is_required=bool(input_data.get("is_required") or False),
        label=input_data.get("label"),
        step_number=int(input_data.get("step_number") or 0),
        validation_rules=None,
        visibility_condition=None,
    ))
    if input_data.get("col_span") is not None:
        from app.schemas.form import FormFieldUpdate
        await FormService(db).update_form_field(ff.id, FormFieldUpdate(col_span=int(input_data["col_span"])))
    return {"form_field_id": ff.id, "form_name": form_name, "field_name": field_name}


async def update_form_field(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Update one form field's settings.

    input_data:
      form_name           – required
      field_name          – required (column name on the form's table)
      label               – optional
      is_required         – optional bool
      col_span            – optional 1|2|3|4
      field_type_override – optional (pass null/empty to clear)
      lookup_id           – optional (for lookup overrides)
      relation_display_field – optional; for a relation/Table-Link field,
                            which parent column the picker/label shows
      step_number         – optional tab index
    """
    from sqlalchemy import select as _select
    from app.services.form_service import FormService
    from app.schemas.form import FormFieldUpdate
    from app.models.form import Form, FormField
    from app.models.field import Field as _Field

    form_name = (input_data.get("form_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    if not form_name or not field_name:
        raise ValidationError("update_form_field requires `form_name` and `field_name`.")
    form = (await db.execute(_select(Form).where(Form.app_id == app_id, Form.name == form_name))).scalar_one_or_none()
    if not form:
        raise NotFoundError(f"Form '{form_name}' not found.")
    field = (await db.execute(_select(_Field).where(_Field.table_id == form.table_id, _Field.name == field_name))).scalar_one_or_none()
    if not field:
        raise NotFoundError(f"Field '{field_name}' not found on the form's table.")
    ff = (await db.execute(_select(FormField).where(FormField.form_id == form.id, FormField.field_id == field.id))).scalar_one_or_none()
    if not ff:
        raise NotFoundError(f"Field '{field_name}' is not yet on form '{form_name}'. Use add_form_field first.")

    patch: dict[str, Any] = {}
    for k in ("label", "is_required", "is_readonly", "col_span", "field_type_override", "lookup_id", "relation_display_field", "step_number"):
        if k in input_data:
            patch[k] = input_data[k]
    await FormService(db).update_form_field(ff.id, FormFieldUpdate(**patch))
    return {"form_field_id": ff.id, "form_name": form_name, "field_name": field_name}


async def update_dashboard_layout(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Replace a page's layout JSON in one shot. Use for bulk reorganizes
    (rearranging widgets, renaming tabs, changing row heights). For single-
    widget add/remove prefer add_dashboard_widget / remove_dashboard_widget.

    Every widget is normalised through the same path as add_dashboard_widget,
    so `widget_type`/`source_name` shorthand is accepted and resolved. A layout
    that resolves to nothing is REJECTED rather than saved: writing it would
    blank a working page while the tool reported success.

    input_data:
      dashboard_name – required (parameter named dashboard_name for legacy reasons)
      layout         – required: {"tabs": [{"label", "rows": [{"cells"|"widgets": …}]}]}

    A widget may carry `width` ('two-thirds', 'one-third', …) for an unequal
    row; a cell read back from a saved layout carries the resolved `span`
    instead, and both are preserved, so a rearrange doesn't flatten a page that
    was laid out asymmetrically.

    `layout.refresh_seconds` (minimum 15) sets the page's auto-refresh cadence:
    every widget on it re-reads its data on that timer unless it carries its own
    `config.refresh_seconds`. Polling pauses while the tab is hidden. Top-level
    keys this tool doesn't write (icon, iconColor, hidden, …) survive the
    replace.
    """
    import uuid as _uuid
    from datetime import datetime as _dt
    from sqlalchemy import select as _select
    from sqlalchemy.orm.attributes import flag_modified as _flag_modified
    from app.models.report import Dashboard
    name = (input_data.get("dashboard_name") or "").strip()
    layout = input_data.get("layout")
    if not name or not isinstance(layout, dict):
        raise ValidationError("update_dashboard_layout requires `dashboard_name` and `layout` object.")
    dashboard = (await db.execute(_select(Dashboard).where(Dashboard.app_id == app_id, Dashboard.name == name))).scalar_one_or_none()
    if not dashboard:
        raise NotFoundError(f"Page '{name}' not found.")

    tabs_in = layout.get("tabs")
    if not isinstance(tabs_in, list) or not tabs_in:
        raise ValidationError(
            "update_dashboard_layout: `layout.tabs` must be a non-empty list of "
            '{"label": …, "rows": [...]} objects.'
        )

    tabs_out: list[dict[str, Any]] = []
    widget_count = 0
    for tab in tabs_in:
        if not isinstance(tab, dict):
            raise ValidationError("update_dashboard_layout: each tab must be an object.")
        rows_out: list[dict[str, Any]] = []
        for row in (tab.get("rows") or []):
            if not isinstance(row, dict):
                raise ValidationError("update_dashboard_layout: each row must be an object.")
            # `cells` is the stored shape ({"widget": {...}} per cell); `widgets`
            # is the shorthand models write. Accept either, and a bare widget
            # dict inside `cells` too.
            cells_out = []
            for raw in (row.get("cells") or row.get("widgets") or []):
                wrapped = isinstance(raw, dict) and "widget" in raw
                spec = raw.get("widget") if wrapped else raw
                if not isinstance(spec, dict):
                    raise ValidationError(
                        "update_dashboard_layout: each widget must be an object with "
                        "a `widget_type`."
                    )
                widget, _span = await _build_widget(
                    db, app_id, actor_id, spec, tool="update_dashboard_layout",
                )
                cell: dict[str, Any] = {"id": str(_uuid.uuid4()), "widget": widget}
                # Two ways a cell width arrives here, and both must survive: the
                # authoring word `width` on the widget spec (same vocabulary as
                # add_dashboard_widget), and the stored `span` on a cell the
                # caller read back and is sending again. Without the second, a
                # bulk rearrange would silently flatten every asymmetric row it
                # touched back to equal slots.
                span = _cell_span(spec, tool="update_dashboard_layout")
                if span is None and wrapped and raw.get("span"):
                    try:
                        span = max(1, min(12, int(raw["span"])))
                    except (TypeError, ValueError):
                        span = None
                if span:
                    cell["span"] = span
                cells_out.append(cell)
                widget_count += 1
            if not cells_out:
                continue  # a row with no widgets renders as a gap — drop it
            # A row is either equal slots or twelfths, never half of each: an
            # unspanned cell in a spanned row falls back to an equal share of
            # the cell count, so 'two-thirds' + nothing would come to 8 + 6 and
            # wrap. Hand the leftover to whichever cells didn't ask, rather
            # than rejecting a rearrange over a detail the caller can't see.
            if any("span" in c for c in cells_out):
                bare = [c for c in cells_out if "span" not in c]
                if bare:
                    claimed = sum(c["span"] for c in cells_out if "span" in c)
                    left = max(len(bare), 12 - claimed)
                    for c in bare:
                        c["span"] = max(1, left // len(bare))
            rows_out.append({
                "id": str(row.get("id") or "").strip() or str(_uuid.uuid4()),
                # The renderer gives each cell one slot of a `columns`-wide
                # grid, so columns MUST equal the cell count or the row renders
                # part-empty. See the layout model note in add_dashboard_widget.
                "columns": len(cells_out),
                "cells": cells_out,
            })
        tabs_out.append({
            "id": str(tab.get("id") or "").strip() or str(_uuid.uuid4()),
            "label": (tab.get("label") or "Overview").strip() or "Overview",
            "rows": rows_out,
        })

    if widget_count == 0:
        raise ValidationError(
            "update_dashboard_layout: the layout contains no widgets, which would "
            "blank the page. Send the full set of widgets you want the page to "
            "show, or use remove_dashboard_widget to drop individual ones."
        )

    # `layout.refresh_seconds` is the PAGE default — every widget on it
    # re-polls on that cadence unless it carries its own. Validated through the
    # same helper as the per-widget key so the floor is one number.
    page_meta = {k: v for k, v in layout.items() if k == "refresh_seconds"}
    if page_meta:
        await _normalise_widget_visibility(
            db, app_id, page_meta, tool="update_dashboard_layout",
        )
        layout = {**layout, **page_meta}

    # Merge, don't replace: top-level keys this tool doesn't own (icon,
    # iconColor, …) survive a reorganize.
    merged = dict(dashboard.layout or {})
    merged.update({k: v for k, v in layout.items() if k != "tabs"})
    merged["tabs"] = tabs_out
    dashboard.layout = merged
    dashboard.updated_at = _dt.utcnow()
    _flag_modified(dashboard, "layout")
    await db.commit()
    return {
        "dashboard_id": dashboard.id,
        "dashboard_name": name,
        "widget_count": widget_count,
        "tab_count": len(tabs_out),
    }


# ── Data introspection ───────────────────────────────────────────────────


async def query_records(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Read records from a table — agent's window into actual data.

    input_data:
      table_name – required
      limit      – optional, default 50, max 500
      filter_col – optional column to filter on
      filter_val – optional value
      search     – optional global text search
      sort_col   – optional column name
      sort_dir   – optional 'asc'|'desc'
    """
    from app.services.permission_service import PermissionService
    from app.services.record_service import RecordService

    table_name = (input_data.get("table_name") or "").strip()
    if not table_name:
        raise ValidationError("query_records requires `table_name`.")
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    limit = min(int(input_data.get("limit") or 50), 500)

    # Enforce row-level security for the invoking user (actor_id).
    perm = PermissionService(db)
    rls_where = await perm.build_rls_where(actor_id, app_id, table_id) if actor_id else None

    rows, total = await RecordService(db, acting_app_id=app_id).list_records(
        table_id,
        offset=0,
        limit=limit,
        filter_col=input_data.get("filter_col"),
        filter_val=input_data.get("filter_val"),
        search=input_data.get("search"),
        sort_col=input_data.get("sort_col"),
        sort_dir=input_data.get("sort_dir") or "asc",
        rls_where=rls_where,
    )
    # Mask hidden fields so the agent never sees protected values.
    hidden_cols = await perm.build_hidden_columns(actor_id, app_id, table_id) if actor_id else set()
    rows = PermissionService.mask_hidden_columns(rows, hidden_cols)
    return {"records": rows, "total": total, "returned": len(rows)}


async def delete_records(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Delete records from a table, optionally scoped by filter conditions.

    Called after the user has confirmed a destructive delete through the
    plan/consent flow. Filters are ANDed together; omit to delete every record.

    input_data:
      table_name – required
      filters    – optional list of {col, op, val} dicts
                   op: eq | neq | lt | lte | gt | gte | contains | is_null | is_not_null
    """
    from app.services.record_service import RecordService

    table_name = (input_data.get("table_name") or "").strip()
    if not table_name:
        raise ValidationError("delete_records requires `table_name`.")

    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    record_service = RecordService(db, acting_app_id=app_id)

    # Fetch matching record ids first so we can call delete_record() per row
    # (preserves audit trail, validation rules, tombstones, and workflow triggers).
    rows, _ = await record_service.list_records(
        table_id,
        offset=0,
        limit=10_000,
        filter_col=None,
        filter_val=None,
        search=None,
        sort_col=None,
        sort_dir="asc",
    )

    # Apply client-side filters (ANDed) to the fetched rows.
    filters = input_data.get("filters") or []
    if filters:
        def _matches(row: dict) -> bool:
            for f in filters:
                col = (f.get("col") or "").strip().lower()
                op = (f.get("op") or "eq").strip()
                val = f.get("val")
                row_val = row.get(col)
                if op == "is_null":
                    if row_val is not None:
                        return False
                elif op == "is_not_null":
                    if row_val is None:
                        return False
                elif op == "eq":
                    if str(row_val) != str(val):
                        return False
                elif op == "neq":
                    if str(row_val) == str(val):
                        return False
                elif op == "contains":
                    if val is None or str(val).lower() not in str(row_val or "").lower():
                        return False
                elif op in ("lt", "lte", "gt", "gte"):
                    try:
                        rv, fv = float(str(row_val)), float(str(val))
                    except (TypeError, ValueError):
                        rv, fv = str(row_val), str(val)
                    if op == "lt" and not (rv < fv):
                        return False
                    if op == "lte" and not (rv <= fv):
                        return False
                    if op == "gt" and not (rv > fv):
                        return False
                    if op == "gte" and not (rv >= fv):
                        return False
            return True
        rows = [r for r in rows if _matches(r)]

    deleted = 0
    failed: list[dict] = []
    for row in rows:
        rid = str(row.get("id", ""))
        if not rid:
            continue
        try:
            await record_service.delete_record(table_id, rid, actor_id=actor_id)
            deleted += 1
        except Exception as exc:
            # Same reason as `insert_records` — a delete blocked by a child row's
            # FK aborts the transaction, and without recovery every remaining
            # delete "fails" for that reason instead of its own.
            await _recover(db)
            failed.append({"record_id": rid, "error": str(exc)})

    result: dict[str, Any] = {"deleted_count": deleted, "table_name": table_name}
    if failed:
        result["failed"] = failed
    return result


# ── Custom roles + permissions ──────────────────────────────────────────


async def create_custom_role(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Create a custom role in this app (clone from a built-in role).

    input_data:
      name         – required
      description  – optional
      base_role    – optional 'Viewer'|'Contributor'|'Admin' (default 'Viewer')
    """
    from sqlalchemy import select as _select
    from app.models.role import Role
    from app.services.custom_role_service import CustomRoleService
    from app.schemas.role import CloneRoleRequest

    name = (input_data.get("name") or "").strip()
    if not name:
        raise ValidationError("create_custom_role requires `name`.")
    base_name = (input_data.get("base_role") or "Viewer").strip()

    # Clone, not create: `create_role` makes an EMPTY role (the Roles page's
    # "New role", whose grants the admin then ticks), and its schema has no
    # base_role — passing one was silently dropped, so every builder role came
    # out with no grants and its members were refused every table.
    base = (await db.execute(
        _select(Role).where(Role.app_id == app_id, Role.is_builtin.is_(True), Role.name == base_name)
    )).scalar_one_or_none()
    if base is None:
        raise ValidationError(f"base_role must be one of Viewer, Contributor, Admin (got '{base_name}').")

    org_id = await _get_org_id(db, app_id)
    role = await CustomRoleService(db).clone_role(
        base.id,
        CloneRoleRequest(name=name, description=input_data.get("description") or None),
        org_id=org_id,
        actor_id=actor_id or "",
    )
    return {"role_id": role.id, "role_name": role.name, "base_role": base.name}


async def set_field_permission(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Hide or lock a field for a custom role.

    input_data:
      role_name   – required (must be a custom role; built-ins are not editable)
      table_name  – required
      field_name  – required
      hidden      – optional bool
      readonly    – optional bool
    """
    from app.services.custom_role_service import CustomRoleService
    from app.schemas.role import BatchFieldPermissionsRequest, FieldPermissionCreate

    role_name = (input_data.get("role_name") or "").strip()
    table_name = (input_data.get("table_name") or "").strip()
    field_name = (input_data.get("field_name") or "").strip()
    if not role_name or not table_name or not field_name:
        raise ValidationError("set_field_permission requires `role_name`, `table_name`, `field_name`.")

    role = await _custom_role_by_name(db, app_id, role_name)
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    fields = await _fields_by_column(db, table_id)
    field = fields.get(field_name.lower())
    if not field:
        raise NotFoundError(
            f"Field '{field_name}' not found on table '{table_name}'. "
            f"Fields: {', '.join(sorted(fields))}."
        )

    # Pull current set, swap or add this field, write back via batch helper.
    service = CustomRoleService(db)
    current = await service.list_field_permissions(role.id)
    perms = [
        FieldPermissionCreate(field_id=p.field_id, is_hidden=p.is_hidden, is_readonly=p.is_readonly)
        for p in current if p.field_id != field.id
    ]
    hidden = bool(input_data.get("hidden") or False)
    readonly = bool(input_data.get("readonly") or False)
    # Neither flag set means "no restriction" — drop the row rather than store a no-op.
    if hidden or readonly:
        perms.append(FieldPermissionCreate(field_id=field.id, is_hidden=hidden, is_readonly=readonly))
    await service.batch_set_field_permissions(
        role.id, BatchFieldPermissionsRequest(permissions=perms),
        org_id=await _get_org_id(db, app_id), actor_id=actor_id,
    )
    return {
        "role_id": role.id, "role_name": role.name, "table_name": table_name,
        "field": field.name, "hidden": hidden, "readonly": readonly,
    }


async def set_role_access(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Allow or deny a custom role specific actions on a table's records, or
    the sight of a page — overriding what it inherited from its base role.

    input_data:
      role_name – required (a custom role)
      rules     – list of {table_name | page_name | form_name, actions, allowed}
                  table actions: view | create | edit | delete
                  page actions:  view
                  form actions:  run   (saving through the form; a role that can
                                 create/edit the form's table may save through
                                 it anyway — grant 'run' explicitly when it can't)
    """
    from app.models.form import Form
    from sqlalchemy import select as _select
    from app.models.report import Dashboard
    from app.schemas.role import BatchGrantsRequest, PermissionGrantCreate
    from app.services.custom_role_service import CustomRoleService

    role_name = (input_data.get("role_name") or "").strip()
    rules = input_data.get("rules")
    if not role_name or not isinstance(rules, list) or not rules:
        raise ValidationError("set_role_access requires `role_name` and a non-empty `rules` list.")
    role = await _custom_role_by_name(db, app_id, role_name)

    pages = (await db.execute(_select(Dashboard).where(Dashboard.app_id == app_id))).scalars().all()
    wanted: dict[tuple[str, str, str], bool] = {}
    applied: list[dict] = []
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict) or not isinstance(rule.get("allowed"), bool):
            raise ValidationError(f"rules[{i}] needs `allowed` (true/false).")
        actions = rule.get("actions") or []
        if isinstance(actions, str):
            actions = [actions]
        if rule.get("table_name"):
            # Specific `record` grants on the table id — what record endpoints
            # check (`check_permission(…, "record", action, table_id)`), and an
            # exact match wins over the role's wildcard.
            resource_type, valid = "record", {"view", "create", "edit", "delete"}
            resource_id = await _resolve_table_id_by_name(db, app_id, str(rule["table_name"]))
            label = str(rule["table_name"])
        elif rule.get("form_name"):
            resource_type, valid = "form", {"run", "view"}
            fname = str(rule["form_name"]).strip().lower()
            forms = (await db.execute(_select(Form).where(Form.app_id == app_id))).scalars().all()
            form = next((f for f in forms if f.name.strip().lower() == fname), None)
            if form is None:
                raise NotFoundError(
                    f"rules[{i}]: form '{rule['form_name']}' not found. "
                    f"Forms: {', '.join(sorted(f.name for f in forms)) or 'none'}."
                )
            resource_id, label = form.id, form.name
        elif rule.get("page_name"):
            resource_type, valid = "dashboard", {"view"}
            name = str(rule["page_name"]).strip().lower()
            page = next((p for p in pages if p.name.strip().lower() == name), None)
            if page is None:
                raise NotFoundError(
                    f"rules[{i}]: page '{rule['page_name']}' not found. "
                    f"Pages: {', '.join(sorted(p.name for p in pages))}."
                )
            resource_id, label = page.id, page.name
        else:
            raise ValidationError(f"rules[{i}] needs `table_name`, `page_name` or `form_name`.")
        bad = [a for a in actions if a not in valid]
        if not actions or bad:
            raise ValidationError(
                f"rules[{i}]: actions must be from {sorted(valid)} (got {actions})."
            )
        for action in actions:
            wanted[(resource_type, resource_id, action)] = rule["allowed"]
        applied.append({"target": label, "actions": actions, "allowed": rule["allowed"]})

    service = CustomRoleService(db)
    grants = [
        PermissionGrantCreate(
            resource_type=g.resource_type, resource_id=g.resource_id,
            action=g.action, allowed=g.allowed,
        )
        for g in await service.list_grants(role.id)
        if (g.resource_type, g.resource_id, g.action) not in wanted
    ]
    grants += [
        PermissionGrantCreate(resource_type=rt, resource_id=rid, action=act, allowed=allowed)
        for (rt, rid, act), allowed in wanted.items()
    ]
    await service.batch_set_grants(
        role.id, BatchGrantsRequest(grants=grants),
        org_id=await _get_org_id(db, app_id), actor_id=actor_id,
    )
    return {"role_id": role.id, "role_name": role.name, "applied": applied}


async def _custom_role_by_name(db: AsyncSession, app_id: str, role_name: str):
    """The app's custom role named `role_name` (case-insensitive; its id also
    accepted). Built-in roles are refused: their access is fixed, and field and
    row restrictions only apply to custom roles."""
    from sqlalchemy import select as _select
    from app.models.role import Role

    roles = (await db.execute(_select(Role).where(Role.app_id == app_id))).scalars().all()
    wanted = role_name.strip().lower()
    role = next((r for r in roles if r.id == role_name or r.name.lower() == wanted), None)
    custom = sorted(r.name for r in roles if not r.is_builtin)
    if role is None:
        raise NotFoundError(
            f"Role '{role_name}' not found. Custom roles in this app: "
            f"{', '.join(custom) or 'none — create one with ai_builder.create_custom_role'}."
        )
    if role.is_builtin:
        raise ValidationError(
            f"'{role.name}' is a built-in role and can't be restricted. "
            f"Use a custom role: {', '.join(custom) or 'create one with ai_builder.create_custom_role'}."
        )
    return role


async def _fields_by_column(db: AsyncSession, table_id: str) -> dict:
    """A table's fields keyed by lowercased column name — the key row filters and
    field permissions are written against."""
    from sqlalchemy import select as _select
    from app.models.field import Field as _Field

    rows = (await db.execute(_select(_Field).where(_Field.table_id == table_id))).scalars().all()
    return {f.name.lower(): f for f in rows}


_ROW_FILTER_OPS = {
    "eq", "neq", "gt", "lt", "gte", "lte", "contains", "starts_with", "in",
    "is_null", "is_not_null",
}


async def _row_filter_conditions(
    db: AsyncSession, app_id: str, table_id: str, table_name: str,
    conditions: list, *, allow_related: bool,
) -> list[dict]:
    """Validate builder-supplied row-filter conditions and convert them to the
    stored format `_build_rls_where` reads. Unknown columns and operators are
    rejected here — at query time they would be silently skipped, which lifts
    the restriction the model thinks it set."""
    if not isinstance(conditions, list):
        raise ValidationError("`conditions` must be a list.")
    fields = await _fields_by_column(db, table_id)
    out: list[dict] = []
    for i, cond in enumerate(conditions):
        if not isinstance(cond, dict):
            raise ValidationError(f"conditions[{i}] must be an object.")
        col = str(cond.get("field") or "").strip().lower()
        op = str(cond.get("op") or "eq").strip()
        if col not in fields:
            raise ValidationError(
                f"conditions[{i}]: '{cond.get('field')}' is not a field of '{table_name}'. "
                f"Fields: {', '.join(sorted(fields))}."
            )
        if op == "in_related":
            if not allow_related:
                raise ValidationError(
                    f"conditions[{i}]: in_related can't be nested inside another in_related."
                )
            related = cond.get("related")
            if not isinstance(related, dict) or not related.get("table_name"):
                raise ValidationError(
                    f"conditions[{i}]: in_related needs `related` = "
                    "{table_name, conditions, logic}."
                )
            related_name = str(related["table_name"]).strip()
            related_id = await _resolve_table_id_by_name(db, app_id, related_name)
            out.append({
                "field": col,
                "op": "in_related",
                "value": {
                    "table_id": related_id,
                    "conditions": await _row_filter_conditions(
                        db, app_id, related_id, related_name,
                        related.get("conditions") or [], allow_related=False,
                    ),
                    "logic": "OR" if str(related.get("logic", "AND")).upper() == "OR" else "AND",
                },
            })
            continue
        if op not in _ROW_FILTER_OPS:
            raise ValidationError(
                f"conditions[{i}]: unknown op '{op}'. "
                f"Use one of: {', '.join(sorted(_ROW_FILTER_OPS | {'in_related'}))}."
            )
        if op in ("is_null", "is_not_null"):
            out.append({"field": col, "op": op})
            continue
        value = cond.get("value")
        if value is None or value == "" or (op == "in" and not isinstance(value, list)):
            raise ValidationError(
                f"conditions[{i}]: op '{op}' needs a `value`"
                + (" list." if op == "in" else ".")
            )
        out.append({"field": col, "op": op, "value": value})
    if not out:
        raise ValidationError(
            f"No conditions given for '{table_name}'. To remove a role's filter "
            "on a table, call with `clear: true`."
        )
    return out


async def set_row_security_filter(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Restrict which rows a role can see on a table.

    input_data:
      role_name    – required (a custom role)
      table_name   – required
      conditions   – list of {field, op, value} / {field, op: "in_related", related}
      logic        – optional "AND" (default) | "OR"
      clear        – optional bool: remove this role's filter on the table
    """
    from app.services.custom_role_service import CustomRoleService
    from app.schemas.role import BatchRowFiltersRequest, RowSecurityFilterCreate

    role_name = (input_data.get("role_name") or "").strip()
    table_name = (input_data.get("table_name") or "").strip()
    if not role_name or not table_name:
        raise ValidationError("set_row_security_filter requires `role_name` and `table_name`.")
    role = await _custom_role_by_name(db, app_id, role_name)
    table_id = await _resolve_table_id_by_name(db, app_id, table_name)
    clear = bool(input_data.get("clear"))
    logic = "OR" if str(input_data.get("logic", "AND")).upper() == "OR" else "AND"
    conditions = [] if clear else await _row_filter_conditions(
        db, app_id, table_id, table_name,
        input_data.get("conditions") or [], allow_related=True,
    )

    service = CustomRoleService(db)
    filters = [
        RowSecurityFilterCreate(
            table_id=f.table_id,
            conditions=(f.filter_expr or {}).get("conditions") or [],
            logic=(f.filter_expr or {}).get("logic") or "AND",
        )
        for f in await service.list_row_filters(role.id)
        if f.table_id != table_id and isinstance(f.filter_expr, dict)
    ]
    if not clear:
        filters.append(RowSecurityFilterCreate(table_id=table_id, conditions=conditions, logic=logic))
    await service.batch_set_row_filters(
        role.id, BatchRowFiltersRequest(filters=filters),
        org_id=await _get_org_id(db, app_id), actor_id=actor_id,
    )
    return {
        "role_id": role.id, "role_name": role.name, "table_name": table_name,
        "cleared": clear, "conditions": conditions, "logic": logic,
    }


# ── Publishing ────────────────────────────────────────────────────────────


async def publish_app(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Snapshot the app's current schema as a new published version.

    input_data:
      release_notes – optional human-readable changelog
    """
    from app.services.publishing_service import PublishingService
    version = await PublishingService(db).publish(
        app_id, actor_id=actor_id or "", release_notes=input_data.get("release_notes"),
    )
    return {
        "version_id": version.id,
        "version_number": version.version_number,
        "release_notes": version.release_notes,
    }


async def list_app_versions(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """List published versions of this app (most recent first)."""
    from app.services.publishing_service import PublishingService
    versions, total = await PublishingService(db).list_versions(
        app_id, offset=int(input_data.get("offset") or 0), limit=int(input_data.get("limit") or 50),
    )
    return {
        "total": total,
        "versions": [
            {
                "version_id": v.id,
                "version_number": v.version_number,
                "published_at": str(v.created_at),
                "published_by": v.published_by,
                "release_notes": v.release_notes,
            }
            for v in versions
        ],
    }


async def revert_app_version(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Restore the app's schema to a prior published version (creates a new
    version entry pointing back at the source).

    input_data:
      version_number – required
    """
    from app.services.revert_service import RevertService
    version_number = input_data.get("version_number")
    if not isinstance(version_number, int):
        raise ValidationError("revert_app_version requires integer `version_number`.")
    version = await RevertService(db).revert_to_version(
        app_id, version_number=version_number, actor_id=actor_id or "",
    )
    return {
        "new_version_id": version.id,
        "new_version_number": version.version_number,
        "reverted_to": version_number,
    }


# ── Workflow inspection + step-level editing + run debugging ──────────────


async def _get_workflow_by_name(db: AsyncSession, app_id: str, name: str):
    from sqlalchemy import select as _select
    from app.models.workflow import Workflow
    wf = (await db.execute(_select(Workflow).where(Workflow.app_id == app_id, Workflow.name == name))).scalar_one_or_none()
    if not wf:
        raise NotFoundError(f"Workflow '{name}' not found in this app.")
    return wf


async def inspect_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Return a full snapshot of a workflow: meta, all steps, all triggers.

    Call this BEFORE editing a workflow — it's the only way to see what's
    there without destructively replacing all steps.
    """
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep, WorkflowTrigger
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    steps = (await db.execute(_select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id))).scalars().all()
    triggers = (await db.execute(_select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == wf.id))).scalars().all()
    return {
        "workflow": {
            "id": wf.id, "name": wf.name, "description": wf.description,
            "table_id": wf.table_id, "is_active": wf.is_active,
            "trigger_type": wf.trigger_type, "cron_expression": wf.cron_expression,
        },
        "steps": [
            {
                "id": s.id, "node_type": s.node_type, "label": s.label,
                "action_type": s.action_type, "action_config": s.action_config or {},
                "next_step_id": s.next_step_id, "branches": s.branches,
                "loop_config": s.loop_config,
            }
            for s in steps
        ],
        "triggers": [
            {
                "id": t.id, "name": t.name, "trigger_type": t.trigger_type,
                "table_id": t.table_id, "cron_expression": t.cron_expression,
                "is_active": t.is_active,
            }
            for t in triggers
        ],
    }


async def list_workflow_runs(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """List recent runs for a workflow (newest first). Useful for debugging.

    input_data: workflow_name, limit (default 20, max 100)
    """
    from sqlalchemy import select as _select, desc as _desc
    from app.models.workflow import WorkflowRun
    from app.db.routing import data_db_for_app
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    limit = min(int(input_data.get("limit") or 20), 100)
    # `workflows` is control-plane, the runs are on the app's shard.
    runs = (await (await data_db_for_app(db, app_id)).execute(
        _select(WorkflowRun).where(WorkflowRun.workflow_id == wf.id)
        .order_by(_desc(WorkflowRun.triggered_at)).limit(limit)
    )).scalars().all()
    return {
        "workflow_id": wf.id, "workflow_name": wf.name,
        "runs": [
            {
                "id": r.id, "triggered_at": str(r.triggered_at),
                "trigger_type": r.trigger_type, "status": r.status,
                "steps_total": r.steps_total, "steps_succeeded": r.steps_succeeded,
                "duration_ms": r.duration_ms, "error": r.error,
                "record_id": r.record_id,
            }
            for r in runs
        ],
    }


async def get_workflow_run(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Drill into one workflow run — returns the run summary plus the per-step
    trace (action_type, status, duration, error, captured logs).
    """
    from sqlalchemy import select as _select
    from app.models.workflow import Workflow, WorkflowRun
    from app.models.workflow_step_run import WorkflowStepRun
    from app.db.routing import data_db_for_app

    run_id = (input_data.get("run_id") or "").strip()
    if not run_id:
        raise ValidationError("get_workflow_run requires `run_id`.")
    # Scoped to this app's shard rather than searched for: a run belonging to an
    # app on another shard is invisible here, which is the same answer the
    # ownership check below gave before.
    data = await data_db_for_app(db, app_id)
    run = (await data.execute(_select(WorkflowRun).where(WorkflowRun.id == run_id))).scalar_one_or_none()
    if not run:
        raise NotFoundError(f"Run '{run_id}' not found.")
    wf = (await db.execute(_select(Workflow).where(Workflow.id == run.workflow_id))).scalar_one_or_none()
    if not wf or wf.app_id != app_id:
        raise NotFoundError(f"Run '{run_id}' does not belong to this app.")
    step_runs = (await data.execute(
        _select(WorkflowStepRun).where(WorkflowStepRun.run_id == run.id).order_by(WorkflowStepRun.started_at)
    )).scalars().all()
    return {
        "run": {
            "id": run.id, "workflow_id": run.workflow_id,
            "triggered_at": str(run.triggered_at), "trigger_type": run.trigger_type,
            "status": run.status, "steps_total": run.steps_total,
            "steps_succeeded": run.steps_succeeded, "duration_ms": run.duration_ms,
            "error": run.error, "record_id": run.record_id,
        },
        "steps": [
            {
                "step_id": sr.step_id, "action_type": sr.action_type,
                "status": sr.status, "duration_ms": sr.duration_ms,
                "error": sr.error, "logs": sr.logs,
                "started_at": str(sr.started_at) if sr.started_at else None,
            }
            for sr in step_runs
        ],
    }


async def add_workflow_step(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Append a single step to an existing workflow.

    input_data:
      workflow_name    – required
      label            – required
      node_type        – required: 'action' | 'if_else' | 'switch' | 'loop' | 'end'
      action_type      – required for node_type='action'
      action_config    – action-type-specific dict
      after_step_label – optional: insert after this step (rewires its next_step_id)
                         If omitted, becomes a free-floating step (you must set
                         next_step_id of another step to link it).
    """
    import uuid as _uuid
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    label = (input_data.get("label") or "").strip()
    node_type = (input_data.get("node_type") or "").strip()
    if not label or not node_type:
        raise ValidationError("add_workflow_step requires `label` and `node_type`.")

    new_step = WorkflowStep(
        id=str(_uuid.uuid4()), workflow_id=wf.id,
        node_type=node_type, label=label,
        action_type=input_data.get("action_type"),
        action_config=input_data.get("action_config") or {},
        next_step_id=None, branches=None, loop_config=None,
        position_x=0.0, position_y=0.0,
    )
    db.add(new_step)
    await db.flush()

    # If after_step_label is set, splice the new step into the chain:
    # predecessor.next_step_id = new_step.id; new_step.next_step_id = old next.
    after_label = (input_data.get("after_step_label") or "").strip()
    if after_label:
        pred = (await db.execute(
            _select(WorkflowStep).where(
                WorkflowStep.workflow_id == wf.id, WorkflowStep.label == after_label,
            )
        )).scalar_one_or_none()
        if not pred:
            raise NotFoundError(f"Step '{after_label}' not found in workflow '{wf.name}'.")
        new_step.next_step_id = pred.next_step_id
        pred.next_step_id = new_step.id

    await _redraw_workflow(db, wf)
    await db.commit()
    return {"step_id": new_step.id, "label": label, "workflow_name": wf.name}


async def update_workflow_step(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Edit one step's settings (label, action_type, action_config, next_step_id,
    branches, loop_config). Pass only the keys you want to change.

    `action_config` is shallow-merged into the existing config — passing
    `{code: "..."}` patches just the `code` key and preserves any other
    keys (inputs, outputs, secret refs). To clear the whole config, pass
    `replace_action_config: true` alongside `action_config`.

    input_data: workflow_name, step_label (matches current label), plus any of
    the patch keys.
    """
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep
    from sqlalchemy.orm.attributes import flag_modified

    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    step_label = (input_data.get("step_label") or "").strip()
    if not step_label:
        raise ValidationError("update_workflow_step requires `step_label`.")
    step = (await db.execute(
        _select(WorkflowStep).where(
            WorkflowStep.workflow_id == wf.id, WorkflowStep.label == step_label,
        )
    )).scalar_one_or_none()
    if not step:
        raise NotFoundError(f"Step '{step_label}' not found in '{wf.name}'.")

    replace_cfg = bool(input_data.get("replace_action_config", False))
    for k in ("label", "action_type", "next_step_id", "branches", "loop_config", "node_type"):
        if k in input_data:
            value = input_data[k]
            if k in ("branches", "loop_config") and isinstance(value, str) and value.strip():
                # Sent as JSON text instead of a list / object.
                import json as _json
                try:
                    value = _json.loads(value)
                except ValueError as exc:
                    raise ValidationError(f"`{k}` must be a JSON {'list' if k == 'branches' else 'object'}.") from exc
            setattr(step, k, value)
    if step.node_type == "if_else" and ("branches" in input_data or "node_type" in input_data):
        # The same normalization create_workflow applies: a text condition
        # stored as written crashed the engine when the branch was evaluated.
        # (Not switch: its case value may sit at branch.value, which the
        # normalizer doesn't carry over.)
        _normalize_branches([step])
        flag_modified(step, "branches")
    if "action_config" in input_data:
        new_cfg = input_data["action_config"] or {}
        if replace_cfg or not isinstance(step.action_config, dict):
            step.action_config = new_cfg
        else:
            merged = dict(step.action_config)
            merged.update(new_cfg)
            step.action_config = merged
        flag_modified(step, "action_config")
    await _redraw_workflow(db, wf)
    await db.commit()
    return {"step_id": step.id, "label": step.label}


async def update_workflow_python_code(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Narrow tool — replace the Python code of a `python`-action step
    without touching any other action_config keys. Use this instead of
    update_workflow_step when you only want to change the code.

    input_data: workflow_name, step_label, code
    """
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep
    from sqlalchemy.orm.attributes import flag_modified

    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    step_label = (input_data.get("step_label") or "").strip()
    code = input_data.get("code")
    if not step_label or code is None:
        raise ValidationError("update_workflow_python_code requires `step_label` and `code`.")
    step = (await db.execute(
        _select(WorkflowStep).where(
            WorkflowStep.workflow_id == wf.id, WorkflowStep.label == step_label,
        )
    )).scalar_one_or_none()
    if not step:
        raise NotFoundError(f"Step '{step_label}' not found in '{wf.name}'.")
    if step.action_type != "python":
        raise ValidationError(
            f"Step '{step_label}' is action_type='{step.action_type}', not 'python'. "
            "Use update_workflow_step for non-python steps."
        )
    cfg = dict(step.action_config or {})
    cfg["code"] = str(code)
    step.action_config = cfg
    flag_modified(step, "action_config")
    await _redraw_workflow(db, wf)
    await db.commit()
    return {"step_id": step.id, "label": step.label, "code_length": len(str(code))}


async def delete_workflow_step(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Remove one step + auto-rewire: any step whose next_step_id pointed at
    the deleted step now points at the deleted step's next_step_id (so the
    chain stays connected). Branch / loop references to the deleted step
    are NOT auto-fixed — flagged in the response so the agent can patch them.
    """
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    step_label = (input_data.get("step_label") or "").strip()
    if not step_label:
        raise ValidationError("delete_workflow_step requires `step_label`.")
    step = (await db.execute(
        _select(WorkflowStep).where(
            WorkflowStep.workflow_id == wf.id, WorkflowStep.label == step_label,
        )
    )).scalar_one_or_none()
    if not step:
        raise NotFoundError(f"Step '{step_label}' not found in '{wf.name}'.")
    target_next = step.next_step_id

    # Rewire next_step_id references in this workflow only.
    all_steps = (await db.execute(_select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id))).scalars().all()
    orphan_branch_refs: list[str] = []
    for s in all_steps:
        if s.id == step.id:
            continue
        if s.next_step_id == step.id:
            s.next_step_id = target_next
        # Surface branch/loop references for the agent to fix manually.
        if isinstance(s.branches, list):
            for b in s.branches:
                if isinstance(b, dict) and b.get("next_step_id") == step.id:
                    orphan_branch_refs.append(s.label or s.id)
        if isinstance(s.loop_config, dict) and s.loop_config.get("body_step_id") == step.id:
            orphan_branch_refs.append(s.label or s.id)

    await db.delete(step)
    await _redraw_workflow(db, wf)
    await db.commit()
    return {
        "deleted_step_label": step_label,
        "rewired_next": True,
        "orphan_branch_refs": list(set(orphan_branch_refs)),
    }


async def enable_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Set the workflow's is_active = True (so triggers fire)."""
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    wf.is_active = True
    await db.commit()
    return {"workflow_name": wf.name, "is_active": True}


async def disable_workflow(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Set the workflow's is_active = False (triggers stop firing, no runs)."""
    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    wf.is_active = False
    await db.commit()
    return {"workflow_name": wf.name, "is_active": False}


async def test_workflow_step(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Run a single step in isolation against a sample record (no
    WorkflowRun row written, no downstream steps fire). Useful for
    iterating on an `action_config` without firing the whole workflow.

    NOTE: for `action` nodes, real side effects DO happen (emails sent,
    webhooks called, records written). Use a throw-away `record` when
    iterating.

    input_data:
      workflow_name – required
      step_label    – required
      record        – optional dict (the in-flight record)
      context       – optional dict (workflow context)
    """
    from sqlalchemy import select as _select
    from app.models.workflow import WorkflowStep
    from app.workflow.engine import _ACTION_HANDLERS
    import time as _time

    wf = await _get_workflow_by_name(db, app_id, (input_data.get("workflow_name") or "").strip())
    step_label = (input_data.get("step_label") or "").strip()
    if not step_label:
        raise ValidationError("test_workflow_step requires `step_label`.")
    step = (await db.execute(
        _select(WorkflowStep).where(
            WorkflowStep.workflow_id == wf.id, WorkflowStep.label == step_label,
        )
    )).scalar_one_or_none()
    if not step:
        raise NotFoundError(f"Step '{step_label}' not found.")

    record = input_data.get("record") or {}
    context = dict(input_data.get("context") or {})
    context.setdefault("_app_id", app_id)
    # The same test identity the builder's Debug panel uses (routes/workflows.py):
    # a step offloaded to a runtime is resumed by workflow + run id when its
    # result comes back, and a `test-` run id matches no real run.
    context.setdefault("_workflow_id", wf.id)
    import uuid as _uuid
    context.setdefault("_run_id", f"test-{_uuid.uuid4()}")
    if step.node_type != "action":
        return {
            "skipped": True,
            "reason": "test_workflow_step currently supports node_type='action'. For control-flow nodes use the workflow's regular test UI.",
        }
    handler = _ACTION_HANDLERS.get(step.action_type or "")
    if not handler:
        raise ValidationError(f"No handler for action_type '{step.action_type}'.")
    start = _time.time()
    try:
        result = await handler(step.action_config or {}, record, context, db)
        if (result or {}).get("__pause__") == "wait_for_tool" and result.get("tool_job_id"):
            # Pinned to a runtime: the handler only queued the job, so wait for
            # what the code did there instead of reporting the queueing as a pass.
            from app.services.tool_test_service import ToolTestService
            finished = await ToolTestService(db).finish_offloaded_step(
                result["tool_job_id"], context,
            )
            context.update(finished["output"])
            out: dict[str, Any] = {
                "ok": finished["state"] == "done",
                "duration_ms": int((_time.time() - start) * 1000),
                "ran_on_runtime": True,
                "logs": "\n".join(p for p in (result.get("logs"), finished["logs"]) if p),
                "context_after": context,
            }
            if finished["state"] == "failed":
                out["error"] = finished["error"]
            elif finished["state"] == "timeout":
                out["error"] = (
                    f"The runtime didn't finish within {out['duration_ms'] // 1000}s. "
                    "Check that it is online; the result will be recorded on job "
                    f"{result['tool_job_id']} when it does."
                )
            return out
        return {
            "ok": True,
            "duration_ms": int((_time.time() - start) * 1000),
            "logs": (result or {}).get("logs"),
            "context_after": context,
        }
    except Exception as exc:
        return {
            "ok": False,
            "duration_ms": int((_time.time() - start) * 1000),
            "error": str(exc),
            "context_after": context,
        }


async def _get_org_id(db: AsyncSession, app_id: str) -> str:
    """Resolve org_id from app_id for tools that need it."""
    from sqlalchemy import text as _text
    row = (await db.execute(_text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})).fetchone()
    if not row:
        raise NotFoundError(f"App {app_id} not found.")
    return row[0]


# ── The app-wide audit ───────────────────────────────────────────────────────
#
# `unwidgeted_count` on add_dashboard_widget proved the pattern: a server-checked
# todo list the model cannot talk its way past beats any amount of prompt prose.
# That check covers one page. This is the same idea for the whole app.
#
# Everything here is mechanical — it reads rows and compares ids. Nothing asks a
# model whether the app is any good, because "is this page well composed" is
# precisely what the builder already believes it got right.
#
# Severity is the whole contract. A `blocker` means a user will open this app
# and find something broken or missing, and the prompt forbids reporting the
# build complete while one stands. A `warning` is a judgement call the model is
# asked to mention rather than silently accept — so anything a reasonable build
# might legitimately leave undone belongs there, or the stop condition becomes
# noise the model learns to work around.

_BLOCKER = "blocker"
_WARNING = "warning"

#: The sentinel description `LookupService.rebuild_roles_lookup` stamps on the
#: per-app Roles lookup. Every app gets one whether or not anything uses it, so
#: counting it as unbound would make a brand-new app start life with a blocker.
_SYSTEM_LOOKUP_DESCRIPTION = "__system:roles__"


def _widget_kind(widget: dict) -> str:
    """A widget's type, from the key the LAYOUT uses.

    `add_dashboard_widget` returns `widget_type` to the model but writes `type`
    into the stored layout (see `_build_widget`). Reading the return shape here
    silently types every widget as "", which makes every page look empty.
    """
    return str(widget.get("type") or widget.get("widget_type") or "").strip()


#: Widgets that put something on a page but show no data. A page made only of
#: these is a title card, not a screen.
_LAYOUT_ONLY_WIDGETS = {"text", "divider", "spacer", "image", "rich_text"}

#: Widgets that put records in front of the user. A page with none of these
#: shows numbers about data nobody can reach from here.
_RECORD_BEARING_WIDGETS = {
    "form", "report", "data_grid", "kanban", "schedule", "chart", "map",
    "timesheet", "list", "activity", "section",
}

#: Report config keys that must be present AND name a live column on the
#: report's own table. `create_report` already enforces these at creation, so a
#: break here means the schema moved afterwards — a renamed field, a deleted
#: one, or an import that repointed the table.
_REPORT_REQUIRED_COLUMNS = {
    "chart": ("group_by",),
    "map": ("lat_field", "lng_field"),
    "kanban": ("column_field",),
    "schedule": ("date_field", "title_field"),
}

#: Keys that are optional, but must still resolve when the config carries them.
_REPORT_OPTIONAL_COLUMNS = {
    "kanban": ("title_field",),
    "schedule": ("end_date_field",),
    "timesheet": ("date_field", "title_field"),
}

#: One finding kind per report type, so the message can name the surface the
#: user will actually see rather than "a report".
_REPORT_FINDING_KIND = {
    "chart": "chart_binding_broken",
    "map": "map_without_coordinates",
    "kanban": "kanban_without_column_field",
    "schedule": "schedule_without_date_field",
    "timesheet": "report_binding_broken",
}


async def _formula_findings(db: AsyncSession, app_id: str, table: dict, rows: list[dict]) -> list[dict]:
    """Computed columns that read `#ERROR`, columns set by more than one source,
    and formula rules that apply nowhere — for one table."""
    from sqlalchemy import select as _select
    from app.models.field import Field

    fields = (await db.execute(_select(Field).where(Field.table_id == table["id"]))).scalars().all()
    by_column, rules = await _formula_sources(db, app_id, table["id"], fields)
    tname = table.get("name")
    out: list[dict] = []

    errors: dict[str, tuple[int, str]] = {}
    for row in rows or []:
        for col, err in (row.get("_formula_errors") or {}).items():
            n, first = errors.get(col, (0, str(err)))
            errors[col] = (n + 1, first)
    for col, (n, err) in sorted(errors.items()):
        src = (by_column.get(col) or [{}])[0]
        where = f"rule '{src['rule']}'" if src.get("rule") else "the column's own formula"
        out.append(_finding(
            _BLOCKER, "formula_errors", "table", table["id"], tname,
            f"'{col}' on '{tname}' shows #ERROR on {n} of the {len(rows)} rows checked "
            f"(computed by {where}): {err}",
            "get_table_fields to see what computes the column, then fix that ONE "
            "source — update_field for a column formula, update_rule for a rule — "
            "with {exact_column} references; query_records to confirm.",
        ))
    for col, sources in sorted(by_column.items()):
        if len(sources) < 2:
            continue
        winner = sources[0]
        hidden = ", ".join(
            f"rule '{x['rule']}'" if x.get("rule") else x["source"] for x in sources[1:]
        )
        out.append(_finding(
            _WARNING, "formula_overridden", "table", table["id"], tname,
            f"'{col}' on '{tname}' is computed by "
            f"{('rule ' + repr(winner['rule'])) if winner.get('rule') else winner['source']}; "
            f"{hidden} is ignored. Two definitions of one value drift apart.",
            "Keep one source: delete or update the one that should not apply, or "
            "explain to the user why both exist.",
        ))
    for rule in rules:
        if rule.get("computes") or rule.get("from_another_app"):
            continue
        out.append(_finding(
            _WARNING, "formula_rule_not_applied", "rule", None, rule["name"],
            f"Formula rule '{rule['name']}' on '{tname}' computes nothing: "
            f"{rule.get('not_applied_because')}.",
            "Recreate it with create_rule(kind='formula', table_name, "
            "formula_set_json=[{field, expression}]) or delete_rule if it is not needed.",
        ))
    return out


def _finding(
    severity: str, kind: str, res_type: str, res_id: str | None, name: str,
    message: str, fix: str,
) -> dict[str, Any]:
    return {
        "severity": severity,
        "kind": kind,
        "resource": {"type": res_type, "id": res_id, "name": name},
        "message": message,
        "fix": fix,
    }


def _reachable_table_ids(snapshot: dict, used_ids: set[str]) -> set[str]:
    """Tables a user can actually get to from some page.

    A widget rarely points at a table directly — it points at a report, a data
    grid or a form, each of which names the table it reads. Resolving that
    indirection is the difference between a useful check and one that calls
    every table in a well-built app unreachable.

    Child tables attached to a record page as a tab count too: they are reached
    through their parent, which is the layout record pages exist to produce.
    """
    reachable = set(used_ids)

    for kind in ("reports", "data_grids", "forms"):
        for row in snapshot.get(kind) or []:
            if row.get("id") in used_ids and row.get("table_id"):
                reachable.add(row["table_id"])

    # Child tabs: form.attachments names a data_grid, the grid names the table.
    grid_table = {
        g["id"]: g.get("table_id") for g in (snapshot.get("data_grids") or [])
    }
    for form in snapshot.get("forms") or []:
        for att in form.get("attachments") or []:
            table_id = grid_table.get(att.get("data_grid_id"))
            if table_id:
                reachable.add(table_id)

    return reachable


def _snapshot_table_refs(snapshot: dict) -> set[str]:
    """Every table id this app's own artifacts name.

    Forms, grids, reports, saved views and relationships are all `app_id`-scoped
    in `_schema_snapshot`, so this is "what this app is built on" — unlike
    `snapshot["tables"]`, which is every table in the org.
    """
    ids: set[str] = set()
    for kind in ("forms", "data_grids", "reports", "saved_views"):
        for row in snapshot.get(kind) or []:
            if row.get("table_id"):
                ids.add(row["table_id"])
    for rel in snapshot.get("relationships") or []:
        for side in ("from_table_id", "to_table_id"):
            if rel.get(side):
                ids.add(rel[side])
    return ids


async def _app_table_ids(db: AsyncSession, snapshot: dict) -> set[str]:
    """The tables this audit is answerable for.

    `snapshot["tables"]` is every table in the ORG, because tables have no
    owning app. Auditing all of them would hand an app blockers for a sibling
    app's tables and leave `ready` permanently false in any multi-app org. But
    scoping purely to what this app references would drop the commonest finding
    of all — a table that was created and then never built on — because such a
    table is referenced by nothing, including this app.

    So: the tables this app names, plus the tables NO app in the org names.
    The second set is unreachable from everywhere, so attributing it to the app
    currently being built takes nothing away from any other app's audit — it is
    a real blocker wherever it is reported.
    """
    from sqlalchemy import select

    from app.models.data_grid import DataGrid
    from app.models.form import Form
    from app.models.relationship import TableRelationship
    from app.models.report import Report
    from app.models.saved_view import TableSavedView

    org_table_ids = {t["id"] for t in snapshot.get("tables") or []}
    if not org_table_ids:
        return set()

    claimed: set[str] = set()
    for model in (Form, DataGrid, Report, TableSavedView):
        claimed |= set((await db.execute(
            select(model.table_id).where(model.table_id.in_(org_table_ids))
        )).scalars().all())
    for col in (TableRelationship.from_table_id, TableRelationship.to_table_id):
        claimed |= set((await db.execute(
            select(col).where(col.in_(org_table_ids))
        )).scalars().all())

    return _snapshot_table_refs(snapshot) | (org_table_ids - claimed)


def _parent_table_ids(snapshot: dict) -> set[str]:
    """Tables on the ONE side of a 1:N (or 1:1) relationship.

    Direction is not symmetric and getting it backwards inverts the check:
    `one_to_many` / `one_to_one` put the parent on `from_table_id`, while
    `many_to_one` puts it on `to_table_id` — the same convention
    `create_relationship` documents when it decides which side gets the FK.
    """
    parents: set[str] = set()
    for rel in snapshot.get("relationships") or []:
        rel_type = (rel.get("relationship_type") or "").lower()
        if rel_type in ("one_to_many", "one_to_one"):
            parents.add(rel.get("from_table_id"))
        elif rel_type == "many_to_one":
            parents.add(rel.get("to_table_id"))
    parents.discard(None)
    return parents


#: Pike SDK calls whose first argument is the table a custom page works on.
_PIKE_TABLE_CALL_RE = _re_fk.compile(
    r"Pike\.(?:query|queryAll|createRecord|updateRecord|deleteRecord|openRecord)"
    r"\(\s*(['\"`])(.+?)\1"
)


def _custom_page_table_ids(dashboard: Any, tables: list[dict]) -> set[str]:
    """Tables a custom page reads or writes through the Pike SDK.

    A custom page is opaque HTML/JS to the widget walk, so a table shown only
    by one — every table an imported HTML app loads — would otherwise be
    reported unreachable. The SDK takes a table's name or display name.
    """
    content = getattr(dashboard, "custom_content", None) or {}
    code = f"{content.get('html') or ''}\n{content.get('js') or ''}"
    named = {m.group(2).strip().lower() for m in _PIKE_TABLE_CALL_RE.finditer(code)}
    if not named:
        return set()
    return {
        t["id"] for t in tables
        if (t.get("name") or "").lower() in named or (t.get("display_name") or "").lower() in named
    }


#: Widget config keys that hold the id of another page this widget opens.
_PAGE_TARGET_KEYS = ("target_dashboard_id", "drill_page_id", "record_page_id")


def _page_nav_targets(dashboard: Any, page_names: dict[str, str]) -> tuple[set[str], bool]:
    """The pages this page opens, and whether it has a Back button.

    Standard pages are read from their widgets, including the widgets inside a
    `tabs` container's panels. A custom page is opaque HTML/JS, so it is taken
    to open any page whose id, or whose quoted name, appears in its content —
    Pike.navigate() takes either — and to have a Back control if it calls
    Pike.back().
    """
    if getattr(dashboard, "page_kind", "standard") == "custom":
        import json as _json
        blob = _json.dumps(getattr(dashboard, "custom_content", None) or {})
        targets = {
            pid for pid, name in page_names.items()
            if pid in blob or f"'{name}'" in blob or f'\\"{name}\\"' in blob
        }
        return targets, "Pike.back(" in blob

    targets: set[str] = set()
    has_back = False

    def walk(widget: dict) -> None:
        nonlocal has_back
        cfg = widget.get("config") or {}
        if _widget_kind(widget) == "link" and cfg.get("link_type") == "back":
            has_back = True
        for key in _PAGE_TARGET_KEYS:
            pid = str(cfg.get(key) or "").strip()
            if pid:
                targets.add(pid)
        for panel in cfg.get("panels") or []:
            for child in (panel or {}).get("widgets") or []:
                if isinstance(child, dict):
                    walk(child)

    for _row, widget in _iter_widgets(dashboard):
        walk(widget)
    return targets, has_back


def _navigation_findings(dashboards: list[Any], portal: dict) -> list[dict[str, Any]]:
    """Pages a user cannot get to, and button-only pages with no way back.

    Walks the app the way a viewer does: from the portal's navigation (every
    non-hidden page in sidebar / tabs mode, nothing in 'none' mode) and its home
    page, along link buttons, drill-downs and record targets. A page that walk
    never reaches exists only for someone who knows its URL.

    Skipped entirely while a shell page is set: the shell IS the navigation, and
    it may list pages dynamically through Pike.listPages().
    """
    shell_id = str(portal.get("shell_page_id") or "").strip()
    if shell_id or not dashboards:
        return []

    pages = {d.id: d for d in dashboards}
    names = {d.id: d.name for d in dashboards}
    hidden = {d.id for d in dashboards if (d.layout or {}).get("hidden") is True}
    nav_mode = portal.get("nav_mode") or "sidebar"
    in_nav = [d.id for d in dashboards if d.id not in hidden] if nav_mode != "none" else []

    home_id = str(portal.get("home_page_id") or "").strip()
    if home_id not in pages:
        # The portal's own fallback: the first page the nav would list.
        home_id = next((d.id for d in dashboards if d.id not in hidden), "")

    edges: dict[str, set[str]] = {}
    has_back: dict[str, bool] = {}
    for d in dashboards:
        edges[d.id], has_back[d.id] = _page_nav_targets(d, names)

    reached: set[str] = set()
    queue = [pid for pid in [home_id, *in_nav] if pid]
    while queue:
        pid = queue.pop()
        if pid in reached or pid not in pages:
            continue
        reached.add(pid)
        queue.extend(edges.get(pid, ()))

    findings: list[dict[str, Any]] = []
    for d in dashboards:
        if d.id not in reached:
            how = (
                "it is hidden from navigation" if d.id in hidden
                else "the portal has no built-in navigation (nav_mode 'none')"
            )
            findings.append(_finding(
                _BLOCKER, "page_unreachable", "dashboard", d.id, d.name,
                f"No user can get to '{d.name}': {how}, and no button, "
                "drill-down or record link on a reachable page opens it.",
                f"configure_portal(show_pages=['{d.name}']) if it is a main "
                f"screen — the sidebar is the app's menu. If it is a detail "
                f"screen, wire whatever should open it (a grid's record_page, "
                f"a chart's drill_page) rather than a menu button.",
            ))
        elif (
            d.id != home_id and d.id not in in_nav and not has_back[d.id]
        ):
            findings.append(_finding(
                _WARNING, "page_without_back_button", "dashboard", d.id, d.name,
                f"'{d.name}' is reached only through a button, but has no Back "
                "button of its own — on a phone or an installed app with no "
                "browser chrome the breadcrumb is the only way out.",
                (
                    "update_custom_page asking for a Back button that calls Pike.back()."
                    if getattr(d, "page_kind", "standard") == "custom" else
                    f"add_dashboard_widget(dashboard_name='{d.name}', "
                    "widget_type='link', position='top', col_span=4, "
                    "config={'link_type': 'back', 'target_page': "
                    f"'{names.get(home_id, 'Home')}', 'align': 'left', "
                    "'button_variant': 'outline'})."
                ),
            ))
    return findings


async def _child_grid_findings(db: AsyncSession, app_id: str) -> list[dict]:
    from sqlalchemy import select as _select
    from app.models.data_grid import DataGrid
    from app.models.form import Form

    pages_by_table = await _record_pages_by_table(db, app_id)
    page_table: dict[str, str | None] = {}
    out: list[dict] = []
    forms = (await db.execute(_select(Form).where(Form.app_id == app_id))).scalars().all()
    for form in forms:
        atts = [a for a in (form.data_grid_attachments or []) if isinstance(a, dict)]
        for a in atts:
            grid = await db.get(DataGrid, a.get("data_grid_id")) if a.get("data_grid_id") else None
            if grid is None:
                continue
            target = a.get("record_page_id")
            label = a.get("label") or grid.name
            fix = f"update_form_layout(form_name='{form.name}', link_child_grids=true)"
            if target:
                if target not in page_table:
                    page_table[target] = (await _record_page_table_id(db, target))[0]
                if page_table[target] != grid.table_id:
                    out.append(_finding(
                        _WARNING, "child_grid_wrong_target", "form", form.id, form.name,
                        f"'{label}' rows on '{form.name}' open a page that is not a record "
                        f"page for {grid.name} — the clicked row would not show.",
                        fix,
                    ))
                continue
            if grid.table_id in pages_by_table:
                out.append(_finding(
                    _WARNING, "child_grid_no_target", "form", form.id, form.name,
                    f"'{label}' rows on '{form.name}' don't open their record page, so "
                    "users can't drill into a row's own details and lines.",
                    fix,
                ))
            elif await _child_tables_of(db, grid.table_id):
                out.append(_finding(
                    _WARNING, "child_grid_no_record_page", "form", form.id, form.name,
                    f"'{label}' on '{form.name}' has child tables of its own but no record "
                    "page, so its lines can't be reached from here.",
                    f"create_record_page(parent_table=<{grid.name}'s table>, children=[...], "
                    "list_page=false) — it wires these rows to the new page.",
                ))
    return out


@register("ai_builder.audit_app")
async def audit_app(
    *, db: AsyncSession, app_id: str, actor_id: str | None, input_data: dict,
) -> dict[str, Any]:
    """Check the WHOLE app for the things that make a build look unfinished, and
    return a server-verified list of what is still wrong.

    Call this before telling the user the app is done. `ready` is false while any
    blocker stands, and a blocker means a user opening the app will find
    something broken or missing: a table no page shows, a page with no widgets,
    a chart pointing at a column that was renamed out from under it, a workflow
    with no steps or no trigger, a lookup nothing uses.

    Warnings are judgement calls — an inactive workflow, an empty table, no home
    page, no icon, no theme. Mention them; don't silently accept them.

    Takes no input: it always audits the app you are building.

    Returns:
      {
        "ready": bool,                  # no blockers outstanding
        "blockers": int, "warnings": int,
        "findings": [{severity, kind, resource: {type, id, name}, message, fix}],
        "hint": str,                    # only when something was found
      }
    """
    from sqlalchemy import func, or_, select
    from app.models.app import App
    from app.models.data_grid import DataGrid
    from app.models.field import Field
    from app.models.form import FormField
    from app.models.lookup import Lookup
    from app.models.report import Dashboard, Report
    from app.models.workflow import Workflow, WorkflowStep, WorkflowTrigger

    snapshot = await _schema_snapshot(db, app_id)
    findings: list[dict[str, Any]] = []

    app_table_ids = await _app_table_ids(db, snapshot)
    app_tables = [t for t in (snapshot.get("tables") or []) if t["id"] in app_table_ids]
    table_name = {t["id"]: t.get("name") for t in snapshot.get("tables") or []}
    live_columns = {
        t["id"]: {f.get("name") for f in t.get("fields") or []}
        for t in snapshot.get("tables") or []
    }

    # ── Pages ────────────────────────────────────────────────────────────────
    dashboards = (await db.execute(
        select(Dashboard).where(Dashboard.app_id == app_id).order_by(Dashboard.created_at)
    )).scalars().all()

    used_ids: set[str] = set()
    for dash in dashboards:
        used_ids |= _widget_sources(dash)

        # A custom page is hand-written HTML/JS; its content is opaque to this
        # walk, so judging its composition would be guesswork. The tables it
        # calls the SDK with still count as shown.
        if getattr(dash, "page_kind", "standard") == "custom":
            used_ids |= _custom_page_table_ids(dash, snapshot.get("tables") or [])
            continue

        widgets = [w for _row, w in _iter_widgets(dash)]
        kinds = {_widget_kind(w) for w in widgets}
        if not widgets or kinds <= _LAYOUT_ONLY_WIDGETS:
            findings.append(_finding(
                _BLOCKER, "empty_page", "dashboard", dash.id, dash.name,
                f"The page '{dash.name}' shows no data — "
                + ("it has no widgets at all." if not widgets
                   else "every widget on it is layout (text, divider, image)."),
                "add_dashboard_widget with a data_grid, report or form for the "
                "table this page is about.",
            ))
        elif not (kinds & _RECORD_BEARING_WIDGETS) and "link" not in kinds:
            # A page with link buttons is a hub: its tiles are a summary and its
            # buttons are the way to the records, so it is not a dead end.
            findings.append(_finding(
                _WARNING, "page_is_only_tiles", "dashboard", dash.id, dash.name,
                f"The page '{dash.name}' is only summary tiles — there is no "
                "grid, chart, form or list, so a user can read the numbers but "
                "cannot reach the records behind them.",
                "add_dashboard_widget with a data_grid for the table the tiles "
                "are counting, so the numbers have something to drill into.",
            ))

        opener = next(
            (w for row, w in _iter_widgets(dash) if row == 0), None,
        )
        if opener and _widget_kind(opener) == "text":
            heading = str(
                (opener.get("config") or {}).get("text")
                or opener.get("title") or ""
            ).strip().lower()
            if heading and heading == (dash.name or "").strip().lower():
                findings.append(_finding(
                    _WARNING, "redundant_title_widget", "dashboard", dash.id, dash.name,
                    f"The page '{dash.name}' opens with a text widget repeating "
                    "its own name, which the page header already shows.",
                    "remove_dashboard_widget for that text widget — the first "
                    "row should be the page's content.",
                ))

    # ── Tables ───────────────────────────────────────────────────────────────
    reachable = _reachable_table_ids(snapshot, used_ids)
    for table_id in sorted(app_table_ids - reachable):
        findings.append(_finding(
            _BLOCKER, "table_unreachable", "table", table_id, table_name.get(table_id),
            f"Nothing in this app shows '{table_name.get(table_id)}' — no page "
            "has a widget for it, and it is not a tab on any record page, so "
            "the data is unreachable from the UI.",
            "create_data_grid for it and add_dashboard_widget to put the grid "
            "on a page — or attach_data_grid_to_form if it belongs as a tab on "
            "a parent's record page.",
        ))

    record_page_tables = {
        f.get("table_id") for f in (snapshot.get("forms") or []) if f.get("attachments")
    }
    for table_id in sorted(_parent_table_ids(snapshot) & app_table_ids):
        if table_id not in record_page_tables:
            findings.append(_finding(
                _BLOCKER, "parent_without_record_page", "table", table_id,
                table_name.get(table_id),
                f"'{table_name.get(table_id)}' has child records but no record "
                "page, so its children can only be seen as a separate flat "
                "screen with no link back to the parent they belong to.",
                "create_record_page for this table so its children render as "
                "tabs on the parent record.",
            ))

    # ── Reports ──────────────────────────────────────────────────────────────
    reports = (await db.execute(
        select(Report).where(Report.app_id == app_id).order_by(Report.created_at)
    )).scalars().all()
    for report in reports:
        rtype = (report.report_type or "").lower()
        required = _REPORT_REQUIRED_COLUMNS.get(rtype, ())
        optional = _REPORT_OPTIONAL_COLUMNS.get(rtype, ())
        if not (required or optional):
            continue

        kind = _REPORT_FINDING_KIND.get(rtype, "report_binding_broken")
        config = report.config or {}

        if report.table_id and report.table_id not in table_name:
            findings.append(_finding(
                _BLOCKER, "report_source_missing", "report", report.id, report.name,
                f"'{report.name}' reads a table that no longer exists.",
                "delete_report, or update_report to point it at a live table.",
            ))
            continue

        columns = live_columns.get(report.table_id or "", set())
        for key in required:
            value = str(config.get(key) or "").strip()
            if not value:
                findings.append(_finding(
                    _BLOCKER, kind, "report", report.id, report.name,
                    f"'{report.name}' is a {rtype} with no `{key}`, so it "
                    "renders blank.",
                    f"update_report to set config.{key} to a column on "
                    f"'{table_name.get(report.table_id)}'.",
                ))
            elif value not in columns:
                findings.append(_finding(
                    _BLOCKER, kind, "report", report.id, report.name,
                    f"'{report.name}' groups by `{key}='{value}'`, which is no "
                    f"longer a column on '{table_name.get(report.table_id)}' — "
                    "it was renamed or deleted after the report was built.",
                    f"update_report to point config.{key} at a live column.",
                ))
        for key in optional:
            value = str(config.get(key) or "").strip()
            if value and value not in columns:
                findings.append(_finding(
                    _BLOCKER, kind, "report", report.id, report.name,
                    f"'{report.name}' names `{key}='{value}'`, which is no "
                    f"longer a column on '{table_name.get(report.table_id)}'.",
                    f"update_report to point config.{key} at a live column, or "
                    "clear it.",
                ))

    # ── Record pages' child grids ────────────────────────────────────────────
    # A child grid's rows open where its attachment says (Form Builder ›
    # Related Grids › "Rows open on"). Unset or pointing at the wrong page, a
    # line that has lines of its own cannot be drilled into.
    findings.extend(await _child_grid_findings(db, app_id))

    # ── Lookups ──────────────────────────────────────────────────────────────
    #
    # A lookup-typed Field keeps its lookup id in `formula` (the column is
    # reused per field type); a form field keeps it in `lookup_id`. A lookup
    # reachable from neither is a picklist no one can ever pick from.
    bound: set[str] = set()
    bound |= {
        str(v) for v in (await db.execute(
            select(Field.formula).where(
                Field.table_id.in_(app_table_ids or [""]),
                func.lower(Field.field_type) == "lookup",
                Field.formula.is_not(None),
            )
        )).scalars().all() if v
    }
    form_ids = [f["id"] for f in (snapshot.get("forms") or [])]
    if form_ids:
        bound |= {
            str(v) for v in (await db.execute(
                select(FormField.lookup_id).where(
                    FormField.form_id.in_(form_ids), FormField.lookup_id.is_not(None),
                )
            )).scalars().all() if v
        }
    # And a grid column override can turn a plain text column into a picklist
    # without the table field knowing anything about it — `column_overrides` is
    # keyed by column name, so the lookup id is one level down.
    for overrides in (await db.execute(
        select(DataGrid.column_overrides).where(DataGrid.app_id == app_id)
    )).scalars().all():
        for override in (overrides or {}).values():
            if isinstance(override, dict) and override.get("lookup_id"):
                bound.add(str(override["lookup_id"]))

    # `snapshot["lookups"]` carries no `description`, and widening it would put
    # a sentinel string in front of the model on every turn — so the rows are
    # re-read here instead, purely to drop the system one.
    for lookup in (await db.execute(
        select(Lookup).where(
            Lookup.app_id == app_id,
            or_(
                Lookup.description.is_(None),
                Lookup.description != _SYSTEM_LOOKUP_DESCRIPTION,
            ),
        ).order_by(Lookup.created_at)
    )).scalars().all():
        if lookup.id not in bound:
            findings.append(_finding(
                _BLOCKER, "lookup_unbound", "lookup", lookup.id, lookup.name,
                f"The lookup '{lookup.name}' is not used by any field, form or "
                "grid column, so its options never appear anywhere in the app.",
                "add_field (or update_field) with field_type='lookup' pointing "
                "at this lookup, on the table whose column it describes.",
            ))

    # ── Workflows ────────────────────────────────────────────────────────────
    workflows = (await db.execute(
        select(Workflow).where(Workflow.app_id == app_id).order_by(Workflow.created_at)
    )).scalars().all()
    workflow_ids = [w.id for w in workflows]
    step_counts: dict[str, int] = {}
    triggered: set[str] = set()
    if workflow_ids:
        step_counts = {
            wid: count for wid, count in (await db.execute(
                select(WorkflowStep.workflow_id, func.count(WorkflowStep.id))
                .where(WorkflowStep.workflow_id.in_(workflow_ids))
                .group_by(WorkflowStep.workflow_id)
            )).all()
        }
        triggered = {
            wid for wid in (await db.execute(
                select(WorkflowTrigger.workflow_id)
                .where(WorkflowTrigger.workflow_id.in_(workflow_ids))
            )).scalars().all()
        }
    for wf in workflows:
        if not step_counts.get(wf.id):
            findings.append(_finding(
                _BLOCKER, "workflow_without_steps", "workflow", wf.id, wf.name,
                f"The workflow '{wf.name}' has no steps — it can fire, and then "
                "do nothing.",
                "add_workflow_step to give it the actions it was created for, "
                "or delete_workflow if it is not needed.",
            ))
        if wf.id not in triggered:
            findings.append(_finding(
                _BLOCKER, "workflow_without_trigger", "workflow", wf.id, wf.name,
                f"The workflow '{wf.name}' has no trigger row. Record dispatch "
                "and the scheduler read only `workflow_triggers`, so it will "
                "never run however it looks in the builder.",
                "create a trigger for it (record_created / record_updated / "
                "scheduled) so something can start it.",
            ))
        elif not wf.is_active:
            findings.append(_finding(
                _WARNING, "workflow_inactive", "workflow", wf.id, wf.name,
                f"The workflow '{wf.name}' is built but switched off, so it "
                "will not run until someone enables it.",
                "enable_workflow if it should be live on day one.",
            ))

    # ── The app itself ───────────────────────────────────────────────────────
    app = (await db.execute(select(App).where(App.id == app_id))).scalar_one_or_none()
    portal = ((app.config or {}).get("portal") or {}) if app else {}

    if app and not (app.icon or "").strip():
        findings.append(_finding(
            _WARNING, "default_app_icon", "app", app_id, app.name,
            "The app has no icon, so it shows a generic placeholder everywhere "
            "it is listed.",
            "update_app_icon with a lucide icon name that suits the domain.",
        ))
    if not str(portal.get("home_page_id") or "").strip() and dashboards:
        findings.append(_finding(
            _WARNING, "no_home_page", "app", app_id, app.name if app else None,
            "The published portal has no home page, so it opens on whichever "
            "page happens to sort first — and that moves when pages are "
            "renamed or reordered.",
            "configure_portal with home_page set to the page this app should "
            "open on.",
        ))
    if not str(portal.get("theme") or "").strip():
        findings.append(_finding(
            _WARNING, "no_app_theme", "app", app_id, app.name if app else None,
            "The app has no theme, so it renders in whatever the viewer last "
            "picked for some other app rather than a look of its own.",
            "configure_portal with a theme that suits the domain.",
        ))

    findings.extend(_navigation_findings(dashboards, portal))

    for table in app_tables:
        # A sample, not one row: formula errors show up per row, and this is
        # where a computed column that reads `#ERROR` everywhere is caught.
        _rows, total = await RecordService(db, acting_app_id=app_id).list_records(
            table["id"], offset=0, limit=50
        )
        findings.extend(await _formula_findings(db, app_id, table, _rows))
        if not total:
            findings.append(_finding(
                _WARNING, "table_has_no_rows", "table", table["id"], table.get("name"),
                f"'{table.get('name')}' is empty, so every page built on it "
                "opens blank — which reads as broken rather than new.",
                "insert_records with a handful of realistic rows so the app "
                "demonstrates itself.",
            ))

    # Blockers first, then by resource type, so a long list reads as a checklist.
    order = {_BLOCKER: 0, _WARNING: 1}
    findings.sort(key=lambda f: (order[f["severity"]], f["resource"]["type"], f["kind"]))

    blockers = sum(1 for f in findings if f["severity"] == _BLOCKER)
    warnings = len(findings) - blockers
    result: dict[str, Any] = {
        "ready": blockers == 0,
        "blockers": blockers,
        "warnings": warnings,
        "findings": findings,
    }
    if findings:
        result["hint"] = (
            f"{blockers} blocker(s) and {warnings} warning(s). "
            + ("Fix every blocker and call audit_app again before telling the "
               "user the app is complete. " if blockers else "No blockers. ")
            + "Warnings are judgement calls — fix the ones that apply and tell "
            "the user about any you deliberately leave."
        )
    return result


# ── Bulk handler registration ────────────────────────────────────────────────
#
# The handlers below (data grids, rules, forms/fields, record queries,
# roles/permissions, publishing/versions, dashboards, and the full workflow tool
# set) were added without the inline `@register(...)` decorator the older
# handlers use. They were seeded in builder_tool_seeds.SYSTEM_TOOLS — so the App
# Builder advertised them to Claude — but never wired into the dispatch registry,
# so invoking one raised SYSTEM_TOOL_NOT_REGISTERED. Every tool name follows the
# `ai_builder.<function_name>` convention, so we register them here keyed on
# `__name__`, which keeps the registry in lock-step with the seeds (enforced by
# test_seed_count_matches_registry).
for _handler in (
    # Data grids
    create_data_grid, update_data_grid, attach_data_grid_to_form,
    # Record pages (master-detail)
    create_record_page,
    # Rules
    create_rule, create_view, bind_rule, unbind_rule, update_rule, delete_rule,
    # Records
    link_records,
    # Forms / fields
    add_form_field, update_form_field, delete_form,
    # Records
    query_records, delete_records,
    # Roles / permissions
    create_custom_role, set_field_permission, set_row_security_filter, set_role_access,
    # Reports / dashboards
    delete_report, delete_dashboard, update_dashboard_layout,
    # Publishing / versions
    publish_app, list_app_versions, revert_app_version,
    # Workflows
    enable_workflow, disable_workflow, delete_workflow,
    add_workflow_step, update_workflow_step, delete_workflow_step,
    test_workflow_step, update_workflow_python_code,
    delete_workflow_trigger, inspect_workflow,
    get_workflow_run, list_workflow_runs,
):
    register(f"ai_builder.{_handler.__name__}")(_handler)
