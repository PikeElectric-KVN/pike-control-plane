"""Workflow execution engine.

Graph-based execution: starts from the trigger node and traverses next_step_id /
branches until it reaches an end node or a null pointer.

Each execution is persisted as a WorkflowRun row, with per-step detail in WorkflowStepRun.

Two planes, two sessions. The graph itself — `workflows`, `workflow_steps`,
`workflow_triggers` — is configuration and is read from the control session
(`db`). The run history it writes — `workflow_runs`, `workflow_step_runs`,
`workflow_approvals` — grows with every execution and lives on the org's shard
(migration d002), reached through `data_db_for_workflow` / `data_db_for_app`.
`workflow_queue` stays control-side, so the `run_id` back-link written in
`fire` is one of the few statements here that genuinely belongs on `db`.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret
from app.core.logger import get_logger
from app.models.workflow import Workflow, WorkflowStep
from app.models.workflow_step_run import WorkflowStepRun
from app.workflow.actions.approval_action import approval_action
from app.workflow.actions.email_action import send_email
from app.workflow.actions.generate_document_action import generate_document_action
from app.workflow.actions.if_condition_action import if_condition_action
from app.workflow.actions.notification_action import notification_action
from app.workflow.actions.python_action import python_action
from app.workflow.actions.record_action import create_record, delete_record, update_record
from app.workflow.actions.webhook_action import webhook_action
from app.workflow.actions.rest_api_action import rest_api_action
from app.workflow.actions.agent_action import agent_action
from app.workflow.actions.tool_action import tool_action
from app.workflow.attachments import grounding_context
from app.workflow.conditions import coerce_condition
from app.workflow.loop_state import LOOP_STACK_KEY, split_snapshot
from app.workflow.template import describe_value, lookup_path, loop_items

logger = get_logger(__name__)

_ACTION_HANDLERS = {
    "send_email": send_email,
    "python": python_action,
    "send_notification": notification_action,
    "approval": approval_action,
    "if_condition": if_condition_action,
    "create_record": create_record,
    "update_record": update_record,
    "delete_record": delete_record,
    "webhook": webhook_action,
    "rest_api": rest_api_action,
    "agent": agent_action,
    "tool": tool_action,
    "generate_document": generate_document_action,
}

_MAX_STEPS = 200  # prevent infinite loops


async def _commit_both(db: AsyncSession) -> None:
    """Data plane, then control — the order `get_db` uses.

    The engine commits mid-request on purpose (the "running" row has to be
    visible before a graph that may run for minutes starts), so it owns this
    ordering itself instead of inheriting it from the request teardown. A no-op
    on the data side in a single-database deployment, where `data_db` hands
    back the control session and nothing is registered separately.
    """
    from app.db.routing import commit_data_sessions

    await commit_data_sessions(db)
    await db.commit()

# Secret reference pattern: {{secret:my-secret-name}}
import re as _re
_SECRET_REF = _re.compile(r"^\{\{secret:(.+?)\}\}$")

# Per-execution cache: (app_id, name) → decrypted value, populated lazily
async def _resolve_secrets(config: dict, app_id: str, db: AsyncSession) -> dict:
    """Return a copy of config with {{secret:name}} references replaced by their decrypted values."""
    if not config:
        return config

    # Collect all secret names referenced in this config
    names: set[str] = set()
    def _collect(v):
        if isinstance(v, str):
            m = _SECRET_REF.match(v)
            if m:
                names.add(m.group(1))
        elif isinstance(v, dict):
            for vv in v.values():
                _collect(vv)
        elif isinstance(v, list):
            for vv in v:
                _collect(vv)

    _collect(config)
    if not names:
        return config

    from sqlalchemy import select as _select
    from app.models.workflow_secret import WorkflowSecret
    result = await db.execute(
        _select(WorkflowSecret).where(
            WorkflowSecret.app_id == app_id,
            WorkflowSecret.name.in_(names),
        )
    )
    secret_map: dict[str, str] = {}
    for row in result.scalars().all():
        try:
            secret_map[row.name] = decrypt_secret(row.encrypted_value)
        except Exception:
            logger.warning("engine: failed to decrypt secret", name=row.name, app_id=app_id)

    def _replace(v):
        if isinstance(v, str):
            m = _SECRET_REF.match(v)
            if m:
                name = m.group(1)
                if name in secret_map:
                    return secret_map[name]
                logger.warning("engine: secret not found", name=name, app_id=app_id)
                return v
            return v
        if isinstance(v, dict):
            return {k: _replace(vv) for k, vv in v.items()}
        if isinstance(v, list):
            return [_replace(vv) for vv in v]
        return v

    return _replace(config)


def _norm_eq(v) -> str:
    """Normalize a value for `eq`/`ne` comparison.

    Bools render as 'true'/'false' so a record's `True` matches a user-typed
    'true' from the condition editor (the panel always emits strings).
    None → empty string. Anything else that *looks* like a boolean ('True',
    'TRUE', 'False') is lowercased; otherwise strings stay case-sensitive so
    we don't surprise users comparing actual names/codes.
    """
    if isinstance(v, bool):
        return "true" if v else "false"
    if v is None:
        return ""
    s = str(v).strip()
    if s.lower() in ("true", "false"):
        return s.lower()
    return s


# Match `{{ scope.path }}` and `{{scope.path}}` (whitespace flexible).
_FIELD_TEMPLATE_RE = _re.compile(r"^\s*\{\{\s*(record|trigger|context)\.([^\s}]+)\s*\}\}\s*$")
# Match `scope.path` (no braces). Falls through to bare-key lookup otherwise.
_FIELD_DOTTED_RE = _re.compile(r"^\s*(record|trigger|context)\.(.+)$")


def _resolve_field_value(field: str, record: dict, context: dict):
    """Look up a condition's `field` expression in record/context.

    Supports the same syntaxes users see in template-token fields elsewhere
    in the platform:
      - bare name:      `status`              → record['status'] then context['status']
      - dotted prefix:  `trigger.status`      → record['status']
                        `context.flag`        → context['flag']
                        `record.status`       → record['status']
      - template token: `{{ trigger.status }}`, `{{ context.flag }}`, etc.
    """
    s = (field or "").strip()
    if not s:
        return None
    # Full path resolution first — the same as templates and loops, so a nested
    # `{{context.pending.count}}` / `attachment.found` reaches into the dict.
    # The lookups below only read one level, so such a check compared against
    # None and silently took its else-branch.
    v = lookup_path(s, record, context)
    if v is not None:
        return v
    m = _FIELD_TEMPLATE_RE.match(s)
    if m:
        scope, name = m.group(1), m.group(2)
        return context.get(name) if scope == "context" else record.get(name)
    m = _FIELD_DOTTED_RE.match(s)
    if m:
        scope, name = m.group(1), m.group(2).strip()
        return context.get(name) if scope == "context" else record.get(name)
    v = record.get(s)
    if v is None:
        v = context.get(s)
    return v


def _strip_quoted(s):
    """Forgive `"True"` / `'5'` etc. — strip a single layer of matching outer
    quotes from a value string. Lets users who instinctively quote literals
    in the condition editor still get the comparison they expected."""
    if isinstance(s, str) and len(s) >= 2:
        if (s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'"):
            return s[1:-1]
    return s


def _eval_condition(cond: dict, record: dict, context: dict) -> bool:
    """Evaluate a simple condition dict against record/context."""
    field = cond.get("field", "")
    op = cond.get("op", "eq")
    expected = _strip_quoted(cond.get("value", ""))

    actual = _resolve_field_value(field, record, context)

    try:
        if op == "eq":
            return _norm_eq(actual) == _norm_eq(expected)
        if op == "ne":
            return _norm_eq(actual) != _norm_eq(expected)
        if op == "gt":
            return float(actual or 0) > float(expected or 0)
        if op == "lt":
            return float(actual or 0) < float(expected or 0)
        if op == "gte":
            return float(actual or 0) >= float(expected or 0)
        if op == "lte":
            return float(actual or 0) <= float(expected or 0)
        if op == "contains":
            return str(expected).lower() in str(actual or "").lower()
        if op == "not_contains":
            return str(expected).lower() not in str(actual or "").lower()
        if op == "is_empty":
            return not actual
        if op == "not_empty":
            return bool(actual)
    except Exception:
        pass
    return False


def _switch_case_value(branch: dict) -> str | None:
    """Resolve a switch case's match value from either branch shape.

    Backend-authored graphs store it at ``branch.value``; the workflow-builder
    UI stores it at ``branch.condition.value`` (the same shape it uses for
    if_else branches). Top-level wins when both are present. Returns None for a
    label-only branch (no value in either place) so it never matches — the
    node's default edge handles that fallthrough.
    """
    if branch.get("value") is not None:
        return str(branch["value"])
    cond = branch.get("condition")
    if isinstance(cond, dict) and cond.get("value") is not None:
        return str(cond["value"])
    return None


async def _eval_rule_condition(
    *, db, rule_id: str, record: dict, context: dict,
) -> bool:
    """Evaluate a library rule against the current record + context and
    return whether it PASSES (no rows returned). Used by if_else branches
    that route on a rule binding instead of an inline field/op/value.

    Failure to load the rule or a SQL error is treated as "does not pass"
    so the workflow can fall through to the else branch rather than crash.
    """
    try:
        from app.services.rule_service import RuleService
        service = RuleService(db)
        rule = await service.get_rule(rule_id)
        params: dict = {}
        for k, v in (record or {}).items():
            params[k] = v
        for k, v in (context or {}).items():
            params[k] = v
        outcome = await service.evaluate_rule(rule, params=params, row=record or {})
        return not bool(outcome.get("fails"))
    except Exception:
        return False


def _safe_value(v, max_bytes: int = 4096):
    """Render a value for debug capture: redact attachments, cap long strings.

    File data URIs (and the pike-image sidecar wrapper) are replaced with a
    placeholder that retains the mime type and total byte length so the runs
    trace stays useful without persisting tens of MB per step. Other long
    strings are truncated with a leading preview. Collections are head-capped
    to keep recursion bounded. Code and short text values pass through.
    """
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        if v.startswith("data:") and ";base64," in v:
            # "data:image/jpeg;base64,xxxx" → "image/jpeg"
            mime = v[5:].split(";", 1)[0] or "application/octet-stream"
            return f"<file: {mime} · {len(v):,} chars · not stored in run history>"
        if len(v) > max_bytes:
            return f"<truncated {len(v)} chars: {v[:256]}…>"
        return v
    if isinstance(v, (list, tuple)):
        head = [_safe_value(x, max_bytes) for x in list(v)[:10]]
        return head + (["…"] if len(v) > 10 else [])
    if isinstance(v, dict):
        return {k: _safe_value(val, max_bytes) for k, val in list(v.items())[:25]}
    return f"<{type(v).__name__}: {str(v)[:64]}>"


def _debug_snapshot(step, record: dict, context: dict) -> dict:
    """Capture the inputs a step received so users can debug from the runs UI.

    Stored as the `_input_record`, `_input_context`, `_action_config` keys
    inside step_run.output. File attachments are redacted (replaced with a
    placeholder that names mime + size) so a multi-step workflow on a record
    with a large file doesn't write tens of MB per step. Other long strings
    are truncated with a leading preview. Internal context keys (those
    starting with `_`) are excluded.
    """
    return {
        "_input_record": {k: _safe_value(v) for k, v in (record or {}).items()},
        "_input_context": {
            k: _safe_value(v) for k, v in (context or {}).items() if not k.startswith("_")
        },
        "_action_config": _safe_value(step.action_config or {}),
    }


async def _execute_graph(
    db: AsyncSession,
    steps_by_id: dict[str, WorkflowStep],
    start_id: str | None,
    record: dict,
    run_id: str,
    context: dict,
    iteration_budget: list[int],  # mutable counter shared across recursive calls
) -> tuple[int, str | None, list[WorkflowStepRun], str | None]:
    """Traverse the workflow graph starting from start_id.

    Returns (steps_succeeded, first_error, step_run_rows, pause_type).

    Parallel branches run on their own DB sessions; branch contexts are merged
    back into the parent context at the join (later branch wins on conflict).
    """
    current_id = start_id
    steps_succeeded = 0
    first_error: str | None = None
    pause_type: str | None = None
    step_runs: list[WorkflowStepRun] = []
    visited: set[str] = set()

    logger.info(
        "workflow_engine: graph execution starting",
        run_id=run_id,
        start_id=start_id,
        step_count=len(steps_by_id),
        step_types={s.id: s.node_type for s in steps_by_id.values()},
    )

    while current_id and iteration_budget[0] > 0:
        step = steps_by_id.get(current_id)
        if step is None or step.node_type == "end":
            logger.info(
                "workflow_engine: graph execution ending",
                run_id=run_id,
                current_id=current_id,
                reason="end_node" if step and step.node_type == "end" else "step_not_found",
            )
            break

        logger.info(
            "workflow_engine: visiting step",
            run_id=run_id,
            step_id=current_id,
            node_type=step.node_type,
            action_type=step.action_type,
            label=step.label,
        )

        # Skip trigger nodes silently
        if step.node_type == "trigger":
            current_id = step.next_step_id
            continue

        # Cycle detection (skip for loop nodes which re-enter intentionally)
        if step.node_type != "loop" and current_id in visited:
            logger.warning("workflow_engine: cycle detected, stopping", step_id=current_id)
            break
        visited.add(current_id)
        iteration_budget[0] -= 1

        context["_current_step_id"] = step.id

        if step.node_type == "if_else":
            # Evaluate branches in order; first truthy condition wins; last branch is the else
            branches = step.branches or []
            next_id = step.next_step_id  # fallback
            taken_label = "else"
            bad_condition: str | None = None
            for branch in branches:
                if not isinstance(branch, dict):
                    continue
                branch_next = branch.get("next_step_id")
                cond = branch.get("condition")
                if cond is not None and not isinstance(cond, dict):
                    # A text condition ("{{context.x}} == 1") stored as written:
                    # reading it as a dict crashed the whole run — or, after a
                    # runtime step, the resume, which rolled back every step.
                    try:
                        cond = coerce_condition(cond)
                    except ValueError as exc:
                        bad_condition = f"Branch {branch.get('label') or '?'!r}: {exc}"
                        break
                if cond:
                    # Rule binding wins over inline condition: if the branch
                    # config has a `rule_id`, evaluate that rule against the
                    # current record/context. Rule PASSES (returns no rows) →
                    # branch is taken. Rule FAILS → fall through to next.
                    rule_id = cond.get("rule_id")
                    if rule_id:
                        passes = await _eval_rule_condition(
                            db=db, rule_id=str(rule_id), record=record, context=context,
                        )
                        if passes:
                            next_id = branch_next or next_id
                            taken_label = f"rule:{rule_id}"
                            break
                    elif _eval_condition(cond, record, context):
                        next_id = branch_next or next_id
                        taken_label = f"{cond.get('field')} {cond.get('op')} {cond.get('value')}"
                        break
                else:
                    next_id = branch_next or next_id
                    break
            if bad_condition:
                if first_error is None:
                    first_error = f"if_else: {bad_condition}"
                step_runs.append(WorkflowStepRun(
                    id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                    action_type="if_else", status="failed", error=bad_condition,
                    duration_ms=0, started_at=datetime.utcnow(),
                    output=_debug_snapshot(step, record, context),
                ))
                break
            step_runs.append(WorkflowStepRun(
                id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                action_type="if_else", status="success", duration_ms=0,
                started_at=datetime.utcnow(),
                logs=f"Branch taken: {taken_label}",
                output=_debug_snapshot(step, record, context),
            ))
            steps_succeeded += 1
            current_id = next_id
            continue

        if step.node_type == "switch":
            cfg = step.action_config or {}
            switch_field = cfg.get("switch_field", "")
            switch_value = str(record.get(switch_field) or context.get(switch_field, ""))
            branches = step.branches or []
            next_id = step.next_step_id  # default / fallthrough
            matched = "default"
            for branch in branches:
                if not isinstance(branch, dict):
                    continue
                case_value = _switch_case_value(branch)
                if case_value is not None and case_value == switch_value:
                    next_id = branch.get("next_step_id") or next_id
                    matched = case_value
                    break
            step_runs.append(WorkflowStepRun(
                id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                action_type="switch", status="success", duration_ms=0,
                started_at=datetime.utcnow(),
                logs=f"{switch_field} = {switch_value!r} → branch: {matched}",
                output=_debug_snapshot(step, record, context),
            ))
            steps_succeeded += 1
            current_id = next_id
            continue

        if step.node_type == "loop":
            loop_cfg = step.loop_config or {}
            items_field = loop_cfg.get("items_field", "")
            item_var = loop_cfg.get("item_var", "item")
            body_step_id = loop_cfg.get("body_step_id")

            items, resolved = loop_items(items_field, record, context)
            loop_log = f"Looping over {items_field!r}: {len(items)} item(s)"
            if not items and not isinstance(resolved, (list, tuple)):
                loop_log += f" — {items_field!r} resolved to {describe_value(resolved)}"

            step_runs.append(WorkflowStepRun(
                id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                action_type="loop", status="success", duration_ms=0,
                started_at=datetime.utcnow(),
                logs=loop_log,
                output=_debug_snapshot(step, record, context),
            ))
            steps_succeeded += 1

            loop_failed = False
            outer_loops = list(context.get(LOOP_STACK_KEY) or [])
            for idx, item in enumerate(items):
                context[item_var] = item
                if body_step_id and iteration_budget[0] > 0:
                    # Where this loop is. A body step that pauses the run (a
                    # runtime step, an approval) snapshots this, so the resume
                    # can go on with the next item — see loop_state.py.
                    context[LOOP_STACK_KEY] = outer_loops + [{
                        "loop_step_id": step.id, "items": items, "index": idx,
                        "item_var": item_var, "body_step_id": body_step_id,
                        "after_step_id": step.next_step_id,
                    }]
                    s, e, sr, p = await _execute_graph(
                        db, steps_by_id, body_step_id, record, run_id, context, iteration_budget
                    )
                    steps_succeeded += s
                    if e and not first_error:
                        first_error = e
                    step_runs.extend(sr)
                    if p:
                        pause_type = p
                        break
                    if e:
                        # An iteration body failed — fail fast and stop the loop
                        # (matches the engine's top-level "halt on failure"
                        # behaviour rather than running the remaining items
                        # against an unknown failure state).
                        loop_failed = True
                        break

            if loop_failed or pause_type:
                break
            if outer_loops:
                context[LOOP_STACK_KEY] = outer_loops
            else:
                context.pop(LOOP_STACK_KEY, None)

            current_id = step.next_step_id
            continue

        if step.node_type == "parallel":
            branches = step.branches or []
            branch_starts = [b.get("next_step_id") for b in branches if b.get("next_step_id")]

            # Parallel semantics:
            #   * Each branch runs on its OWN AsyncSession — an AsyncSession
            #     forbids concurrent operations, so sharing this frame's `db`
            #     across gathered branches crashes with "concurrent operations
            #     are not permitted". The import is call-time on purpose: the
            #     qa conftest rebinds app.db.session.AsyncSessionLocal to a
            #     NullPool factory (see qa/automation/backend/conftest.py).
            #   * A branch session commits on any normal return — success,
            #     captured handler failure, or pause — because flush-only
            #     handlers (approval, notification, tool enqueue) rely on the
            #     session owner's commit; a paused branch's WorkflowApproval
            #     must survive this session closing.
            #   * `record` stays SHARED by reference across branches.
            #   * `context` is copied per branch and merged back at the join:
            #     non-underscore keys a branch added or rebound are applied in
            #     branch declaration order — later branch wins on conflict, so
            #     give parallel agent/python steps DISTINCT result_keys.
            #     Underscore keys are branch-scoped engine internals and never
            #     merge back.
            #   * `control_session` rather than a bare AsyncSessionLocal so a
            #     branch that writes records also commits its shard sessions —
            #     it commits data plane then control on clean exit, which is why
            #     there is no explicit branch_db.commit() below.
            from app.db.routing import control_session

            parent_snapshot = {k: v for k, v in context.items() if not k.startswith("_")}

            async def _run_branch(start_id: str) -> tuple:
                branch_context = {**context}
                async with control_session() as branch_db:
                    s, e, sr, p = await _execute_graph(
                        branch_db, steps_by_id, start_id, record, run_id,
                        branch_context, iteration_budget,
                    )
                    return s, e, sr, p, branch_context

            results = await asyncio.gather(*[_run_branch(s) for s in branch_starts], return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    if not first_error:
                        first_error = str(result)
                elif isinstance(result, tuple):
                    b_succ, b_err, b_runs, b_pause, b_ctx = result
                    steps_succeeded += b_succ
                    step_runs.extend(b_runs)
                    if b_err and not first_error:
                        first_error = b_err
                    if b_pause and not pause_type:
                        pause_type = b_pause
                    for k, v in b_ctx.items():
                        if k.startswith("_"):
                            continue
                        if k not in parent_snapshot or _ctx_changed(parent_snapshot[k], v):
                            context[k] = v

            step_runs.append(WorkflowStepRun(
                id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                action_type="parallel",
                status="failed" if first_error else "success",
                duration_ms=0, started_at=datetime.utcnow(),
                logs=f"Ran {len(branch_starts)} branch(es) in parallel",
                output=_debug_snapshot(step, record, context),
            ))
            steps_succeeded += 1
            current_id = step.next_step_id
            continue

        # Default: action node — execute handler
        if step.node_type == "action":
            handler = _ACTION_HANDLERS.get(step.action_type or "")
            started_at = datetime.utcnow()
            t0 = time.monotonic()

            # Snapshot inputs BEFORE the handler runs (handlers can mutate record/context).
            debug = _debug_snapshot(step, record, context)

            if handler is None:
                logger.warning("workflow_engine: no handler", action_type=step.action_type, step_id=step.id)
                step_runs.append(WorkflowStepRun(
                    id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                    action_type=step.action_type or "unknown", status="skipped",
                    error="No handler registered for this action type", duration_ms=0,
                    started_at=started_at, output=debug,
                ))
                current_id = step.next_step_id
                continue

            # Expose the next step so approval_action can store it
            context["_next_step_id"] = step.next_step_id

            # Resolve {{secret:name}} references before passing config to handler
            resolved_config = await _resolve_secrets(
                step.action_config or {}, context.get("_app_id", ""), db
            )

            context_before = set(k for k in context if not k.startswith("_"))
            result: dict = {}
            from app.db.routing import step_savepoint
            try:
                # A step that fails on a database write must not leave the
                # run's transaction aborted — see step_savepoint.
                async with step_savepoint(db):
                    result = await handler(resolved_config, record, context, db) or {}
                duration_ms = int((time.monotonic() - t0) * 1000)
                steps_succeeded += 1

                new_keys = {
                    k: context[k]
                    for k in context
                    if not k.startswith("_") and k not in context_before and k != "attachments"
                }
                step_runs.append(WorkflowStepRun(
                    id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                    action_type=step.action_type or "", status="success",
                    duration_ms=duration_ms,
                    # Files a step produced (a downloaded PDF's base64) are
                    # described, not copied into run history on every run.
                    output={**debug, **grounding_context(new_keys)},
                    logs=result.get("logs") or None, started_at=started_at,
                ))

                if result.get("__pause__"):
                    pause_type = str(result["__pause__"])
                    break
                if result.get("__stop__"):
                    pause_type = "stopped"
                    break
                if result.get("__skip__"):
                    skip_n = int(result["__skip__"])
                    tmp_id = step.next_step_id
                    for _ in range(skip_n):
                        if tmp_id is None:
                            break
                        skipped_step = steps_by_id.get(tmp_id)
                        if skipped_step is None or skipped_step.node_type == "end":
                            tmp_id = None
                            break
                        step_runs.append(WorkflowStepRun(
                            id=str(uuid.uuid4()), run_id=run_id, step_id=skipped_step.id, step_order=0,
                            action_type=skipped_step.action_type or skipped_step.node_type,
                            status="skipped", duration_ms=0, started_at=datetime.utcnow(),
                            logs="Skipped by if_condition",
                            output=_debug_snapshot(skipped_step, record, context),
                        ))
                        tmp_id = skipped_step.next_step_id
                    current_id = tmp_id
                    continue

            except Exception as exc:
                duration_ms = int((time.monotonic() - t0) * 1000)
                err = str(exc)
                logger.error("workflow_engine: step failed, halting pipeline", step_id=step.id, action_type=step.action_type, error=err)
                if first_error is None:
                    first_error = f"{step.action_type}: {err}"
                # If the handler raised an ActionError it may carry partial logs
                # (e.g. the resolved recipient/subject that send_email built up
                # before SendGrid rejected the request). Prefer those over the
                # success-path result.logs which is empty when the handler raised.
                failure_logs = getattr(exc, "logs", None) or result.get("logs") or None
                step_runs.append(WorkflowStepRun(
                    id=str(uuid.uuid4()), run_id=run_id, step_id=step.id, step_order=0,
                    action_type=step.action_type or "", status="failed",
                    error=err, duration_ms=duration_ms,
                    logs=failure_logs, started_at=started_at,
                    output=debug,
                ))
                # Halt the pipeline — downstream steps would run on stale or
                # incomplete state, which is almost never what the workflow
                # author intended. The run is marked "partial" if anything
                # succeeded before, "failed" otherwise.
                break

        current_id = step.next_step_id

    return steps_succeeded, first_error, step_runs, pause_type


def _stamp_order(step_runs: list[WorkflowStepRun]) -> None:
    """Assign step_order based on execution position (in-place)."""
    for i, sr in enumerate(step_runs):
        sr.step_order = i


def _compute_status(steps_total: int, steps_succeeded: int, first_error: str | None, pause_type: str | None) -> str:
    # Any pause leaves the run in its pause state ("pending_approval", "stopped",
    # "wait_for_tool", …) — it is suspended, not complete.
    if pause_type:
        return pause_type
    if steps_total == 0 or first_error is None:
        return "success"
    if steps_succeeded == 0:
        return "failed"
    return "partial"


def _load_steps_by_id(steps: list[WorkflowStep]) -> tuple[dict[str, WorkflowStep], str | None]:
    """Index steps by ID and find the trigger node's ID."""
    by_id = {s.id: s for s in steps}
    trigger_id: str | None = None
    for s in steps:
        if s.node_type == "trigger":
            trigger_id = s.id
            break
    return by_id, trigger_id


