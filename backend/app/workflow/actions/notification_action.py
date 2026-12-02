"""Workflow action: create in-app notifications for users."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.models.app_membership import AppMembership
from app.models.notification import Notification

logger = get_logger(__name__)


from app.workflow.template import render as _render  # noqa: E402,F401


async def notification_action(
    action_config: dict,
    record: dict,
    context: dict,
    db: AsyncSession,
) -> dict:
    """Create Notification rows for the target recipients.

    action_config keys:
      title             – notification title (supports {{field}} tokens)
      message           – notification body  (supports {{field}} tokens)
      recipient_type    – "all_members" | "specific_user" | "record_field"  (default: "all_members")
      recipient_user_id – required when recipient_type == "specific_user"
      recipient_field   – field name whose value is the user ID, required when recipient_type == "record_field"
    """
    title = _render(str(action_config.get("title", "Workflow Notification")), record, context)
    message = _render(str(action_config.get("message", "")), record, context)
    recipient_type = str(action_config.get("recipient_type", "all_members"))
    recipient_user_id = action_config.get("recipient_user_id")
    recipient_field = action_config.get("recipient_field")
    app_id: str | None = context.get("_app_id")

    user_ids: list[str] = []
    if recipient_type == "specific_user" and recipient_user_id:
        user_ids = [str(recipient_user_id)]
    elif recipient_type == "record_field" and recipient_field:
        field_value = record.get(str(recipient_field))
        if field_value:
            user_ids = [str(field_value)]
    elif app_id:
        result = await db.execute(
            select(AppMembership.user_id).where(AppMembership.app_id == app_id)
        )
        user_ids = [row[0] for row in result.all()]
    else:
        logger.warning(
            "notification_action: no recipients determined",
            recipient_type=recipient_type,
            app_id=app_id,
        )

    if user_ids:
        if not app_id:
            # `notifications` is data-plane and routed by app → org → shard, so
            # a notification with no app has nowhere to be written. Dropping it
            # loudly beats writing it to whichever session happens to be here.
            logger.warning(
                "notification_action: no _app_id in context; cannot route notifications",
                recipient_type=recipient_type,
                recipients=len(user_ids),
            )
            return {"logs": f"Skipped {len(user_ids)} notification(s): no app context"}
        from app.db.routing import data_db_for_app

        data_session = await data_db_for_app(db, app_id)
        for uid in user_ids:
            data_session.add(
                Notification(user_id=uid, app_id=app_id, title=title, message=message)
            )

    logs = f"Created {len(user_ids)} notification(s) · recipient_type={recipient_type}"
    return {"logs": logs}
