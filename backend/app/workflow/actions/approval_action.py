"""Workflow action: pause execution and wait for human approval."""
from __future__ import annotations

import re
import uuid
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.workflow.loop_state import snapshot_context
from app.core.logger import get_logger
from app.models.app_membership import AppMembership
from app.models.notification import Notification
from app.models.user import User
from app.models.workflow_approval import WorkflowApproval

logger = get_logger(__name__)


from app.workflow.template import render as _render  # noqa: E402,F401


async def approval_action(
    action_config: dict,
    record: dict,
    context: dict,
    db: AsyncSession,
) -> dict:
    """Create a WorkflowApproval record, notify approver(s), and pause the run.

    action_config keys:
      title               – Approval request title (supports {{field}} tokens)
      message             – Approval request description
      approver_email      – Static email or {{token}}; if omitted all app members are notified
      approver_user_id    – Alternative: pass user ID directly
    """
    title = _render(str(action_config.get("title", "Approval Required")), record, context)
    message = _render(str(action_config.get("message", "A record requires your approval.")), record, context)

    app_id: str | None = context.get("_app_id")
    run_id: str | None = context.get("_run_id")
    workflow_id: str | None = context.get("_workflow_id")
    step_id: str | None = context.get("_current_step_id")
    next_step_id: str | None = context.get("_next_step_id")
    remaining_step_ids: list[str] = [next_step_id] if next_step_id else []
    record_id = str(record.get("id", "")) or None

    # Resolve approver: prefer explicit user_id, else look up by email
    approver_user_id: str | None = action_config.get("approver_user_id")
    if not approver_user_id:
        approver_email = _render(str(action_config.get("approver_email", "")), record, context).strip()
        if approver_email:
            result = await db.execute(select(User).where(User.email == approver_email))
            user = result.scalar_one_or_none()
            if user:
                approver_user_id = user.id
            else:
                logger.warning("approval_action: approver email not found", email=approver_email)

    # Persist approval record
    approval = WorkflowApproval(
        id=str(uuid.uuid4()),
        workflow_id=workflow_id,
        run_id=run_id,
        step_id=step_id,
        app_id=app_id,
        record_id=record_id,
        record_snapshot=record,
        # Strip internal engine keys from snapshot
        context_snapshot=snapshot_context(context),  # incl. loop position — see loop_state.py
        remaining_step_ids=remaining_step_ids,
        approver_user_id=approver_user_id or None,
        status="pending",
    )
    # `workflow_approvals` is Tier B — on the org's shard (migration d002), the
    # same one the notifications below land on. `workflows.app_id` is NOT NULL
    # and the engine seeds `_app_id` from it, so the fallback is only reachable
    # when this action is called directly rather than from a run; there it means
    # a single-database deployment, where the control session is the shard.
    from app.db.routing import data_db_for_app

    approval_session = await data_db_for_app(db, app_id) if app_id else db
    approval_session.add(approval)

    # Determine who to notify
    if approver_user_id:
        user_ids: list[str] = [str(approver_user_id)]
    elif app_id:
        result = await db.execute(
            select(AppMembership.user_id).where(AppMembership.app_id == app_id)
        )
        user_ids = [row[0] for row in result.all()]
    else:
        user_ids = []
        logger.warning("approval_action: no approvers found", app_id=app_id)

    if user_ids and not app_id:
        # Only reachable with an explicit approver and no app context. There is
        # no org, so no shard — the approval still pauses the run, but nobody
        # gets an inbox entry. Say so rather than writing it somewhere wrong.
        logger.warning("approval_action: no app_id; cannot route approval notifications")
        user_ids = []

    if user_ids:
        # Same session as the approval above — both are data-plane now, so one
        # transaction covers them. `approval.id` is assigned here rather than by
        # the DB, so the message can reference it before anything has flushed.
        notify_session = await data_db_for_app(db, app_id)
        for uid in user_ids:
            notify_session.add(Notification(
                user_id=uid,
                app_id=app_id,
                title=f"\u23f3 Approval Required: {title}",
                message=f"{message}\n\n__approval_id__:{approval.id}",
            ))

    await approval_session.flush()

    logs = f"Approval request created ({approval.id}), notified {len(user_ids)} user(s)"
    logger.info("approval_action: created", approval_id=approval.id, notified=len(user_ids))

    return {
        "__pause__": "pending_approval",
        "approval_id": approval.id,
        "logs": logs,
    }
