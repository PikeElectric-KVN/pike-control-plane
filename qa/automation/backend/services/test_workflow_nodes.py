"""PITAI-263 — Unit/integration tests: Workflows and all the nodes in the workflows.

Real-tester pass over the workflow engine and every node type, driving the
actual engine + handlers against PostgreSQL (no mocks except for the two
HTTP-egress nodes, where httpx is monkeypatched so we exercise request
construction / response handling without a live external endpoint).

Coverage map
------------
  • Template engine        — app.workflow.template.render / render_or_none / render_value
  • Condition engine       — _eval_condition (all ops), _norm_eq, _strip_quoted, _resolve_field_value
  • Secret resolution      — _resolve_secrets ({{secret:name}} replacement)
  • Engine graph traversal — linear run, trigger skip, end node, cycle detection,
                             pre-graph fallback, run/step-run persistence, status compute
  • Flow-control nodes     — if_else, switch, loop, parallel
  • Action nodes (12)      — python, if_condition, create/update/delete_record,
                             notification, approval, send_email, webhook, rest_api,
                             agent, tool
  • Trigger fire           — fire() workflow matching + watch_fields gating
  • Approval resume        — pause → resume_after_approval (approved / rejected)
  • WorkflowService CRUD   — create / get / update / toggle / delete / list / save_graph

Runs on the rollback-only db_session; a cleanup fixture drops leaked per-app
schemas after each test. The engine commits its own WorkflowRun rows (mirrors
production), so this file is designed to pass when run on its own — see the
project test README for the per-file run command.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.encryption import encrypt_secret
from app.models.app_membership import AppMembership
from app.models.notification import Notification
from app.models.org import Org
from app.models.tool import Tool
from app.models.user import User
from app.models.workflow import Workflow, WorkflowRun, WorkflowStep
from app.models.workflow_approval import WorkflowApproval
from app.models.workflow_secret import WorkflowSecret
from app.models.workflow_step_run import WorkflowStepRun
from app.schemas.app import AppCreate
from app.schemas.field import FieldCreate
from app.schemas.table import TableCreate
from app.schemas.workflow import WorkflowCreate, WorkflowNodeIn, WorkflowUpdate
from app.services.app_service import AppService
from app.services.field_service import FieldService
from app.services.table_service import TableService
from app.services.workflow_service import WorkflowService
from app.workflow.engine import (
    _eval_condition,
    _norm_eq,
    _resolve_field_value,
    _resolve_secrets,
    _strip_quoted,
    fire,
    resume_after_approval,
    run_workflow_by_id,
)
from app.workflow.template import render, render_or_none, render_value
from app.workflow.actions.agent_action import agent_action
from app.workflow.actions.email_action import send_email
from app.workflow.actions.if_condition_action import if_condition_action
from app.workflow.actions.notification_action import notification_action
from app.workflow.actions.python_action import python_action
from app.workflow.actions.record_action import create_record, delete_record, update_record
from app.workflow.actions.rest_api_action import rest_api_action
from app.workflow.actions.tool_action import tool_action
from app.workflow.actions.webhook_action import webhook_action

from ..planes import data_for_app, shard_for_app


# ── Cleanup: drop per-app schemas leaked by services that commit DDL ──────────
@pytest_asyncio.fixture(autouse=True)
async def _drop_leaked_tenant_schemas():
    yield
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            rows = await conn.execute(
                text("SELECT schema_name FROM information_schema.schemata WHERE schema_name ~ '^(app|org)_'")
            )
            for (name,) in rows.fetchall():
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))
    finally:
        await engine.dispose()


# ── Builders ──────────────────────────────────────────────────────────────────
async def _make_app(db: AsyncSession):
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"WF Org {uid}", slug=f"wf-org-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"wf-{uid}@example.com", hashed_password="x", full_name="WF User")
    db.add(org)
    db.add(user)
    await db.flush()
    app = await AppService(db).create_app(org.id, AppCreate(name=f"WF App {uid}"), creator_user_id=user.id)
    return app, org.id, user.id


async def _make_typed_table(db, app, org_id, user_id, name="Orders"):
    """Provision a real physical table with mixed-type columns."""
    table = await TableService(db).create_table(app.id, org_id, TableCreate(name=name), actor_id=user_id)
    fs = FieldService(db)
    await fs.create_field(table.id, FieldCreate(name="price", label="Price", field_type="number"), actor_id=user_id)
    await fs.create_field(table.id, FieldCreate(name="paid", label="Paid", field_type="boolean"), actor_id=user_id)
    await fs.create_field(table.id, FieldCreate(name="notes", label="Notes", field_type="text"), actor_id=user_id)
    await db.flush()
    return table


async def _make_workflow(db, app_id, *, table_id=None, trigger_type="manual",
                         is_active=True, trigger_config=None, name=None):
    wf = Workflow(
        id=str(uuid.uuid4()), app_id=app_id, name=name or f"WF {uuid.uuid4().hex[:6]}",
        table_id=table_id, trigger_type=trigger_type, is_active=is_active,
        trigger_config=trigger_config or {},
    )
    db.add(wf)
    await db.flush()
    return wf


def _step(wf_id, *, node_type, action_type=None, action_config=None, next_step_id=None,
          branches=None, loop_config=None, label=None, step_id=None) -> WorkflowStep:
    return WorkflowStep(
        id=step_id or str(uuid.uuid4()), workflow_id=wf_id, node_type=node_type,
        action_type=action_type, action_config=action_config or {}, next_step_id=next_step_id,
        branches=branches, loop_config=loop_config, label=label,
    )


async def _run_data(db, wf_id):
    """The session holding `wf_id`'s run history.

    `workflow_runs` and `workflow_step_runs` are Tier B — on the shard of the
    org that owns the workflow's app — so a control session does not have them
    at all. Keyed on the WORKFLOW rather than the run for the same reason the
    engine is: the run row is on the shard, so it cannot be used to find which
    shard it is on.
    """
    from app.db.routing import data_db_for_workflow

    return await data_db_for_workflow(db, wf_id)


async def _get_run(db, wf_id) -> WorkflowRun:
    data = await _run_data(db, wf_id)
    return (await data.execute(select(WorkflowRun).where(WorkflowRun.workflow_id == wf_id))).scalar_one()


async def _runs(db, wf_id) -> list[WorkflowRun]:
    """Every run of `wf_id` — for the assertions that expect none.

    "No run" is the claim these tests make, and it is the claim a control
    session would confirm for the wrong reason, so the question has to be put
    to the shard that would hold the row if it existed.
    """
    data = await _run_data(db, wf_id)
    rows = await data.execute(select(WorkflowRun).where(WorkflowRun.workflow_id == wf_id))
    return list(rows.scalars().all())


async def _step_runs(db, run: WorkflowRun) -> list[WorkflowStepRun]:
    """Takes the run, not its id — the run is what names the workflow, and the
    workflow is what names the shard."""
    data = await _run_data(db, run.workflow_id)
    rows = await data.execute(
        select(WorkflowStepRun).where(WorkflowStepRun.run_id == run.id).order_by(WorkflowStepRun.step_order)
    )
    return list(rows.scalars().all())


# ════════════════════════════════════════════════════════════════════════════
# Template engine
# ════════════════════════════════════════════════════════════════════════════
class TestTemplateEngine:
    def test_trigger_and_record_aliases_resolve_from_record(self):
        rec = {"name": "Acme", "amount": 42}
        assert render("{{trigger.name}}", rec, {}) == "Acme"
        assert render("{{record.name}}", rec, {}) == "Acme"
        assert render("{{ trigger.amount }}", rec, {}) == "42"

    def test_context_scope_resolves_from_context(self):
        assert render("{{context.flag}}", {}, {"flag": "on"}) == "on"

    def test_bare_key_prefers_record_then_context(self):
        assert render("{{status}}", {"status": "open"}, {"status": "ctx"}) == "open"
        assert render("{{status}}", {}, {"status": "ctx"}) == "ctx"

    def test_nested_dotted_traversal(self):
        assert render("{{record.customer.city}}", {"customer": {"city": "NYC"}}, {}) == "NYC"

    def test_unresolved_token_passes_through_literally(self):
        assert render("{{trigger.missing}}", {}, {}) == "{{trigger.missing}}"

    def test_render_or_none_returns_none_on_any_unresolved(self):
        assert render_or_none("{{trigger.x}}", {}, {}) is None
        assert render_or_none("Hello {{trigger.name}}", {"name": "A"}, {}) == "Hello A"
        # partial failure → None (a half-rendered value is worse than NULL)
        assert render_or_none("{{trigger.a}}-{{trigger.b}}", {"a": "1"}, {}) is None

    def test_render_value_recurses_dicts_and_lists(self):
        out = render_value(
            {"u": "{{trigger.name}}", "tags": ["{{context.t}}", "lit"]},
            {"name": "Acme"}, {"t": "vip"},
        )
        assert out == {"u": "Acme", "tags": ["vip", "lit"]}


# ════════════════════════════════════════════════════════════════════════════
# Condition engine
# ════════════════════════════════════════════════════════════════════════════
class TestConditionEngine:
    @pytest.mark.parametrize("op,value,actual,expected", [
        ("eq", "open", "open", True),
        ("eq", "open", "closed", False),
        ("ne", "open", "closed", True),
        ("gt", "10", "11", True),
        ("gt", "10", "9", False),
        ("lt", "10", "9", True),
        ("gte", "10", "10", True),
        ("lte", "10", "10", True),
        ("contains", "ash", "ashland", True),
        ("not_contains", "xyz", "ashland", True),
        ("is_empty", "", "", True),
        ("not_empty", "", "value", True),
    ])
    def test_operators(self, op, value, actual, expected):
        cond = {"field": "f", "op": op, "value": value}
        assert _eval_condition(cond, {"f": actual}, {}) is expected

    def test_bool_normalisation_matches_typed_true(self):
        # record stores a real bool True; the condition editor emits "true"
        assert _eval_condition({"field": "paid", "op": "eq", "value": "true"}, {"paid": True}, {}) is True

    def test_quoted_literal_is_forgiven(self):
        assert _strip_quoted('"open"') == "open"
        assert _eval_condition({"field": "s", "op": "eq", "value": '"open"'}, {"s": "open"}, {}) is True

    def test_norm_eq_none_is_empty_string(self):
        assert _norm_eq(None) == ""

    def test_resolve_field_value_supports_all_token_forms(self):
        rec, ctx = {"status": "open"}, {"flag": "on"}
        assert _resolve_field_value("status", rec, ctx) == "open"
        assert _resolve_field_value("trigger.status", rec, ctx) == "open"
        assert _resolve_field_value("{{ context.flag }}", rec, ctx) == "on"

    def test_unknown_operator_is_false(self):
        assert _eval_condition({"field": "f", "op": "regex", "value": ".*"}, {"f": "x"}, {}) is False


# ════════════════════════════════════════════════════════════════════════════
# Secret resolution
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestSecretResolution:
    async def test_secret_reference_is_decrypted_and_replaced(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        db_session.add(WorkflowSecret(
            id=str(uuid.uuid4()), app_id=app.id, name="API_KEY",
            encrypted_value=encrypt_secret("super-secret-value"),
        ))
        await db_session.flush()
        resolved = await _resolve_secrets(
            {"auth_value": "{{secret:API_KEY}}", "url": "https://x"}, app.id, db_session
        )
        assert resolved["auth_value"] == "super-secret-value"
        assert resolved["url"] == "https://x"

    async def test_missing_secret_is_left_intact(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        resolved = await _resolve_secrets({"auth_value": "{{secret:NOPE}}"}, app.id, db_session)
        assert resolved["auth_value"] == "{{secret:NOPE}}"

    async def test_nested_secret_refs_resolved(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        db_session.add(WorkflowSecret(
            id=str(uuid.uuid4()), app_id=app.id, name="TOK", encrypted_value=encrypt_secret("abc"),
        ))
        await db_session.flush()
        resolved = await _resolve_secrets(
            {"headers": {"Authorization": "{{secret:TOK}}"}, "list": ["{{secret:TOK}}"]}, app.id, db_session
        )
        assert resolved["headers"]["Authorization"] == "abc"
        assert resolved["list"] == ["abc"]


# ════════════════════════════════════════════════════════════════════════════
# Engine — graph traversal
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestEngineGraphTraversal:
    async def test_linear_trigger_action_end(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        end = _step(wf.id, node_type="end")
        act = _step(wf.id, node_type="action", action_type="python",
                    action_config={"code": "context['ran'] = 'yes'"}, next_step_id=end.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act, end])
        await db_session.flush()

        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        assert result["steps_succeeded"] == 1
        # trigger + end are not counted as executed step-runs
        assert result["steps_total"] == 1

    async def test_run_and_step_run_rows_persisted(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        act = _step(wf.id, node_type="action", action_type="python",
                    action_config={"code": "print('hi')"})
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act])
        await db_session.flush()

        await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        run = await _get_run(db_session, wf.id)
        assert run.status == "success"
        srs = await _step_runs(db_session, run)
        assert len(srs) == 1
        assert srs[0].action_type == "python"
        assert srs[0].status == "success"

    async def test_trigger_node_is_skipped_silently(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        act = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"})
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        # only the action produced a step-run, never the trigger
        assert result["steps_total"] == 1

    async def test_cycle_detection_halts(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"})
        b = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"},
                  next_step_id=a.id)
        a.next_step_id = b.id  # a → b → a (cycle)
        trig = _step(wf.id, node_type="trigger", next_step_id=a.id)
        db_session.add_all([trig, a, b])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        # a and b each run once, then the revisit to a is detected and stops
        assert result["steps_succeeded"] == 2

    async def test_pre_graph_fallback_wires_single_action(self, db_session: AsyncSession):
        """A workflow with no trigger node and no next_step_id links is wired
        sequentially by the engine fallback so the action still runs."""
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        act = _step(wf.id, node_type="action", action_type="python",
                    action_config={"code": "context['fallback'] = 1"})
        db_session.add(act)
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        assert result["steps_succeeded"] == 1

    async def test_missing_workflow_returns_failed(self, db_session: AsyncSession):
        result = await run_workflow_by_id(db_session, workflow_id="does-not-exist", record={})
        assert result["status"] == "failed"
        assert "not found" in result["error"].lower()

    async def test_failing_action_halts_pipeline_and_marks_status(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        after = _step(wf.id, node_type="action", action_type="python",
                      action_config={"code": "context['after'] = 1"})
        boom = _step(wf.id, node_type="action", action_type="python",
                     action_config={"code": "raise RuntimeError('boom')"}, next_step_id=after.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=boom.id)
        db_session.add_all([trig, boom, after])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        # nothing succeeded before the failure → failed (not partial); downstream skipped
        assert result["status"] == "failed"
        assert "boom" in result["error"]
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert [s.status for s in srs] == ["failed"]


# ════════════════════════════════════════════════════════════════════════════
# Flow-control nodes
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestFlowControlNodes:
    async def _two_branch_targets(self, db, wf_id):
        a = _step(wf_id, node_type="action", action_type="python", action_config={"code": "context['took']='A'"})
        b = _step(wf_id, node_type="action", action_type="python", action_config={"code": "context['took']='B'"})
        return a, b

    async def test_if_else_takes_matching_branch(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a, b = await self._two_branch_targets(db_session, wf.id)
        ifelse = _step(
            wf.id, node_type="if_else",
            branches=[{"condition": {"field": "status", "op": "eq", "value": "open"}, "next_step_id": a.id}],
            next_step_id=b.id,  # else
        )
        trig = _step(wf.id, node_type="trigger", next_step_id=ifelse.id)
        db_session.add_all([trig, ifelse, a, b])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={"status": "open"})
        run = await _get_run(db_session, wf.id)
        actions = [s.action_type for s in await _step_runs(db_session, run)]
        assert "if_else" in actions and "python" in actions
        assert run.steps_succeeded == 2  # if_else marker + branch A

    async def test_if_else_falls_through_to_else(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a, b = await self._two_branch_targets(db_session, wf.id)
        ifelse = _step(
            wf.id, node_type="if_else",
            branches=[{"condition": {"field": "status", "op": "eq", "value": "open"}, "next_step_id": a.id}],
            next_step_id=b.id,
        )
        trig = _step(wf.id, node_type="trigger", next_step_id=ifelse.id)
        db_session.add_all([trig, ifelse, a, b])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={"status": "closed"})
        assert result["status"] == "success"
        # both the else (b) and if_else marker ran; a did not
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert any("Branch taken: else" in (s.logs or "") for s in srs)

    async def test_switch_matches_value_and_default(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a, b = await self._two_branch_targets(db_session, wf.id)
        sw = _step(
            wf.id, node_type="switch", action_config={"switch_field": "kind"},
            branches=[{"value": "gold", "next_step_id": a.id}],
            next_step_id=b.id,  # default
        )
        trig = _step(wf.id, node_type="trigger", next_step_id=sw.id)
        db_session.add_all([trig, sw, a, b])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={"kind": "gold"})
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert any("branch: gold" in (s.logs or "") for s in srs)

    async def test_switch_matches_ui_style_condition_value(self, db_session: AsyncSession):
        """The workflow-builder UI stores a case's match value at
        branch.condition.value (the if_else shape), not top-level branch.value.
        Regression: UI-built Switch nodes used to fall through to default on
        every record because the engine only read branch.value."""
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a, b = await self._two_branch_targets(db_session, wf.id)
        sw = _step(
            wf.id, node_type="switch", action_config={"switch_field": "status"},
            branches=[
                {"label": "Pending",
                 "condition": {"field": "status", "op": "eq", "value": "pending"},
                 "next_step_id": a.id},
                {"label": "Redraft",
                 "condition": {"field": "status", "op": "eq", "value": "redraft"},
                 "next_step_id": a.id},
            ],
            next_step_id=b.id,  # default
        )
        trig = _step(wf.id, node_type="trigger", next_step_id=sw.id)
        db_session.add_all([trig, sw, a, b])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={"status": "pending"})
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert any("branch: pending" in (s.logs or "") for s in srs)
        # A label-only branch (no value in either shape) must never match.
        took = [s for s in srs if s.step_id == a.id]
        assert len(took) == 1

    async def test_loop_runs_body_once_per_item(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        body = _step(wf.id, node_type="action", action_type="python",
                     action_config={"code": "print(context.get('n'))"})
        loop = _step(wf.id, node_type="loop",
                     loop_config={"items_field": "nums", "item_var": "n", "body_step_id": body.id})
        trig = _step(wf.id, node_type="trigger", next_step_id=loop.id)
        db_session.add_all([trig, loop, body])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={"nums": [1, 2, 3]})
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        body_runs = [s for s in srs if s.step_id == body.id]
        assert len(body_runs) == 3  # body executed once per item

    async def _loop_over(self, db_session, items_field: str, *, record=None, prior_code: str | None = None):
        """Run trigger → [python that seeds context] → loop(items_field) → body
        and return (body run count, loop step log)."""
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        body = _step(wf.id, node_type="action", action_type="python",
                     action_config={"code": "print(context.get('it'))"})
        loop = _step(wf.id, node_type="loop",
                     loop_config={"items_field": items_field, "item_var": "it", "body_step_id": body.id})
        first = loop
        if prior_code:
            first = _step(wf.id, node_type="action", action_type="python",
                          action_config={"code": prior_code}, next_step_id=loop.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=first.id)
        db_session.add_all([s for s in (trig, first, loop, body) if s is not None])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record=record or {})
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        loop_log = next(s.logs for s in srs if s.step_id == loop.id)
        return len([s for s in srs if s.step_id == body.id]), loop_log

    async def test_loop_accepts_the_template_form_the_builder_writes(self, db_session: AsyncSession):
        """The App Builder is told to write `{{context.x}}`; the loop used to
        look that exact string up as a key and iterate nothing."""
        n, _ = await self._loop_over(db_session, "{{context.invoices}}",
                                     prior_code="context['invoices'] = [{'n': 1}, {'n': 2}]")
        assert n == 2

    async def test_loop_reaches_a_list_inside_a_tool_result(self, db_session: AsyncSession):
        """A Tool node stores its whole return value under result_key — the list
        is one level down, e.g. context['pending']['invoices']."""
        n, _ = await self._loop_over(
            db_session, "pending.invoices",
            prior_code="context['pending'] = {'ok': True, 'count': 1, 'invoices': [{'invoice_number_fw': '4370492'}]}",
        )
        assert n == 1

    async def test_loop_parses_a_list_held_as_json_text(self, db_session: AsyncSession):
        n, _ = await self._loop_over(db_session, "invoices",
                                     prior_code="context['invoices'] = '[1, 2, 3]'")
        assert n == 3

    async def test_a_record_list_still_wins_for_a_bare_key(self, db_session: AsyncSession):
        n, _ = await self._loop_over(db_session, "nums", record={"nums": [1, 2]})
        assert n == 2

    async def test_zero_items_says_what_the_path_resolved_to(self, db_session: AsyncSession):
        """'0 item(s)' alone gave the builder nothing to go on — five wrong
        guesses in a row. The log now names what it found instead."""
        n, log = await self._loop_over(db_session, "pending",
                                       prior_code="context['pending'] = {'ok': True, 'invoices': []}")
        assert n == 0
        assert "resolved to an object with keys: ok, invoices" in log

    async def test_parallel_runs_all_branches(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a = _step(wf.id, node_type="action", action_type="python", action_config={"code": "print('a')"})
        b = _step(wf.id, node_type="action", action_type="python", action_config={"code": "print('b')"})
        par = _step(wf.id, node_type="parallel",
                    branches=[{"next_step_id": a.id}, {"next_step_id": b.id}])
        trig = _step(wf.id, node_type="trigger", next_step_id=par.id)
        db_session.add_all([trig, par, a, b])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert any(s.action_type == "parallel" for s in srs)
        assert len([s for s in srs if s.action_type == "python"]) == 2

    async def test_parallel_db_branches_use_separate_sessions(self, db_session: AsyncSession):
        """Regression: branches sharing one AsyncSession crashed with
        "concurrent operations are not permitted" as soon as two branches hit
        the DB at once. create_record awaits the session several times per
        call, so two branches overlap near-certainly without the fix."""
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        wf = await _make_workflow(db_session, app.id)
        a = _step(wf.id, node_type="action", action_type="create_record",
                  action_config={"table_id": table.id, "fields": {"notes": "a"}})
        b = _step(wf.id, node_type="action", action_type="create_record",
                  action_config={"table_id": table.id, "fields": {"notes": "b"}})
        par = _step(wf.id, node_type="parallel",
                    branches=[{"next_step_id": a.id}, {"next_step_id": b.id}])
        trig = _step(wf.id, node_type="trigger", next_step_id=par.id)
        db_session.add_all([trig, par, a, b])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        assert result["error"] is None
        # The branches each committed on their OWN session, to the org's
        # shard — the physical table is not on this test's control session at
        # all, and the rows are only visible to a session opened after them.
        async with shard_for_app(app.id) as fresh:
            rows = (await fresh.execute(
                text(f'SELECT notes FROM {table.physical_table_name} ORDER BY notes')
            )).scalars().all()
        assert list(rows) == ["a", "b"]

    async def test_parallel_branch_contexts_merge_after_join(self, db_session: AsyncSession):
        """Branch context changes merge back at the join (later branch wins on
        conflict); underscore keys stay branch-scoped."""
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a = _step(wf.id, node_type="action", action_type="python", action_config={
            "code": "context['out_a'] = 'A'; context['shared'] = 'a'; context['_branch_secret'] = 1"})
        b = _step(wf.id, node_type="action", action_type="python", action_config={
            "code": "context['out_b'] = 'B'; context['shared'] = 'b'"})
        after = _step(wf.id, node_type="action", action_type="python", action_config={
            "code": ("context['after'] = context.get('out_a', '') + context.get('out_b', '')\n"
                     "context['saw_underscore'] = '_branch_secret' in context")})
        par = _step(wf.id, node_type="parallel",
                    branches=[{"next_step_id": a.id}, {"next_step_id": b.id}],
                    next_step_id=after.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=par.id)
        db_session.add_all([trig, par, a, b, after])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        outputs = result["outputs"]
        assert outputs["out_a"] == "A"
        assert outputs["out_b"] == "B"
        assert outputs["after"] == "AB"      # merged values visible post-join
        assert outputs["shared"] == "b"      # later branch wins on conflict
        assert outputs["saw_underscore"] is False

    async def test_parallel_branch_flush_only_work_survives_commit(self, db_session: AsyncSession):
        """Handlers that only add/flush (notification, approval) relied on the
        session owner's commit; a per-branch session must commit before it
        closes — including when the branch pauses — or their rows vanish."""
        uid = uuid.uuid4().hex[:8]
        app, _, user_id = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        a = _step(wf.id, node_type="action", action_type="send_notification",
                  action_config={"title": f"pn-{uid}", "recipient_type": "specific_user",
                                 "recipient_user_id": user_id})
        b = _step(wf.id, node_type="action", action_type="approval",
                  action_config={"title": f"pa-{uid}", "approver_user_id": user_id})
        par = _step(wf.id, node_type="parallel",
                    branches=[{"next_step_id": a.id}, {"next_step_id": b.id}])
        trig = _step(wf.id, node_type="trigger", next_step_id=par.id)
        db_session.add_all([trig, par, a, b])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "pending_approval"
        try:
            # Branch sessions committed → rows visible from a completely fresh session.
            # `notifications` is Tier A and `workflow_approvals` Tier B, so both
            # committed to the ORG'S SHARD, not to the control database this
            # test's own session speaks to. A fresh shard session is what a
            # fresh control session used to be here.
            async with shard_for_app(app.id) as fresh:
                notif = (await fresh.execute(
                    select(Notification).where(Notification.title == f"pn-{uid}")
                )).scalar_one()
                assert notif.user_id == user_id
                approval = (await fresh.execute(
                    select(WorkflowApproval).where(WorkflowApproval.run_id == result["run_id"])
                )).scalar_one()
                assert approval.status == "pending"
        finally:
            # Branch commits can't be rolled back by db_session — clean up explicitly.
            async with shard_for_app(app.id) as fresh:
                await fresh.execute(
                    Notification.__table__.delete().where(Notification.app_id == app.id))
                await fresh.execute(
                    WorkflowApproval.__table__.delete().where(WorkflowApproval.run_id == result["run_id"]))
                await fresh.commit()


# ════════════════════════════════════════════════════════════════════════════
# Action node: python
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestPythonAction:
    async def test_sets_context_and_captures_print(self, db_session: AsyncSession):
        ctx: dict = {}
        result = await python_action(
            {"code": "print('hello'); context['out'] = record['x'] * 2"},
            {"x": 21}, ctx, db_session,
        )
        assert ctx["out"] == 42
        assert "hello" in result["logs"]

    async def test_empty_code_is_noop(self, db_session: AsyncSession):
        result = await python_action({"code": "  "}, {}, {}, db_session)
        assert result["logs"] == ""

    async def test_datetime_works_as_both_the_class_and_the_module(self, db_session: AsyncSession):
        """Saved steps call `datetime.now()`; the builder, told `datetime` is a
        pre-imported module, writes `datetime.date.today()` — which died with
        "'method_descriptor' object has no attribute 'today'"."""
        ctx: dict = {}
        await python_action(
            {"code": (
                "context['today'] = datetime.date.today()\n"
                "context['now_date'] = datetime.now().date()\n"
                "context['tomorrow'] = datetime.date.today() + datetime.timedelta(days=1)\n"
                "context['parsed'] = datetime.strptime('2026-10-10', '%Y-%m-%d').date()\n"
                "context['is_dt'] = isinstance(datetime.datetime.now(), datetime)\n"
            )},
            {}, ctx, db_session,
        )
        assert ctx["today"] == ctx["now_date"]
        assert (ctx["tomorrow"] - ctx["today"]).days == 1
        assert str(ctx["parsed"]) == "2026-10-10"
        assert ctx["is_dt"] is True

    async def test_error_attaches_partial_logs_and_raises(self, db_session: AsyncSession):
        with pytest.raises(Exception) as exc:
            await python_action(
                {"code": "print('before'); raise ValueError('nope')"}, {}, {}, db_session,
            )
        assert "before" in getattr(exc.value, "logs", "")


# ════════════════════════════════════════════════════════════════════════════
# Action node: if_condition
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestIfConditionAction:
    async def test_true_expression_continues(self, db_session: AsyncSession):
        out = await if_condition_action({"expression": "record['n'] > 5"}, {"n": 10}, {}, db_session)
        assert "__stop__" not in out and "__skip__" not in out

    async def test_false_default_stops_workflow(self, db_session: AsyncSession):
        out = await if_condition_action({"expression": "record['n'] > 5"}, {"n": 1}, {}, db_session)
        assert out["__stop__"] is True

    async def test_false_with_skip_count_skips_n(self, db_session: AsyncSession):
        out = await if_condition_action(
            {"expression": "False", "skip_count": 2}, {}, {}, db_session,
        )
        assert out["__skip__"] == 2

    async def test_bad_expression_raises(self, db_session: AsyncSession):
        with pytest.raises(RuntimeError):
            await if_condition_action({"expression": "record['"}, {}, {}, db_session)

    async def test_skip_path_in_engine_skips_one_step(self, db_session: AsyncSession):
        """End-to-end: a False if_condition with skip_count=1 marks the next
        step skipped and continues to the one after."""
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        end = _step(wf.id, node_type="end")
        s2 = _step(wf.id, node_type="action", action_type="python",
                   action_config={"code": "context['s2']=1"}, next_step_id=end.id)
        s1 = _step(wf.id, node_type="action", action_type="python",
                   action_config={"code": "context['s1']=1"}, next_step_id=s2.id)
        ic = _step(wf.id, node_type="action", action_type="if_condition",
                   action_config={"expression": "False", "skip_count": 1}, next_step_id=s1.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=ic.id)
        db_session.add_all([trig, ic, s1, s2, end])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        run = await _get_run(db_session, wf.id)
        by_step = {s.step_id: s.status for s in await _step_runs(db_session, run)}
        assert by_step[s1.id] == "skipped"
        assert by_step[s2.id] == "success"


# ════════════════════════════════════════════════════════════════════════════
# Action nodes: record CRUD
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestRecordActions:
    async def test_create_record_inserts_and_coerces(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        ctx: dict = {}
        await create_record(
            {"table_id": table.id, "fields": {"price": "19.99", "paid": "true", "notes": "hi"}},
            {}, ctx, db_session,
        )
        rid = ctx["created_record_id"]
        row = (await (await data_for_app(db_session, app.id)).execute(
            text(f"SELECT price, paid, notes FROM {table.physical_table_name} WHERE id = :id"), {"id": rid}
        )).fetchone()
        assert row[0] == pytest.approx(19.99) and row[1] is True and row[2] == "hi"

    async def test_create_record_missing_table_id_raises(self, db_session: AsyncSession):
        with pytest.raises(ValueError):
            await create_record({}, {}, {}, db_session)

    async def test_update_record_changes_value(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        ctx: dict = {}
        await create_record({"table_id": table.id, "fields": {"notes": "old"}}, {}, ctx, db_session)
        rid = ctx["created_record_id"]
        await update_record(
            {"table_id": table.id, "record_id_field": rid, "fields": {"notes": "new"}},
            {}, {}, db_session,
        )
        val = (await (await data_for_app(db_session, app.id)).execute(
            text(f"SELECT notes FROM {table.physical_table_name} WHERE id = :id"), {"id": rid}
        )).scalar()
        assert val == "new"

    async def test_update_record_unresolved_id_raises(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        with pytest.raises(ValueError):
            await update_record(
                {"table_id": table.id, "record_id_field": "{{trigger.nope}}", "fields": {"notes": "x"}},
                {}, {}, db_session,
            )

    async def test_delete_record_removes_row(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        ctx: dict = {}
        await create_record({"table_id": table.id, "fields": {"notes": "bye"}}, {}, ctx, db_session)
        rid = ctx["created_record_id"]
        await delete_record({"table_id": table.id, "record_id_field": rid}, {}, {}, db_session)
        cnt = (await (await data_for_app(db_session, app.id)).execute(
            text(f"SELECT count(*) FROM {table.physical_table_name} WHERE id = :id"), {"id": rid}
        )).scalar()
        assert cnt == 0


# ════════════════════════════════════════════════════════════════════════════
# Action node: notification
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestNotificationAction:
    async def test_specific_user_gets_one_notification(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        res = await notification_action(
            {"title": "Hi {{trigger.name}}", "message": "body", "recipient_type": "specific_user",
             "recipient_user_id": user_id},
            {"name": "Acme"}, {"_app_id": app.id}, db_session,
        )
        # The action `add`s to the data session and leaves the flush to its
        # caller, and these sessions have `autoflush=False` — so the flush has
        # to be on the plane the rows were added to, not on the control one.
        notif_data = await data_for_app(db_session, app.id)
        await notif_data.flush()
        rows = (await notif_data.execute(
            select(Notification).where(Notification.user_id == user_id, Notification.app_id == app.id)
        )).scalars().all()
        assert len(rows) == 1
        assert rows[0].title == "Hi Acme"
        assert "1 notification" in res["logs"]

    async def test_record_field_recipient(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        await notification_action(
            {"title": "t", "message": "m", "recipient_type": "record_field", "recipient_field": "owner"},
            {"owner": user_id}, {"_app_id": app.id}, db_session,
        )
        notif_data = await data_for_app(db_session, app.id)
        await notif_data.flush()
        cnt = (await notif_data.execute(
            select(Notification).where(Notification.user_id == user_id)
        )).scalars().all()
        assert len(cnt) == 1

    async def test_all_members_matches_membership_count(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        members = (await db_session.execute(
            select(AppMembership.user_id).where(AppMembership.app_id == app.id)
        )).all()
        await notification_action(
            {"title": "t", "message": "m", "recipient_type": "all_members"},
            {}, {"_app_id": app.id}, db_session,
        )
        notif_data = await data_for_app(db_session, app.id)
        await notif_data.flush()
        notes = (await notif_data.execute(
            select(Notification).where(Notification.app_id == app.id)
        )).scalars().all()
        assert len(notes) == len(members)


# ════════════════════════════════════════════════════════════════════════════
# Action node: approval (pause) + resume
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestApprovalAndResume:
    async def _build_approval_workflow(self, db, app_id, user_id):
        wf = await _make_workflow(db, app_id)
        after = _step(wf.id, node_type="action", action_type="python",
                      action_config={"code": "context['resumed'] = True"})
        appr = _step(wf.id, node_type="action", action_type="approval",
                     action_config={"title": "Need sign-off", "approver_user_id": user_id},
                     next_step_id=after.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=appr.id)
        db.add_all([trig, appr, after])
        await db.flush()
        return wf, appr, after

    async def test_approval_pauses_run(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        wf, appr, after = await self._build_approval_workflow(db_session, app.id, user_id)
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={"id": "rec-1"})
        assert result["status"] == "pending_approval"
        approval = (await (await _run_data(db_session, wf.id)).execute(
            select(WorkflowApproval).where(WorkflowApproval.workflow_id == wf.id)
        )).scalar_one()
        assert approval.status == "pending"
        assert approval.approver_user_id == user_id

    async def test_resume_after_approval_runs_remaining_steps(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        wf, appr, after = await self._build_approval_workflow(db_session, app.id, user_id)
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={"id": "rec-1"})
        approval = (await (await _run_data(db_session, wf.id)).execute(
            select(WorkflowApproval).where(WorkflowApproval.workflow_id == wf.id)
        )).scalar_one()

        out = await resume_after_approval(
            db_session, approval_id=approval.id, decision="approved", decided_by=user_id,
        )
        assert out["status"] == "success"
        assert out["decision"] == "approved"
        assert out["steps_resumed"] == 1
        refreshed = await (await _run_data(db_session, wf.id)).get(WorkflowApproval, approval.id)
        assert refreshed.status == "approved"

    async def test_resume_unknown_approval_errors(self, db_session: AsyncSession):
        out = await resume_after_approval(
            db_session, approval_id="nope", decision="approved", decided_by="u",
        )
        assert out["status"] == "error"


# ════════════════════════════════════════════════════════════════════════════
# Action node: send_email (guard paths — no SendGrid integration locally)
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestSendEmailAction:
    async def test_no_app_context_skips(self, db_session: AsyncSession):
        res = await send_email({"recipient": "a@b.com", "subject": "s"}, {}, {}, db_session)
        assert "skipped" in res["logs"].lower()

    async def test_no_integration_skips_without_raising(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        res = await send_email(
            {"recipient": "a@b.com", "subject": "s", "body": "b"}, {}, {"_app_id": app.id}, db_session,
        )
        assert "no sendgrid integration" in res["logs"].lower()


# ════════════════════════════════════════════════════════════════════════════
# Action node: webhook (httpx monkeypatched)
# ════════════════════════════════════════════════════════════════════════════
class _FakeResp:
    def __init__(self, status_code=200, json_data=None, text_body=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text_body if text_body else (
            "" if json_data is None else __import__("json").dumps(json_data)
        )

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


@pytest.fixture
def captured_http(monkeypatch):
    """Monkeypatch httpx.AsyncClient.request to capture args and return a canned response.
    Covers both webhook_action and rest_api_action (both call client.request)."""
    box: dict = {"status": 200, "json": {"ok": True}, "text": ""}

    async def _fake_request(self, method, url, **kwargs):
        box["method"] = method
        box["url"] = url
        box["headers"] = kwargs.get("headers")
        box["params"] = kwargs.get("params")
        box["json_body"] = kwargs.get("json")
        return _FakeResp(box["status"], box.get("json"), box.get("text", ""))

    monkeypatch.setattr(httpx.AsyncClient, "request", _fake_request)
    return box


@pytest.mark.asyncio
class TestWebhookAction:
    async def test_missing_url_raises(self, db_session: AsyncSession):
        with pytest.raises(ValueError):
            await webhook_action({"url": ""}, {}, {}, db_session)

    async def test_post_success_stores_response(self, db_session: AsyncSession, captured_http):
        captured_http["json"] = {"received": True}
        ctx: dict = {}
        res = await webhook_action(
            {"url": "https://example.com/hook", "method": "POST", "body": '{"a": 1}'}, {}, ctx, db_session,
        )
        assert captured_http["method"] == "POST"
        assert captured_http["json_body"] == {"a": 1}
        assert ctx["webhook_response"] == {"received": True}
        assert "HTTP 200" in res["logs"]

    async def test_http_error_status_raises(self, db_session: AsyncSession, captured_http):
        captured_http["status"] = 500
        captured_http["text"] = "boom"
        with pytest.raises(RuntimeError):
            await webhook_action({"url": "https://example.com", "method": "POST"}, {}, {}, db_session)

    async def test_bare_token_in_url_renders(self, db_session: AsyncSession, captured_http):
        await webhook_action({"url": "https://x/{{id}}", "method": "GET"}, {"id": "42"}, {}, db_session)
        assert captured_http["url"] == "https://x/42"

    async def test_dotted_token_in_url_renders(self, db_session: AsyncSession, captured_http):
        await webhook_action({"url": "https://x/{{trigger.id}}", "method": "GET"}, {"id": "42"}, {}, db_session)
        assert captured_http["url"] == "https://x/42"


# ════════════════════════════════════════════════════════════════════════════
# Action node: rest_api (httpx monkeypatched)
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestRestApiAction:
    async def test_missing_url_raises(self, db_session: AsyncSession):
        with pytest.raises(ValueError):
            await rest_api_action({"url": ""}, {}, {}, db_session)

    async def test_bearer_auth_header_built(self, db_session: AsyncSession, captured_http):
        await rest_api_action(
            {"url": "https://api.x/v1", "method": "GET", "auth_type": "bearer", "auth_value": "tok123"},
            {}, {}, db_session,
        )
        assert captured_http["headers"]["Authorization"] == "Bearer tok123"

    async def test_response_stored_and_extracted(self, db_session: AsyncSession, captured_http):
        captured_http["json"] = {"data": {"id": "ord-9"}, "status": "ok"}
        ctx: dict = {}
        await rest_api_action(
            {"url": "https://api.x", "method": "POST", "response_key": "resp",
             "extract": {"order_id": "data.id", "state": "status"}},
            {}, ctx, db_session,
        )
        assert ctx["resp"] == {"data": {"id": "ord-9"}, "status": "ok"}
        assert ctx["order_id"] == "ord-9"
        assert ctx["state"] == "ok"
        assert ctx["rest_status_code"] == 200

    async def test_dotted_token_renders_in_rest_url(self, db_session: AsyncSession, captured_http):
        # rest_api_action uses the shared template renderer → dotted tokens DO work here
        await rest_api_action(
            {"url": "https://api.x/{{trigger.id}}", "method": "GET"}, {"id": "77"}, {}, db_session,
        )
        assert captured_http["url"] == "https://api.x/77"


# ════════════════════════════════════════════════════════════════════════════
# Action node: agent (guard paths — no Anthropic integration locally)
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestAgentAction:
    async def test_empty_prompt_raises(self, db_session: AsyncSession):
        with pytest.raises(ValueError):
            await agent_action({"prompt": ""}, {}, {"_app_id": "x"}, db_session)

    async def test_missing_app_context_raises(self, db_session: AsyncSession):
        with pytest.raises(RuntimeError):
            await agent_action({"prompt": "hi"}, {}, {}, db_session)

    async def test_no_integration_raises(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        with pytest.raises(RuntimeError):
            await agent_action({"prompt": "hi"}, {}, {"_app_id": app.id}, db_session)


# ════════════════════════════════════════════════════════════════════════════
# Action node: tool
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestToolAction:
    async def test_missing_tool_id_raises(self, db_session: AsyncSession):
        with pytest.raises(ValueError):
            await tool_action({"input": {}}, {}, {}, db_session)

    async def test_unknown_tool_raises(self, db_session: AsyncSession):
        with pytest.raises(RuntimeError):
            await tool_action({"tool_id": "missing"}, {}, {"_app_id": "x"}, db_session)

    async def test_tool_runs_and_stores_result(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        tool = Tool(
            id=str(uuid.uuid4()), app_id=app.id, name="Echo",
            code="result = {'echo': input}", input_schema={},
        )
        db_session.add(tool)
        await db_session.flush()
        ctx: dict = {"_app_id": app.id}
        await tool_action(
            {"tool_id": tool.id, "input": {"a": "{{trigger.x}}", "b": "lit"}, "result_key": "out"},
            {"x": "val"}, ctx, db_session,
        )
        # tool_action renders {{tokens}} in the input then stores the tool's
        # return value under result_key in the same context dict.
        assert ctx["out"] == {"echo": {"a": "val", "b": "lit"}}


# ════════════════════════════════════════════════════════════════════════════
# Trigger fire()
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTriggerFire:
    async def test_fire_runs_matching_active_workflow(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        wf = await _make_workflow(db_session, app.id, table_id=table.id, trigger_type="record_created")
        act = _step(wf.id, node_type="action", action_type="python", action_config={"code": "print('fired')"})
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act])
        await db_session.flush()

        await fire(db_session, table_id=table.id, trigger_type="record_created", record={"id": "r1"})
        run = await _get_run(db_session, wf.id)
        assert run.status == "success"
        assert run.trigger_type == "record_created"

    async def test_inactive_workflow_does_not_fire(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        wf = await _make_workflow(db_session, app.id, table_id=table.id,
                                  trigger_type="record_created", is_active=False)
        act = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"})
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act])
        await db_session.flush()
        await fire(db_session, table_id=table.id, trigger_type="record_created", record={"id": "r1"})
        runs = await _runs(db_session, wf.id)
        assert runs == []

    async def test_watch_fields_gate_skips_when_unchanged(self, db_session: AsyncSession):
        app, org_id, user_id = await _make_app(db_session)
        table = await _make_typed_table(db_session, app, org_id, user_id)
        wf = await _make_workflow(
            db_session, app.id, table_id=table.id, trigger_type="record_updated",
            trigger_config={"watch_fields": ["status"]},
        )
        act = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"})
        trig = _step(wf.id, node_type="trigger", next_step_id=act.id)
        db_session.add_all([trig, act])
        await db_session.flush()

        # status unchanged → no run
        await fire(
            db_session, table_id=table.id, trigger_type="record_updated",
            record={"id": "r1", "status": "open"}, before_record={"id": "r1", "status": "open"},
        )
        runs = await _runs(db_session, wf.id)
        assert runs == []

        # status changed → fires
        await fire(
            db_session, table_id=table.id, trigger_type="record_updated",
            record={"id": "r1", "status": "closed"}, before_record={"id": "r1", "status": "open"},
        )
        runs = await _runs(db_session, wf.id)
        assert len(runs) == 1


# ════════════════════════════════════════════════════════════════════════════
# WorkflowService CRUD + save_graph
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestWorkflowServiceCRUD:
    async def test_create_get_update_toggle_delete(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        svc = WorkflowService(db_session)
        wf = await svc.create_workflow(app.id, WorkflowCreate(name="My WF", trigger_type="manual"), actor_id=user_id)
        assert wf.id and wf.is_active is True

        got = await svc.get_workflow(wf.id)
        assert got.name == "My WF"

        updated = await svc.update_workflow(wf.id, WorkflowUpdate(name="Renamed"), actor_id=user_id)
        assert updated.name == "Renamed"

        toggled = await svc.toggle_workflow(wf.id, actor_id=user_id)
        assert toggled.is_active is False

        await svc.delete_workflow(wf.id, actor_id=user_id)
        from app.core.errors import NotFoundError
        with pytest.raises(NotFoundError):
            await svc.get_workflow(wf.id)

    async def test_list_workflows_by_app(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        svc = WorkflowService(db_session)
        await svc.create_workflow(app.id, WorkflowCreate(name="A"), actor_id=user_id)
        await svc.create_workflow(app.id, WorkflowCreate(name="B"), actor_id=user_id)
        rows, total = await svc.list_workflows_by_app(app.id)
        assert total == 2 and len(rows) == 2

    async def test_save_graph_injects_trigger_node_and_persists_steps(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        svc = WorkflowService(db_session)
        wf = await svc.create_workflow(app.id, WorkflowCreate(name="Graph WF"), actor_id=user_id)
        nodes = [
            WorkflowNodeIn(id="s1", node_type="action", action_type="python",
                           action_config={"code": "pass"}, next_step_id="s2"),
            WorkflowNodeIn(id="s2", node_type="end"),
        ]
        flow_graph = {"nodes": [], "edges": [{"source": "__start__", "target": "s1"}]}
        await svc.save_graph(wf.id, nodes, flow_graph, actor_id=user_id)

        steps = await svc.list_steps(wf.id)
        kinds = sorted(s.node_type for s in steps)
        # action + end + an auto-injected trigger node
        assert "trigger" in kinds
        assert "action" in kinds
        trigger = next(s for s in steps if s.node_type == "trigger")
        action = next(s for s in steps if s.node_type == "action")
        # trigger points at the head action (ids were remapped from s1 → uuid)
        assert trigger.next_step_id == action.id

    async def test_save_graph_remaps_short_ids_to_uuids(self, db_session: AsyncSession):
        app, _, user_id = await _make_app(db_session)
        svc = WorkflowService(db_session)
        wf = await svc.create_workflow(app.id, WorkflowCreate(name="Remap WF"), actor_id=user_id)
        nodes = [WorkflowNodeIn(id="s1", node_type="action", action_type="python", action_config={"code": "pass"})]
        await svc.save_graph(wf.id, nodes, {"nodes": [], "edges": []}, actor_id=user_id)
        steps = await svc.list_steps(wf.id)
        action = next(s for s in steps if s.node_type == "action")
        # short id "s1" must have been remapped to a real UUID
        uuid.UUID(action.id)  # raises if not a valid uuid


# ════════════════════════════════════════════════════════════════════════════
# Action node: generate_document (docxtpl; blob storage faked in-memory)
# ════════════════════════════════════════════════════════════════════════════
import io as _io

from app.repositories.attachment_repo import AttachmentRepository
from app.workflow.actions.generate_document_action import (
    DOCX_MIME,
    generate_document_action,
)


class _FakeBlobBackend:
    """In-memory StorageBackend stand-in — upload/download against a dict."""

    def __init__(self):
        self.store: dict[str, tuple[bytes, str]] = {}

    async def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.store[key] = (data, content_type)

    async def download(self, key: str) -> bytes:
        return self.store[key][0]

    def signed_url(self, *a, **k):
        return None

    async def delete(self, key: str) -> None:
        self.store.pop(key, None)


@pytest.fixture
def fake_storage(monkeypatch):
    """Route get_storage_backend (factory + attachment_service import site) at
    an in-memory backend so no Azure account is needed."""
    import app.services.attachment_service as _att_svc
    import app.services.storage.factory as _factory

    backend = _FakeBlobBackend()

    async def _get_backend(db, app_id):
        return backend

    monkeypatch.setattr(_factory, "get_storage_backend", _get_backend)
    monkeypatch.setattr(_att_svc, "get_storage_backend", _get_backend)
    return backend


def _docx_template(*paragraphs: str) -> bytes:
    from docx import Document

    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = _io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _docx_text(data: bytes) -> str:
    from docx import Document

    return "\n".join(p.text for p in Document(_io.BytesIO(data)).paragraphs)


async def _store_template(db, backend, app_id, data, *, filename="template.docx",
                          content_type=DOCX_MIME) -> str:
    att_id = str(uuid.uuid4())
    key = f"apps/{app_id}/{att_id}/{filename}"
    await backend.upload(key, data, content_type)
    await AttachmentRepository(db).create(
        id=att_id, app_id=app_id, blob_key=key, filename=filename,
        content_type=content_type, size=len(data), is_svg=False, created_by=None,
    )
    return att_id


def _gen_doc_context(app_id, **extra) -> dict:
    ctx = {"_app_id": app_id, "_workflow_name": "Doc WF", "_table_id": "", "_record_id": ""}
    ctx.update(extra)
    return ctx


class TestGenerateDocumentAction:
    async def test_happy_path_renders_stores_and_escapes(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        tpl = _docx_template(
            "Title: {{ title }}",
            "Amp: {{ record.amp }}",
            "{% for s in sections %}{{ s.name }};{% endfor %}",
        )
        att_id = await _store_template(db_session, fake_storage, app.id, tpl)

        context = _gen_doc_context(app.id, sections=[{"name": "S1"}, {"name": "S2"}])
        result = await generate_document_action(
            {"template_ref": f"pikeblob:{att_id}", "data": {"title": "Hello & <World>"},
             "output_filename": "out-{{record.amp}}.docx"},
            {"amp": "A & B <ok>"}, context, db_session,
        )

        assert "logs" in result
        doc = context["document"]
        assert doc["ref"].startswith("pikeblob:")
        assert doc["content_type"] == DOCX_MIME
        assert doc["filename"].endswith(".docx")
        # attachment row persisted with the generated id
        row = await AttachmentRepository(db_session).get_for_app(doc["id"], app.id)
        assert row is not None and row.size == doc["size"]
        # re-open the stored bytes: values render, autoescape round-trips & / <
        out_bytes = await fake_storage.download(row.blob_key)
        text_out = _docx_text(out_bytes)
        assert "Title: Hello & <World>" in text_out
        assert "Amp: A & B <ok>" in text_out
        assert "S1;S2;" in text_out

    async def test_manual_run_returns_run_id_and_outputs(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        att_id = await _store_template(
            db_session, fake_storage, app.id, _docx_template("Hi {{ record.name }}"))
        wf = await _make_workflow(db_session, app.id)
        action = _step(wf.id, node_type="action", action_type="generate_document",
                       action_config={"template_ref": f"pikeblob:{att_id}"})
        trig = _step(wf.id, node_type="trigger", next_step_id=action.id)
        db_session.add_all([trig, action])
        await db_session.flush()

        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={"name": "Ada"})
        assert result["status"] == "success"
        assert result["run_id"]
        assert result["outputs"]["document"]["ref"].startswith("pikeblob:")
        assert "attachments" not in result["outputs"]

    async def test_template_ref_from_run_input(self, db_session, fake_storage):
        """Per-run template selection: the step stores a {{record.template_ref}}
        token and the caller (e.g. Pike.runWorkflow from a custom page) passes
        the actual pikeblob: ref in the manual-run body."""
        app, _, _ = await _make_app(db_session)
        att_id = await _store_template(
            db_session, fake_storage, app.id, _docx_template("Hi {{ record.name }}"))
        wf = await _make_workflow(db_session, app.id)
        action = _step(wf.id, node_type="action", action_type="generate_document",
                       action_config={"template_ref": "{{record.template_ref}}"})
        trig = _step(wf.id, node_type="trigger", next_step_id=action.id)
        db_session.add_all([trig, action])
        await db_session.flush()

        result = await run_workflow_by_id(
            db_session, workflow_id=wf.id,
            record={"name": "Ada", "template_ref": f"pikeblob:{att_id}"})
        assert result["status"] == "success"
        doc = result["outputs"]["document"]
        row = await AttachmentRepository(db_session).get_for_app(doc["id"], app.id)
        assert "Hi Ada" in _docx_text(await fake_storage.download(row.blob_key))

    async def test_missing_template_fails(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        with pytest.raises(ValueError, match="GEN_DOC_BAD_TEMPLATE"):
            await generate_document_action({}, {}, _gen_doc_context(app.id), db_session)
        with pytest.raises(ValueError, match="could not load template"):
            await generate_document_action(
                {"template_ref": f"pikeblob:{uuid.uuid4()}"}, {},
                _gen_doc_context(app.id), db_session)

    async def test_unconfigured_storage_fails_clearly(self, db_session, monkeypatch):
        import app.services.attachment_service as _att_svc
        import app.services.storage.factory as _factory

        async def _none_backend(db, app_id):
            return None

        monkeypatch.setattr(_factory, "get_storage_backend", _none_backend)
        monkeypatch.setattr(_att_svc, "get_storage_backend", _none_backend)
        app, _, _ = await _make_app(db_session)
        att = await AttachmentRepository(db_session).create(
            id=str(uuid.uuid4()), app_id=app.id, blob_key="apps/x/y/t.docx",
            filename="t.docx", content_type=DOCX_MIME, size=1, is_svg=False, created_by=None)
        with pytest.raises(ValueError, match="BLOB_NOT_CONFIGURED"):
            await generate_document_action(
                {"template_ref": f"pikeblob:{att.id}"}, {},
                _gen_doc_context(app.id), db_session)

    async def test_bad_template_bytes_rejected(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        att_id = await _store_template(
            db_session, fake_storage, app.id, b"not a zip at all",
            filename="broken.docx")
        with pytest.raises(ValueError, match="GEN_DOC_BAD_TEMPLATE"):
            await generate_document_action(
                {"template_ref": f"pikeblob:{att_id}"}, {},
                _gen_doc_context(app.id), db_session)

    async def test_sandbox_escape_attempt_never_leaks(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        tpl = _docx_template("Escape: {{ ''.__class__.__mro__ }}", "After")
        att_id = await _store_template(db_session, fake_storage, app.id, tpl)
        context = _gen_doc_context(app.id)
        # SandboxedEnvironment neutralizes unsafe attribute access — whether it
        # renders empty or raises, class internals must never reach the output.
        try:
            await generate_document_action(
                {"template_ref": f"pikeblob:{att_id}"}, {}, context, db_session)
        except Exception as exc:
            assert "<class" not in str(exc)
            return
        row = await AttachmentRepository(db_session).get_for_app(
            context["document"]["id"], app.id)
        out = _docx_text(await fake_storage.download(row.blob_key))
        assert "<class" not in out
        assert "After" in out

    async def test_undefined_nested_keys_render_empty(self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        tpl = _docx_template("Missing: [{{ nothing.at.all }}]")
        att_id = await _store_template(db_session, fake_storage, app.id, tpl)
        context = _gen_doc_context(app.id)
        await generate_document_action(
            {"template_ref": f"pikeblob:{att_id}"}, {}, context, db_session)
        row = await AttachmentRepository(db_session).get_for_app(context["document"]["id"], app.id)
        assert "Missing: []" in _docx_text(await fake_storage.download(row.blob_key))

    async def test_markdown_filter_styles_survive_autoescape(self, db_session, fake_storage):
        from docx import Document as _Document

        app, _, _ = await _make_app(db_session)
        tpl = _docx_template("{{p prose | markdown }}")
        att_id = await _store_template(db_session, fake_storage, app.id, tpl)
        context = _gen_doc_context(
            app.id,
            prose="# Head\n\nSome **bold** & fine.\n\n- one\n- two\n\n1. first",
        )
        await generate_document_action(
            {"template_ref": f"pikeblob:{att_id}"}, {}, context, db_session)
        row = await AttachmentRepository(db_session).get_for_app(context["document"]["id"], app.id)
        doc = _Document(_io.BytesIO(await fake_storage.download(row.blob_key)))
        by_style = {(p.style.name, p.text) for p in doc.paragraphs}
        assert ("Heading 1", "Head") in by_style
        assert ("List Bullet", "one") in by_style
        assert ("List Number", "first") in by_style
        body = next(p for p in doc.paragraphs if p.text.startswith("Some"))
        assert body.text == "Some bold & fine."
        assert any(r.bold for r in body.runs if r.text == "bold")

    async def test_image_filter_inserts_inline_image(self, db_session, fake_storage):
        from docx import Document as _Document
        from PIL import Image as _PILImage

        app, _, _ = await _make_app(db_session)
        # a real 1x1 PNG stored as an image attachment
        img = _io.BytesIO()
        _PILImage.new("RGB", (1, 1), "red").save(img, format="PNG")
        img_id = await _store_template(
            db_session, fake_storage, app.id, img.getvalue(),
            filename="dot.png", content_type="image/png")
        tpl = _docx_template("Logo: {{ logo | image(width_mm=20) }}")
        att_id = await _store_template(db_session, fake_storage, app.id, tpl)
        context = _gen_doc_context(app.id, logo=f"pikeblob:{img_id}")
        await generate_document_action(
            {"template_ref": f"pikeblob:{att_id}"}, {}, context, db_session)
        row = await AttachmentRepository(db_session).get_for_app(context["document"]["id"], app.id)
        doc = _Document(_io.BytesIO(await fake_storage.download(row.blob_key)))
        assert len(doc.inline_shapes) == 1

    async def test_attach_to_email_kept_out_of_step_output_and_run_outputs(
            self, db_session, fake_storage):
        app, _, _ = await _make_app(db_session)
        att_id = await _store_template(
            db_session, fake_storage, app.id, _docx_template("Hi"))
        wf = await _make_workflow(db_session, app.id)
        action = _step(wf.id, node_type="action", action_type="generate_document",
                       action_config={"template_ref": f"pikeblob:{att_id}",
                                      "attach_to_email": True})
        trig = _step(wf.id, node_type="trigger", next_step_id=action.id)
        db_session.add_all([trig, action])
        await db_session.flush()

        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "success"
        assert "attachments" not in result["outputs"]
        assert result["outputs"]["document"]["ref"].startswith("pikeblob:")
        run = await _get_run(db_session, wf.id)
        (sr,) = [s for s in await _step_runs(db_session, run)
                 if s.action_type == "generate_document"]
        assert "document" in (sr.output or {})
        assert "attachments" not in (sr.output or {})
        # no base64 payload anywhere in the persisted step output
        import json as _json
        assert "UEsDB" not in _json.dumps(sr.output)  # docx zip magic in base64


class TestManualRunEndpointPermissions:
    """POST /workflows/{id}/run — Viewer 403, Contributor 200, and the new
    per-workflow custom-role grant (resource_id passthrough) 200."""

    async def _register(self, client, db, email):
        await client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "full_name": "T User"})
        r = await client.post("/api/v1/auth/login", json={
            "email": email, "password": "Password123!"})
        assert r.status_code == 200
        token = r.json()["access_token"]
        uid = (await db.execute(select(User.id).where(User.email == email))).scalar_one()
        return uid, {"Authorization": f"Bearer {token}"}

    async def test_viewer_403_contributor_200_custom_grant_200(
            self, test_client, db_session):
        from app.models.role import PermissionGrant, Role

        app, org_id, _ = await _make_app(db_session)
        # a run-to-success workflow with no steps keeps the focus on authz
        wf = await _make_workflow(db_session, app.id)

        uniq = uuid.uuid4().hex[:8]
        viewer_id, viewer_hdrs = await self._register(
            test_client, db_session, f"viewer-{uniq}@example.com")
        contrib_id, contrib_hdrs = await self._register(
            test_client, db_session, f"contrib-{uniq}@example.com")
        custom_id, custom_hdrs = await self._register(
            test_client, db_session, f"custom-{uniq}@example.com")

        roles = (await db_session.execute(
            select(Role).where(Role.app_id == app.id))).scalars().all()
        by_name = {r.name: r for r in roles}
        custom_role = Role(id=str(uuid.uuid4()), app_id=app.id,
                           name=f"DocRunner-{uniq}", is_builtin=False)
        db_session.add(custom_role)
        await db_session.flush()
        db_session.add_all([
            AppMembership(id=str(uuid.uuid4()), app_id=app.id, user_id=viewer_id,
                          role_id=by_name["Viewer"].id),
            AppMembership(id=str(uuid.uuid4()), app_id=app.id, user_id=contrib_id,
                          role_id=by_name["Contributor"].id),
            AppMembership(id=str(uuid.uuid4()), app_id=app.id, user_id=custom_id,
                          role_id=custom_role.id),
            # grant run on JUST this workflow — exercises the resource_id path
            PermissionGrant(id=str(uuid.uuid4()), role_id=custom_role.id,
                            resource_type="workflow", resource_id=wf.id,
                            action="run", allowed=True),
        ])
        await db_session.commit()

        r = await test_client.post(f"/api/v1/workflows/{wf.id}/run",
                                   json={"record": {}}, headers=viewer_hdrs)
        assert r.status_code == 403

        r = await test_client.post(f"/api/v1/workflows/{wf.id}/run",
                                   json={"record": {}}, headers=contrib_hdrs)
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "success"
        assert "run_id" in body and "outputs" in body

        r = await test_client.post(f"/api/v1/workflows/{wf.id}/run",
                                   json={"record": {}}, headers=custom_hdrs)
        assert r.status_code == 200


# ════════════════════════════════════════════════════════════════════════════
# Runtime offload: what the run trace shows once the runtime answers
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestRuntimeOffloadTrace:
    """A Tool step pinned to a runtime pauses the run; the runtime's POST
    /result resumes it. The trace used to keep the pause-time picture — the
    step said "dispatched to runtime, awaiting result" with no output, and the
    run kept the 18ms of its first segment — so a finished run looked like its
    first step never returned anything."""

    async def _paused_run(self, db):
        import hashlib
        from app.models.runtime import Runtime
        from app.models.tool import Tool
        from app.models.tool_test_job import ToolTestJob

        app, org_id, _ = await _make_app(db)
        runtime = Runtime(id=str(uuid.uuid4()), org_id=org_id, name="Kiran Local",
                          key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                          key_prefix="pk_rt_test", status="online")
        tool = Tool(id=str(uuid.uuid4()), app_id=app.id, name="sql_fetch_pending_invoices",
                    code="result = {'ok': True}", input_schema={})
        db.add_all([runtime, tool])
        await db.flush()

        wf = await _make_workflow(db, app.id)
        after = _step(wf.id, node_type="action", action_type="python",
                      action_config={"code": "context['n'] = len(context['pending']['invoices'])"})
        fetch = _step(wf.id, node_type="action", action_type="tool",
                      action_config={"tool_id": tool.id, "input": {}, "result_key": "pending",
                                     "runtime_id": runtime.id},
                      next_step_id=after.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=fetch.id)
        db.add_all([trig, fetch, after])
        await db.flush()

        await run_workflow_by_id(db, workflow_id=wf.id, record={})
        job = (await db.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf.id)
        )).scalar_one()
        return wf, fetch, job

    async def test_the_offloaded_step_shows_what_the_runtime_returned(self, db_session: AsyncSession):
        from app.workflow.engine import resume_after_tool

        wf, fetch, job = await self._paused_run(db_session)
        rows = {"ok": True, "count": 1, "invoices": [{"invoice_number_fw": "4370492"}]}
        job.duration_ms = 2400
        out = await resume_after_tool(db_session, job=job, status="done",
                                      result=rows, logs="fetched 1 row")
        assert out["status"] == "success"

        run = await _get_run(db_session, wf.id)
        step = next(s for s in await _step_runs(db_session, run) if s.step_id == fetch.id)
        assert step.output["pending"] == rows
        assert "awaiting result" in step.logs and "fetched 1 row" in step.logs
        assert step.duration_ms >= 2400
        assert run.steps_total == 2 and run.steps_succeeded == 2

    async def test_a_resumed_run_reports_its_whole_duration(self, db_session: AsyncSession):
        from datetime import datetime, timedelta
        from app.workflow.engine import resume_after_tool

        wf, _fetch, job = await self._paused_run(db_session)
        run = await _get_run(db_session, wf.id)
        run.triggered_at = datetime.utcnow() - timedelta(seconds=5)  # the runtime took ~5s
        await resume_after_tool(db_session, job=job, status="done",
                                result={"invoices": []}, logs="")
        run = await _get_run(db_session, wf.id)
        assert run.duration_ms >= 5000

    async def test_a_runtime_failure_shows_its_logs_on_the_step(self, db_session: AsyncSession):
        from app.workflow.engine import resume_after_tool

        wf, fetch, job = await self._paused_run(db_session)
        await resume_after_tool(db_session, job=job, status="failed",
                                logs="connecting to dcv-sqlclstg01", error="Login failed")
        run = await _get_run(db_session, wf.id)
        step = next(s for s in await _step_runs(db_session, run) if s.step_id == fetch.id)
        assert run.status == "failed"
        assert step.status == "failed" and step.error == "Login failed"
        assert "connecting to dcv-sqlclstg01" in step.logs


# ════════════════════════════════════════════════════════════════════════════
# if_else conditions written as text
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestTextBranchConditions:
    """The App Builder writes conditions as text ("{{context.x}} == 1"); the
    engine read every condition as a dict and crashed with `'str' object has no
    attribute 'get'` — after a runtime step, inside the resume, which rolled
    back every step it had run (four real runs failed this way)."""

    async def _if_else_flow(self, db, condition, *, first=None):
        app, org_id, _ = await _make_app(db)
        wf = await _make_workflow(db, app.id)
        yes = _step(wf.id, node_type="action", action_type="python",
                    action_config={"code": "context['path'] = 'yes'"}, label="yes")
        no = _step(wf.id, node_type="action", action_type="python",
                   action_config={"code": "context['path'] = 'no'"}, label="no")
        check = _step(wf.id, node_type="if_else", label="Attachment found?", branches=[
            {"label": "yes", "condition": condition, "next_step_id": yes.id},
            {"label": "no", "condition": "", "next_step_id": no.id},
        ])
        head = first(wf, check) if first else check
        trig = _step(wf.id, node_type="trigger", next_step_id=head.id)
        db.add_all([s for s in (trig, check, yes, no) + ((head,) if head is not check else ())])
        await db.flush()
        return app, org_id, wf, yes, no, check

    async def test_a_text_condition_is_evaluated_not_crashed_on(self, db_session: AsyncSession):
        _, _, wf, yes, _no, _ = await self._if_else_flow(db_session, "{{record.found}} == true")
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={"found": True})
        assert result["status"] == "success"
        srs = await _step_runs(db_session, await _get_run(db_session, wf.id))
        assert any(s.step_id == yes.id for s in srs), "the yes branch should have run"

    async def test_an_unreadable_condition_fails_the_step_with_a_reason(self, db_session: AsyncSession):
        _, _, wf, _yes, _no, check = await self._if_else_flow(db_session, "attachment present")
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        assert result["status"] == "failed"
        step = next(s for s in await _step_runs(db_session, await _get_run(db_session, wf.id))
                    if s.step_id == check.id)
        assert step.status == "failed" and "must be a structured object" in step.error

    async def test_a_runtime_resume_through_a_text_condition_completes(self, db_session: AsyncSession):
        """The exact failure: SQL on a runtime, then the check, resumed."""
        import hashlib
        from app.models.runtime import Runtime
        from app.models.tool import Tool
        from app.models.tool_test_job import ToolTestJob
        from app.workflow.engine import resume_after_tool

        made = {}

        def first(wf, check):
            fetch = _step(wf.id, node_type="action", action_type="tool", label="Fetch",
                          action_config={"tool_id": made["tool"].id, "input": {},
                                         "result_key": "pending", "runtime_id": made["rt"].id},
                          next_step_id=check.id)
            made["fetch"] = fetch
            return fetch

        app, org_id, _ = await _make_app(db_session)
        made["rt"] = Runtime(id=str(uuid.uuid4()), org_id=org_id, name="Kiran Local",
                             key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                             key_prefix="pk_rt_test", status="online")
        made["tool"] = Tool(id=str(uuid.uuid4()), app_id=app.id, name="sql_fetch", code="", input_schema={})
        db_session.add_all([made["rt"], made["tool"]])
        await db_session.flush()
        # _if_else_flow makes its own app; reuse ours for the tool/runtime.
        wf = await _make_workflow(db_session, app.id)
        yes = _step(wf.id, node_type="action", action_type="python",
                    action_config={"code": "context['path'] = 'yes'"}, label="yes")
        no = _step(wf.id, node_type="action", action_type="python",
                   action_config={"code": "context['path'] = 'no'"}, label="no")
        check = _step(wf.id, node_type="if_else", label="Attachment found?", branches=[
            {"label": "yes", "condition": "{{context.pending.count}} > 0", "next_step_id": yes.id},
            {"label": "no", "condition": "", "next_step_id": no.id},
        ])
        fetch = first(wf, check)
        trig = _step(wf.id, node_type="trigger", next_step_id=fetch.id)
        db_session.add_all([trig, fetch, check, yes, no])
        await db_session.flush()

        await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        job = (await db_session.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf.id)
        )).scalar_one()
        out = await resume_after_tool(db_session, job=job, status="done",
                                      result={"ok": True, "count": 1, "invoices": [{"n": 1}]}, logs="")
        assert out["status"] == "success"
        srs = await _step_runs(db_session, await _get_run(db_session, wf.id))
        assert any(s.step_id == yes.id for s in srs)

    async def test_a_malformed_switch_branch_is_skipped_not_crashed_on(self, db_session: AsyncSession):
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        gold = _step(wf.id, node_type="action", action_type="python", action_config={"code": "pass"})
        sw = _step(wf.id, node_type="switch", action_config={"switch_field": "tier"},
                   branches=["oops", {"label": "gold", "value": "gold", "next_step_id": gold.id}])
        trig = _step(wf.id, node_type="trigger", next_step_id=sw.id)
        db_session.add_all([trig, sw, gold])
        await db_session.flush()
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={"tier": "gold"})
        assert result["status"] == "success"



@pytest.mark.asyncio
class TestRunHistoryOmitsFiles:
    async def test_a_file_a_step_produces_is_described_in_run_history(self, db_session: AsyncSession):
        """An attachment-download step stored the PDF's whole base64 in its
        step output on every run."""
        import base64 as _b64
        b64 = _b64.b64encode(b"%PDF-1.4\n" + b"\x00" * 50_000).decode()
        app, _, _ = await _make_app(db_session)
        wf = await _make_workflow(db_session, app.id)
        fetch = _step(wf.id, node_type="action", action_type="python",
                      action_config={"code": f"context['attachment'] = {{'filename': 'inv.pdf', 'content_base64': {b64!r}}}"})
        trig = _step(wf.id, node_type="trigger", next_step_id=fetch.id)
        db_session.add_all([trig, fetch])
        await db_session.flush()
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        step = next(s for s in await _step_runs(db_session, await _get_run(db_session, wf.id)) if s.step_id == fetch.id)
        assert step.output["attachment"]["filename"] == "inv.pdf"
        assert "content_base64" not in step.output["attachment"]
        assert "inv.pdf" in step.output["attachment"]["file"]


# ════════════════════════════════════════════════════════════════════════════
# A loop whose body pauses (runtime step) carries on after the resume
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestLoopSurvivesPause:
    """A runtime step inside a loop body pauses the run; the runtime's result
    resumes it. The resume finished that ONE iteration and ended the run —
    "success", every other item dropped. A 284-invoice loop processed one
    invoice per run."""

    async def _invoice_loop(self, db, *, log_after_insert: bool):
        import hashlib
        from app.models.runtime import Runtime
        from app.models.tool import Tool

        app, org_id, _ = await _make_app(db)
        rt = Runtime(id=str(uuid.uuid4()), org_id=org_id, name="Kiran Local",
                     key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                     key_prefix="pk_rt_test", status="online")
        tool = Tool(id=str(uuid.uuid4()), app_id=app.id, name="sql_insert_detail", code="", input_schema={})
        db.add_all([rt, tool])
        await db.flush()

        wf = await _make_workflow(db, app.id)
        after = _step(wf.id, node_type="action", action_type="python", label="Summary",
                      action_config={"code": "print('all invoices done')"})
        log = _step(wf.id, node_type="action", action_type="python", label="Log result",
                    action_config={"code": "print('logged', context['inv']['n'])"})
        insert = _step(wf.id, node_type="action", action_type="tool", label="Insert",
                       action_config={"tool_id": tool.id, "input": {"n": "{{context.inv.n}}"},
                                      "result_key": "inserted", "runtime_id": rt.id},
                       next_step_id=log.id if log_after_insert else None)
        loop = _step(wf.id, node_type="loop", label="For each invoice",
                     loop_config={"items_field": "{{context.invoices}}", "item_var": "inv",
                                  "body_step_id": insert.id},
                     next_step_id=after.id)
        prep = _step(wf.id, node_type="action", action_type="python", label="Prepare",
                     action_config={"code": "context['invoices'] = [{'n': 1}, {'n': 2}, {'n': 3}]"},
                     next_step_id=loop.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=prep.id)
        db.add_all([trig, prep, loop, insert, log, after])
        await db.flush()
        return wf, insert, log, after

    async def _run_with_runtime(self, db, wf):
        """Start the run, then answer each runtime job as the runtime would."""
        from app.models.tool_test_job import ToolTestJob
        from app.workflow.engine import resume_after_tool

        await run_workflow_by_id(db, workflow_id=wf.id, record={})
        answered: list = []
        for _ in range(10):  # more than enough; a dropped loop stops early
            job = (await db.execute(
                select(ToolTestJob).where(ToolTestJob.workflow_id == wf.id,
                                          ToolTestJob.status == "pending")
            )).scalars().first()
            if job is None:
                break
            job.status = "done"
            answered.append(job.input.get("n"))
            await resume_after_tool(db, job=job, status="done", result={"ok": True}, logs="1 row")
        return answered

    async def test_every_item_is_processed_after_each_pause(self, db_session: AsyncSession):
        wf, insert, log, after = await self._invoice_loop(db_session, log_after_insert=True)
        answered = await self._run_with_runtime(db_session, wf)
        assert answered == ["1", "2", "3"], f"the runtime only saw invoices {answered}"
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert len([s for s in srs if s.step_id == log.id]) == 3, "Log result must run once per invoice"
        assert len([s for s in srs if s.step_id == after.id]) == 1, "the step after the loop runs once, at the end"
        assert run.status == "success"

    async def test_a_pause_on_the_last_step_of_the_body_still_moves_on(self, db_session: AsyncSession):
        """Here the resume has nothing left of the iteration to run — it must
        go straight to the next item."""
        wf, insert, _log, after = await self._invoice_loop(db_session, log_after_insert=False)
        answered = await self._run_with_runtime(db_session, wf)
        assert answered == ["1", "2", "3"]
        srs = await _step_runs(db_session, await _get_run(db_session, wf.id))
        assert len([s for s in srs if s.step_id == after.id]) == 1

    async def test_the_runtime_does_not_see_the_loop_bookkeeping(self, db_session: AsyncSession):
        from app.models.tool_test_job import ToolTestJob
        from app.services.tool_test_service import ToolTestService
        import json
        from app.workflow.loop_state import SNAPSHOT_KEY

        wf, *_ = await self._invoice_loop(db_session, log_after_insert=True)
        await run_workflow_by_id(db_session, workflow_id=wf.id, record={})
        job = (await db_session.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf.id)
        )).scalar_one()
        assert job.context_snapshot[SNAPSHOT_KEY][0]["index"] == 0, "the pause records the loop position"
        await db_session.commit()
        claimed = await ToolTestService(db_session).claim_jobs(job.runtime_id)
        assert SNAPSHOT_KEY not in json.dumps(claimed, default=str)


# ════════════════════════════════════════════════════════════════════════════
# A runtime result that doesn't get through, or a resume that dies
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestLostRuntimeResults:
    """The runtime posted a job's result once; the backend resumed the run
    inside that POST. A result lost to a dropped connection — or a resume cut
    off by a server restart — left the run at 'wait_for_tool' for good: an
    invoice run stopped at 85 of 233 with nothing on screen to say why.

    These commit: the resume runs in the background on its own sessions."""

    _invoice_loop = TestLoopSurvivesPause._invoice_loop

    async def _paused(self, db):
        from app.db.routing import commit_data_sessions
        from app.models.tool_test_job import ToolTestJob

        wf, insert, _log, _after = await self._invoice_loop(db, log_after_insert=True)
        wf_id, insert_id = wf.id, insert.id
        await run_workflow_by_id(db, workflow_id=wf_id, record={})
        job = (await db.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf_id)
        )).scalar_one()
        job.status, job.started_at = "running", datetime.utcnow()  # as the runtime's claim leaves it
        await commit_data_sessions(db)
        await db.commit()
        await db.refresh(job)
        # Plain ids: the checks below expire everything to see the background's writes.
        return wf_id, insert_id, job

    @staticmethod
    async def _settle():
        import asyncio
        from app.services import tool_test_service
        while tool_test_service._background:
            await asyncio.gather(*list(tool_test_service._background), return_exceptions=True)

    @staticmethod
    async def _jobs(db, wf_id):
        from app.models.tool_test_job import ToolTestJob
        db.expire_all()
        return list((await db.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf_id).order_by(ToolTestJob.created_at)
        )).scalars().all())

    async def _fresh_run(self, db, wf_id):
        db.expire_all()
        from app.db.routing import rollback_data_sessions
        await rollback_data_sessions(db)  # drop the shard snapshot, see the background's commits
        return await _get_run(db, wf_id)

    async def test_the_result_is_recorded_and_the_run_carries_on_in_the_background(self, db_session):
        from app.services.tool_test_service import ToolTestService

        wf_id, _insert_id, job = await self._paused(db_session)
        job_id, runtime_id = job.id, job.runtime_id
        out = await ToolTestService(db_session).submit_result(
            job_id, runtime_id=runtime_id, status="done", result={"ok": True}, logs="6 rows",
        )
        assert out == {"status": "done"}
        await self._settle()

        first, second = await self._jobs(db_session, wf_id)
        assert first.resumed_at is not None
        assert second.status == "pending" and second.input["n"] == "2", "the loop moved to the next invoice"
        assert (await self._fresh_run(db_session, wf_id)).status == "wait_for_tool"

    async def test_a_result_posted_twice_is_taken_once(self, db_session):
        from app.services.tool_test_service import ToolTestService, resume_workflow_job

        wf_id, _insert_id, job = await self._paused(db_session)
        svc, job_id, runtime_id = ToolTestService(db_session), job.id, job.runtime_id
        await svc.submit_result(job_id, runtime_id=runtime_id, status="done", result={"ok": True})
        again = await svc.submit_result(job_id, runtime_id=runtime_id, status="done", result={"ok": True})
        assert again == {"status": "not_found"}, "the runtime's retry must be told to stop"
        await self._settle()
        assert await resume_workflow_job(job_id) == "claimed"
        assert len(await self._jobs(db_session, wf_id)) == 2, "the run was resumed exactly once"

    async def test_a_recorded_result_whose_resume_never_started_is_picked_up(self, db_session):
        from app.services.tool_test_service import recover_workflow_jobs

        wf_id, _insert_id, job = await self._paused(db_session)
        # The server recorded the result, then restarted before resuming.
        job.status, job.result, job.finished_at = "done", {"value": {"ok": True}}, datetime.utcnow() - timedelta(minutes=5)
        await db_session.commit()

        await recover_workflow_jobs()
        await self._settle()
        jobs = await self._jobs(db_session, wf_id)
        assert len(jobs) == 2 and jobs[1].input["n"] == "2"

    async def test_a_job_the_runtime_never_answered_fails_the_run_saying_why(self, db_session):
        from app.services.tool_test_service import recover_workflow_jobs

        wf_id, insert_id, job = await self._paused(db_session)
        job.started_at = datetime.utcnow() - timedelta(hours=2)
        await db_session.commit()

        await recover_workflow_jobs()
        await self._settle()
        [job] = await self._jobs(db_session, wf_id)
        assert job.status == "timeout" and job.resumed_at is not None
        run = await self._fresh_run(db_session, wf_id)
        assert run.status == "failed"
        assert "No result came back from the runtime" in run.error
        step = next(s for s in await _step_runs(db_session, run) if s.step_id == insert_id)
        assert step.status == "failed"

    async def test_a_resume_that_died_fails_the_run_rather_than_repeat_steps(self, db_session):
        from app.services.tool_test_service import recover_workflow_jobs

        wf_id, _insert_id, job = await self._paused(db_session)
        job.status, job.finished_at = "done", datetime.utcnow() - timedelta(minutes=20)
        job.resume_lease_at = datetime.utcnow() - timedelta(minutes=15)  # renewals stopped
        await db_session.commit()

        await recover_workflow_jobs()
        await self._settle()
        jobs = await self._jobs(db_session, wf_id)
        assert len(jobs) == 1, "nothing was run again"
        assert jobs[0].resumed_at is not None
        run = await self._fresh_run(db_session, wf_id)
        assert run.status == "failed" and "restarted" in run.error

    async def test_a_resume_still_running_is_left_alone(self, db_session):
        from app.services.tool_test_service import recover_workflow_jobs

        wf_id, _insert_id, job = await self._paused(db_session)
        job.status, job.finished_at = "done", datetime.utcnow() - timedelta(hours=1)
        job.resume_lease_at = datetime.utcnow() - timedelta(seconds=30)  # a long loop, still renewing
        await db_session.commit()

        await recover_workflow_jobs()
        await self._settle()
        [job] = await self._jobs(db_session, wf_id)
        assert job.resumed_at is None
        assert (await self._fresh_run(db_session, wf_id)).status == "wait_for_tool"


# ════════════════════════════════════════════════════════════════════════════
# A step whose database write fails doesn't take the run down with it
# ════════════════════════════════════════════════════════════════════════════
@pytest.mark.asyncio
class TestAFailedWriteLeavesTheRunUsable:
    """A "Log result" step's INSERT was too long for its column (a 4,000-char
    warnings text in a VARCHAR(4096)). The engine recorded the step as failed —
    but the run's transaction was left aborted, so its own bookkeeping right
    after failed with `InFailedSQLTransactionError`. The run showed that
    instead of the real error, and on a resume it failed the whole resume."""

    async def _workflow(self, db):
        app, org_id, user_id = await _make_app(db)
        table = await _make_typed_table(db, app, org_id, user_id, name="Invoice log")
        wf = await _make_workflow(db, app.id)
        after = _step(wf.id, node_type="action", action_type="python", label="After",
                      action_config={"code": "print('not reached')"})
        log = _step(wf.id, node_type="action", action_type="create_record", label="Log result",
                    action_config={"table_id": table.id, "fields": {"notes": "{{context.warnings}}"}},
                    next_step_id=after.id)
        first = _step(wf.id, node_type="action", action_type="create_record", label="Insert",
                      action_config={"table_id": table.id, "fields": {"notes": "first row"}},
                      next_step_id=log.id)
        trig = _step(wf.id, node_type="trigger", next_step_id=first.id)
        db.add_all([trig, first, log, after])
        await db.flush()
        return app, table, wf, log

    async def test_the_run_reports_the_real_error(self, db_session: AsyncSession):
        from app.db.routing import data_db_for_app

        app, table, wf, log = await self._workflow(db_session)
        warnings = "Line 1: no VMRS code on invoice, used knowledge base code None; " * 80  # ~5,000 chars
        result = await run_workflow_by_id(db_session, workflow_id=wf.id, record={},
                                          initial_context={"warnings": warnings})

        assert result["status"] == "partial"
        assert "value too long" in result["error"]
        assert "InFailedSQLTransaction" not in result["error"]
        run = await _get_run(db_session, wf.id)
        srs = await _step_runs(db_session, run)
        assert [s.status for s in srs] == ["success", "failed"]
        assert srs[1].step_id == log.id and "value too long" in srs[1].error

        data = await data_db_for_app(db_session, app.id)
        rows = (await data.execute(text(f"SELECT notes FROM {table.physical_table_name}"))).scalars().all()
        assert rows == ["first row"], "the step before the failure keeps its work"

    async def test_a_resumed_run_fails_cleanly_too(self, db_session: AsyncSession):
        """The reported case: the failing step ran in a resume after a runtime
        step, and the resume itself fell over."""
        import hashlib
        from app.models.runtime import Runtime
        from app.models.tool import Tool
        from app.models.tool_test_job import ToolTestJob
        from app.workflow.engine import resume_after_tool

        app, table, wf, log = await self._workflow(db_session)
        org_id = (await db_session.get(type(app), app.id)).org_id
        rt = Runtime(id=str(uuid.uuid4()), org_id=org_id, name="Kiran Local",
                     key_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
                     key_prefix="pk_rt_test", status="online")
        tool = Tool(id=str(uuid.uuid4()), app_id=app.id, name="sql_insert_invoice_lines", code="", input_schema={})
        db_session.add_all([rt, tool])
        await db_session.flush()
        insert = _step(wf.id, node_type="action", action_type="tool", label="SQL insert",
                       action_config={"tool_id": tool.id, "input": {}, "result_key": "inserted",
                                      "runtime_id": rt.id},
                       next_step_id=log.id)
        db_session.add(insert)
        trig = (await db_session.execute(
            select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id, WorkflowStep.node_type == "trigger")
        )).scalar_one()
        trig.next_step_id = insert.id
        await db_session.flush()

        await run_workflow_by_id(db_session, workflow_id=wf.id, record={},
                                 initial_context={"warnings": "x" * 5000})
        job = (await db_session.execute(
            select(ToolTestJob).where(ToolTestJob.workflow_id == wf.id)
        )).scalar_one()
        out = await resume_after_tool(db_session, job=job, status="done", result={"ok": True}, logs="36 rows")

        # Only the failing step ran in this segment, so "failed", not "partial".
        assert out["status"] == "failed"
        run = await _get_run(db_session, wf.id)
        assert run.status == "failed" and "value too long" in run.error
        assert "InFailedSQLTransaction" not in run.error