def _ctx_changed(old, new) -> bool:
    """True when a branch rebound a context key to a different value.

    Guarded equality: python steps can stash objects whose __eq__ raises or
    returns non-bool — treat those as changed (safe over-merge)."""
    if old is new:
        return False
    try:
        return bool(old != new)
    except Exception:
        return True


def _json_safe(value):
    """Best-effort JSON-serializable copy of a context value: values a step put
    in the context are usually plain data, but python steps can stash anything."""
    import json

    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def _run_actor_id(record: dict | None) -> str | None:
    """The user a record-triggered run acts for: the record's last writer."""
    if not isinstance(record, dict):
        return None
    for key in ("updated_by", "created_by"):
        value = record.get(key)
        if value:
            return str(value)
    return None


async def run_workflow_by_id(
    db: AsyncSession,
    *,
    workflow_id: str,
    record: dict,
    trigger_type: str = "manual",
    trigger_id: str | None = None,
    initial_context: dict | None = None,
    actor_id: str | None = None,
) -> dict:
    """Execute a specific workflow by ID and return the run result.

    `actor_id` is the user the run acts for — record actions use it to resolve
    ``{{current_user}}`` defaults and stamp created_by. Omitted, it falls back
    to whoever last wrote the triggering record (see `_run_actor_id`).
    """
    wf_result = await db.execute(select(Workflow).where(Workflow.id == workflow_id))
    workflow = wf_result.scalar_one_or_none()
    if workflow is None:
        return {"status": "failed", "steps_total": 0, "steps_succeeded": 0, "error": "Workflow not found"}

    steps_result = await db.execute(
        select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id)
    )
    steps = list(steps_result.scalars().all())

    steps_by_id, trigger_node_id = _load_steps_by_id(steps)
    start_id = steps_by_id[trigger_node_id].next_step_id if trigger_node_id else None

    # Fallback for pre-graph workflows: no trigger node and/or no next_step_id links.
    # Wire all executable steps in step_order so the engine can traverse them.
    # NOTE: must include flow-control nodes (if_else, switch, loop, parallel) — not
    # just action nodes — otherwise the engine starts at the wrong step and silently
    # skips the leading branching node.
    if start_id is None and steps:
        runnable_steps = sorted(
            [s for s in steps if s.node_type not in ("trigger", "end")],
            key=lambda s: (getattr(s, 'step_order', 0) or 0),
        )
        for i, s in enumerate(runnable_steps):
            if not s.next_step_id:
                s.next_step_id = runnable_steps[i + 1].id if i + 1 < len(runnable_steps) else None
            steps_by_id[s.id] = s
        start_id = runnable_steps[0].id if runnable_steps else None
        if start_id:
            logger.warning(
                "workflow_engine: pre-graph fallback wired steps sequentially",
                workflow_id=workflow.id, start_id=start_id, step_count=len(runnable_steps),
            )

    from app.models.workflow import WorkflowRun
    from sqlalchemy import update as sa_update
    from app.db.routing import data_db_for_app

    # Every `workflow_runs` / `workflow_step_runs` statement below goes here.
    data = await data_db_for_app(db, workflow.app_id)

    run_id = str(uuid.uuid4())
    record_id = str(record.get("id")) if record.get("id") else None
    context: dict = {
        "_app_id": workflow.app_id,
        "_run_id": run_id,
        "_workflow_id": workflow.id,
        "_workflow_name": workflow.name,
        "_trigger_type": trigger_type,
        "_table_id": workflow.table_id or "",
        "_record_id": record_id or "",
    }
    if initial_context:
        context.update({k: v for k, v in initial_context.items() if not k.startswith("_")})
    run_actor = actor_id or _run_actor_id(record)
    if run_actor:
        context["_actor_id"] = run_actor
    budget = [_MAX_STEPS]
    triggered_at = datetime.utcnow()

    # Write "running" in the same session and commit immediately.
    # expire_on_commit=False (set in session factory) ensures already-loaded
    # step objects in steps_by_id remain accessible after this commit.
    data.add(WorkflowRun(
        id=run_id, workflow_id=workflow.id, trigger_id=trigger_id, triggered_at=triggered_at,
        trigger_type=trigger_type, record_id=record_id,
        status="running", steps_total=0, steps_succeeded=0,
    ))
    await _commit_both(db)

    t0 = time.monotonic()
    steps_succeeded, first_error, step_runs, pause_type = await _execute_graph(
        db, steps_by_id, start_id, record, run_id, context, budget
    )
    _stamp_order(step_runs)
    steps_total = len(step_runs)
    status = _compute_status(steps_total, steps_succeeded, first_error, pause_type)
    duration_ms = int((time.monotonic() - t0) * 1000)

    try:
        await data.execute(
            sa_update(WorkflowRun)
            .where(WorkflowRun.id == run_id)
            .values(
                status=status, steps_total=steps_total, steps_succeeded=steps_succeeded,
                error=first_error, duration_ms=duration_ms,
            )
        )
        for sr in step_runs:
            data.add(sr)
        await data.flush()
    except Exception as exc:
        logger.error("workflow_engine: failed to flush run", error=str(exc))

    # Surface the final context to manual-run callers (e.g. custom pages that
    # need generate_document's output ref). Underscore keys are engine
    # internals; "attachments" carries base64 payloads for send_email and must
    # never leak into API responses.
    outputs = {
        k: _json_safe(v)
        for k, v in context.items()
        if not k.startswith("_") and k != "attachments"
    }
    return {
        "status": status, "steps_total": steps_total, "steps_succeeded": steps_succeeded,
        "error": first_error, "run_id": run_id, "outputs": outputs,
    }


