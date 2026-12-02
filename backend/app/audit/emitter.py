import logging
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent

log = logging.getLogger(__name__)


async def emit_event(
    db: AsyncSession,
    org_id: str,
    event_category: str,
    event_type: str,
    actor_id: Optional[str] = None,
    app_id: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    before: Optional[dict] = None,
    after: Optional[dict] = None,
    status: str = "success",
    actor_ip: Optional[str] = None,
    trace_id: Optional[str] = None,
) -> None:
    """Record one audit event. `db` is the CONTROL session.

    `audit_events` lives on the org's shard, so this routes itself — which is
    why all ~40 call sites are unchanged. Routing here rather than at the call
    sites is the same leverage that made the permission memo a zero-call-site
    change: one chokepoint, one place to get it right.

    The event is added, never committed: it joins the caller's data-plane
    transaction and commits or rolls back with the operation it describes,
    exactly as it did when both lived in one database.
    """
    try:
        from app.db.routing import data_db
        target = await data_db(db, org_id)
        event = AuditEvent(
            id=str(uuid.uuid4()),
            org_id=org_id,
            app_id=app_id,
            actor_id=actor_id,
            actor_ip=actor_ip,
            trace_id=trace_id,
            event_category=event_category,
            event_type=event_type,
            resource_type=resource_type,
            resource_id=resource_id,
            before_snapshot=before,
            after_snapshot=after,
            status=status,
            created_at=datetime.utcnow(),
        )
        target.add(event)
        # Intentionally no await/commit here — let the caller's session handle it
    except Exception:
        # Audit emission must never break the primary operation. Logged rather
        # than silently dropped: a routing failure here means audit events are
        # going missing, which is exactly the kind of thing that must not be
        # discovered during an incident review.
        log.warning(
            "audit: failed to emit %s for org %s", event_type, org_id, exc_info=True
        )