async def fire(
    db: AsyncSession,
    *,
    table_id: str,
    trigger_type: str,
    record: dict,
    before_record: dict | None = None,
    queue_item_id: str | None = None,
    trigger_id: str | None = None,
    workflow_id: str | None = None,
) -> None:
    """Find all active workflows matching (table_id, trigger_type) and execute their graphs."""
    from sqlalchemy import update as sa_update, text as sa_text

    if workflow_id:
        # Queue item already knows the specific workflow — no need to search
        wf = (await db.execute(select(Workflow).where(Workflow.id == workflow_id, Workflow.is_active.is_(True)))).scalar_one_or_none()
        workflows = [wf] if wf else []
    else:
        result = await db.execute(
            select(Workflow).where(
                Workflow.table_id == table_id,
                Workflow.trigger_type == trigger_type,
                Workflow.is_active.is_(True),
            )
        )
        workflows = result.scalars().all()

    record_id = str(record.get("id", ""))

    from app.models.workflow import WorkflowRun, WorkflowTrigger as _WorkflowTrigger
    from app.db.routing import data_db_for_app

    for workflow in workflows:
        # Resolved per workflow rather than once: `fire` matches on `table_id`,
        # so every workflow in this loop is in the same app and the memo makes
        # all but the first call free — but nothing in the signature guarantees
        # that, and a wrong shard here writes a run into another org's history.
        data = await data_db_for_app(db, workflow.app_id)
        # If trigger_config.watch_fields is set, only fire when one of those fields changed
        watch_fields: list[str] = (workflow.trigger_config or {}).get("watch_fields", [])
        if watch_fields and before_record is not None:
            changed = any(str(record.get(f)) != str(before_record.get(f)) for f in watch_fields)
            if not changed:
                continue
        steps_result = await db.execute(
            select(WorkflowStep).where(WorkflowStep.workflow_id == workflow.id)
        )
        steps = list(steps_result.scalars().all())
        steps_by_id, trigger_node_id = _load_steps_by_id(steps)
        start_id = steps_by_id[trigger_node_id].next_step_id if trigger_node_id else None

        # Fallback for pre-graph workflows: include flow-control nodes (if_else,
        # switch, loop, parallel), not just actions, so the engine doesn't skip
        # a leading branching node.
        if start_id is None and steps:
            runnable_steps = sorted(
                [s for s in steps if s.node_type not in ("trigger", "end")],
                key=lambda s: (getattr(s, 'step_order', 0) or 0),
            )
            for i, s in enumerate(runnable_steps):
                if not s.next_step_id:
                    s.next_step_id = runnable_steps[i + 1].id if i + 1 < len(runnable_steps) else None
                steps_by_id[s.id] = s
            start_id = runnable_steps[0].id if runnable_steps else None
            if start_id:
                logger.warning(
                    "workflow_engine: pre-graph fallback wired steps sequentially",
                    workflow_id=workflow.id, start_id=start_id, step_count=len(runnable_steps),
                )

        # Resolve the WorkflowTrigger row so runs are tied to the specific trigger.
        # If trigger_id was passed in (from the queue item), use it directly.
        if trigger_id:
            resolved_trigger_id = trigger_id
        else:
            wt = (await db.execute(
                select(_WorkflowTrigger)
                .where(
                    _WorkflowTrigger.workflow_id == workflow.id,
                    _WorkflowTrigger.table_id == table_id,
                    _WorkflowTrigger.trigger_type == trigger_type,
                    _WorkflowTrigger.is_active.is_(True),
                )
                .limit(1)
            )).scalar_one_or_none()
            resolved_trigger_id = wt.id if wt else None

        run_id = str(uuid.uuid4())
        context: dict = {
            "_app_id": workflow.app_id,
            "_run_id": run_id,
            "_workflow_id": workflow.id,
            "_workflow_name": workflow.name,
            "_trigger_type": trigger_type,
            "_table_id": workflow.table_id or "",
            "_record_id": record_id or "",
        }
        budget = [_MAX_STEPS]
        triggered_at = datetime.utcnow()

        # Write "running" upfront so it's visible immediately; link to queue item if present.
        data.add(WorkflowRun(
            id=run_id, workflow_id=workflow.id, trigger_id=resolved_trigger_id, triggered_at=triggered_at,
            trigger_type=trigger_type, record_id=record_id or None,
            status="running", steps_total=0, steps_succeeded=0,
        ))
        if queue_item_id:
            # On `db`, not `data`: `workflow_queue` is one of the two tables the
            # plan deliberately keeps control-side so the worker keeps a single
            # SKIP LOCKED poll. The back-link therefore crosses planes and is
            # not enforced by a foreign key — `_commit_both` below is what keeps
            # the two writes in the right order.
            await db.execute(
                sa_text("UPDATE workflow_queue SET run_id = :run_id WHERE id = :id"),
                {"run_id": run_id, "id": queue_item_id},
            )
        await _commit_both(db)

        t0 = time.monotonic()
        steps_succeeded, first_error, step_runs, pause_type = await _execute_graph(
            db, steps_by_id, start_id, record, run_id, context, budget
        )
        _stamp_order(step_runs)
        steps_total = len(step_runs)
        status = _compute_status(steps_total, steps_succeeded, first_error, pause_type)
        duration_ms = int((time.monotonic() - t0) * 1000)

        try:
            await data.execute(
                sa_update(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .values(
                    status=status, steps_total=steps_total, steps_succeeded=steps_succeeded,
                    error=first_error, duration_ms=duration_ms,
                )
            )
            for sr in step_runs:
                data.add(sr)
            await data.flush()
        except Exception as exc:
            logger.error("workflow_engine: failed to flush run", error=str(exc))


async def _continue_loops(
    db: AsyncSession, steps_by_id: dict, record: dict, run_id: str,
    context: dict, budget: list[int], loop_stack: list[dict],
) -> tuple[int, str | None, list, str | None]:
    """Carry on with the loops a resumed run was inside: the next items of the
    innermost loop, then the steps after it, then the outer loop's next items,
    and so on. Stops at the next pause (whose snapshot records the new
    position) or failure, as the loop node itself does."""
    stack = [dict(f) for f in loop_stack]
    succeeded, first_error, runs, pause = 0, None, [], None
    while stack:
        frame = stack[-1]
        items = frame.get("items") or []
        i = int(frame.get("index", -1)) + 1
        while i < len(items) and budget[0] > 0:
            frame["index"] = i
            context[frame.get("item_var") or "item"] = items[i]
            context[LOOP_STACK_KEY] = [dict(f) for f in stack]
            s, e, sr, p = await _execute_graph(
                db, steps_by_id, frame.get("body_step_id"), record, run_id, context, budget
            )
            succeeded += s
            runs.extend(sr)
            first_error = first_error or e
            if p or e:
                return succeeded, first_error, runs, p
            i += 1
        stack.pop()
        if stack:
            context[LOOP_STACK_KEY] = [dict(f) for f in stack]
        else:
            context.pop(LOOP_STACK_KEY, None)
        after = frame.get("after_step_id")
        if after:
            s, e, sr, p = await _execute_graph(
                db, steps_by_id, after, record, run_id, context, budget
            )
            succeeded += s
            runs.extend(sr)
            first_error = first_error or e
            if p or e:
                return succeeded, first_error, runs, p
    return succeeded, first_error, runs, pause


async def _resume_run(
    db: AsyncSession,
    *,
    run_id: str,
    workflow_id: str,
    resume_step_id: str | None,
    restored_context: dict,
    record: dict,
    loop_stack: list[dict] | None = None,
) -> dict:
    """Re-enter a suspended run's graph at `resume_step_id` with restored state.

    `loop_stack` is where the run was in its loops when it paused. The resumed
    segment finishes that iteration's body; then the loops carry on with their
    next items and the steps after them (`_continue_loops`). Without it a pause
    inside a loop body ended the run after one item.

    Shared by approval resume and tool-offload resume: reloads all steps (so
    branches/loops after the resume point work), runs the graph, and folds the
    resumed step counts into the existing WorkflowRun.
    """
    from app.models.workflow import WorkflowRun, Workflow
    from app.db.routing import data_db_for_workflow

    # Keyed on the workflow, not the run: `workflow_runs` is on the shard, so
    # the run row cannot be used to find the shard it is on.
    data = await data_db_for_workflow(db, workflow_id)

    if not resume_step_id and not loop_stack:
        run = await data.get(WorkflowRun, run_id)
        if run:
            run.status = "success"
            _stamp_run_duration(run)
        await data.flush()
        return {"status": "success", "steps_resumed": 0}

    # Re-seed the internal engine keys that fire() sets at run start. The
    # restored context only carries the user-visible keys (snapshots strip the
    # `_`-prefixed ones, and an offloaded step round-trips only those), so
    # without this a resumed action that needs `_app_id`/`_run_id`/`_workflow_id`
    # (e.g. another tool/agent step) would run with None and fail.
    restored_context["_run_id"] = run_id
    restored_context["_workflow_id"] = workflow_id
    wf = await db.get(Workflow, workflow_id)
    if wf:
        restored_context["_app_id"] = wf.app_id
        restored_context["_table_id"] = wf.table_id
    if isinstance(record, dict) and record.get("id"):
        restored_context["_record_id"] = str(record["id"])

    steps_result = await db.execute(
        select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id)
    )
    steps_by_id = {s.id: s for s in steps_result.scalars().all()}
    budget = [_MAX_STEPS]

    steps_succeeded, first_error, step_runs, pause_type = 0, None, [], None
    if loop_stack:
        restored_context[LOOP_STACK_KEY] = [dict(f) for f in loop_stack]
    if resume_step_id:
        steps_succeeded, first_error, step_runs, pause_type = await _execute_graph(
            db, steps_by_id, resume_step_id, record, run_id, restored_context, budget
        )
    if loop_stack and not pause_type and not first_error:
        s, e, sr, p = await _continue_loops(
            db, steps_by_id, record, run_id, restored_context, budget, loop_stack,
        )
        steps_succeeded += s
        first_error = first_error or e
        step_runs.extend(sr)
        pause_type = p
    _stamp_order(step_runs)
    steps_run = len(step_runs)
    status = _compute_status(steps_run, steps_succeeded, first_error, pause_type)

    run = await data.get(WorkflowRun, run_id)
    if run:
        run.status = status
        run.steps_total = (run.steps_total or 0) + steps_run
        run.steps_succeeded = (run.steps_succeeded or 0) + steps_succeeded
        if first_error and not run.error:
            run.error = first_error
        _stamp_run_duration(run)

    for sr in step_runs:
        data.add(sr)
    await data.flush()
    return {"status": status, "steps_resumed": steps_run}


async def resume_after_approval(
    db: AsyncSession,
    *,
    approval_id: str,
    decision: str,  # "approved" | "rejected"
    decided_by: str,
    decision_note: str | None = None,
) -> dict:
    """Resume a paused workflow run after an approval decision."""
    from app.models.workflow_approval import WorkflowApproval
    from app.db.routing import data_db_holding

    # An approval id is the one data-plane key that arrives with no control-plane
    # parent to resolve it from — the URL carries nothing else. Hence the scan;
    # `_resume_run` below goes back to a direct lookup via the workflow.
    data = await data_db_holding(db, "workflow_approvals", approval_id)
    if data is None:
        return {"status": "error", "error": "Approval not found"}
    approval = await data.get(WorkflowApproval, approval_id)
    if approval is None:
        return {"status": "error", "error": "Approval not found"}
    if approval.status != "pending":
        return {"status": "error", "error": f"Approval already {approval.status}"}

    approval.status = decision
    approval.decided_by = decided_by
    approval.decision_note = decision_note
    approval.decided_at = datetime.utcnow()

    restored_context, loop_stack = split_snapshot(approval.context_snapshot)
    restored_context["approval_status"] = decision
    restored_context["approval_note"] = decision_note or ""

    outcome = await _resume_run(
        db,
        run_id=approval.run_id,
        workflow_id=approval.workflow_id,
        resume_step_id=(approval.remaining_step_ids or [None])[0],
        restored_context=restored_context,
        record=dict(approval.record_snapshot or {}),
        loop_stack=loop_stack,
    )
    return {**outcome, "decision": decision}


def _stamp_run_duration(run) -> None:
    """Wall-clock duration of a run that paused and resumed. Without this a run
    keeps the duration of its first segment — 18ms for a run whose first step
    went to a runtime — however long the rest took."""
    if run is not None and run.triggered_at:
        run.duration_ms = int((datetime.utcnow() - run.triggered_at).total_seconds() * 1000)


async def _record_offloaded_step(
    data, job, *, status: str, logs: str | None = None,
    error: str | None = None, output: dict | None = None,
) -> None:
    """Fill in the step a run paused on with what the runtime actually did.

    The step row is written when the run pauses to offload, with only "…
    dispatched to runtime, awaiting result" — and nothing came back to it, so
    the trace showed a finished run whose first step never returned anything.
    """
    if not job.step_id:
        return
    from app.models.workflow_step_run import WorkflowStepRun
    sr = (await data.execute(
        select(WorkflowStepRun)
        .where(WorkflowStepRun.run_id == job.run_id, WorkflowStepRun.step_id == job.step_id)
        .order_by(WorkflowStepRun.started_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    if sr is None:
        return
    sr.status = status
    if error:
        sr.error = error[:2000]
    if logs:
        sr.logs = "\n".join(p for p in (sr.logs, logs) if p)
    if output:
        sr.output = {**(sr.output or {}), **grounding_context(output)}
    if getattr(job, "duration_ms", None) is not None:
        sr.duration_ms = (sr.duration_ms or 0) + job.duration_ms


async def resume_after_tool(
    db: AsyncSession,
    *,
    job,
    status: str,
    result=None,
    logs: str | None = None,
    error: str | None = None,
) -> dict:
    """Resume a workflow run suspended on a Run Tool node, once the runtime has
    executed the tool and posted its result back.

    For a Tool node the return value is injected into the restored context under
    `result_key`. For a Python step the runtime returns the mutated
    `{"record", "context"}`, which become the restored state. On failure the run
    is marked failed (mirroring the inline path where the handler raises).
    """
    from app.models.workflow import WorkflowRun
    from app.db.routing import data_db_for_workflow

    # `job` is a `tool_test_jobs` row and stays control-side; the run and step
    # rows it points at are on the shard, found through its `workflow_id`.
    data = await data_db_for_workflow(db, job.workflow_id)

    if status != "done":
        run = await data.get(WorkflowRun, job.run_id)
        if run:
            run.status = "failed"
            if error and not run.error:
                run.error = (error or "Tool execution failed")[:2000]
            _stamp_run_duration(run)
        # The step was recorded "success" when it paused to offload; correct it
        # to "failed" so the run trace doesn't show a green step for a tool that
        # errored on the runtime.
        await _record_offloaded_step(
            data, job, status="failed", logs=logs, error=error or "Tool failed on runtime",
        )
        await data.flush()
        return {"status": "failed"}

    # Where the run was in its loops when it paused — from the job's own
    # snapshot, never from what the runtime sent back.
    snapshot_context, loop_stack = split_snapshot(job.context_snapshot)
    if getattr(job, "exec_mode", "tool") == "python":
        # Python step: the runtime returns the mutated record + context.
        payload = result if isinstance(result, dict) else {}
        restored_context, _ = split_snapshot(payload.get("context") or snapshot_context)
        record = dict(payload.get("record") or job.record_snapshot or {})
        before = snapshot_context
        step_output = {k: v for k, v in restored_context.items()
                       if not k.startswith("_") and before.get(k, object()) != v}
    else:
        restored_context = dict(snapshot_context)
        if job.result_key:
            restored_context[job.result_key] = result
        record = dict(job.record_snapshot or {})
        step_output = {job.result_key: result} if job.result_key else {}
    await _record_offloaded_step(data, job, status="success", logs=logs, output=step_output)

    return await _resume_run(
        db,
        run_id=job.run_id,
        workflow_id=job.workflow_id,
        resume_step_id=job.resume_step_id,
        restored_context=restored_context,
        record=record,
        loop_stack=loop_stack,
    )
