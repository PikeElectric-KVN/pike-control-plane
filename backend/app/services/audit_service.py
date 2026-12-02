import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_membership import AppMembership
from app.models.audit import AuditEvent
from app.models.org import OrgMembership
from app.models.user import User
from app.repositories.audit_repo import AuditRepository
from app.schemas.audit import AuditEventResponse, AuditFilterParams

AUDIT_RETENTION_DAYS = 60


def retention_cutoff() -> datetime:
    """Oldest `created_at` still inside the retention window, as a NAIVE UTC value.

    `audit_events.created_at` is declared `DateTime` with no `timezone=True`
    (models/audit.py:25) and rows are written with `datetime.utcnow()`
    (audit/emitter.py:56), so the column is TIMESTAMP WITHOUT TIME ZONE.
    Comparing it against an aware value makes asyncpg refuse the parameter —
    `DataError: can't subtract offset-naive and offset-aware datetimes` — which
    is not a `PikeException`, so the caller gets a 500 rather than their log.
    Every cutoff and date filter on this table has to come through here (or be
    made naive the same way) until the column itself is migrated.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=AUDIT_RETENTION_DAYS)


def as_naive_utc(value: datetime) -> datetime:
    """Normalise a caller-supplied bound to the column's naive-UTC convention."""
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)

# Event categories that require Admin role to view
_ADMIN_ONLY_CATEGORIES = {"ADMIN"}


class AuditService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.audit_repo = AuditRepository(db)

    async def get_user_org_ids(self, user_id: str) -> list[str]:
        """Return all org IDs the user is a member of."""
        result = await self.db.execute(
            select(OrgMembership.org_id).where(OrgMembership.user_id == user_id)
        )
        return [row[0] for row in result.fetchall()]

    async def get_user_app_ids(self, user_id: str, org_id: str) -> list[str]:
        """Return app IDs the user is a member of within a given org."""
        from app.models.app import App
        result = await self.db.execute(
            select(AppMembership.app_id)
            .join(App, App.id == AppMembership.app_id)
            .where(AppMembership.user_id == user_id, App.org_id == org_id)
        )
        return [row[0] for row in result.fetchall()]

    async def get_user_org_role(self, user_id: str, org_id: str) -> str | None:
        """Return user's org-level role ('owner', 'admin', 'member') or None."""
        result = await self.db.execute(
            select(OrgMembership.role).where(
                OrgMembership.user_id == user_id,
                OrgMembership.org_id == org_id,
            )
        )
        row = result.scalar_one_or_none()
        return row

    async def get_excluded_categories(self, user_id: str, org_id: str, app_id: str | None) -> list[str]:
        """Return event categories this user cannot see based on their role.

        Only org owners/admins and app Admins see ADMIN-category events.
        """
        # Check org-level role first
        org_role = await self.get_user_org_role(user_id, org_id)
        if org_role in ("owner", "admin"):
            return []   # org admins see everything

        if app_id:
            from app.models.app_membership import AppMembership
            from app.models.role import Role
            result = await self.db.execute(
                select(Role.name).join(AppMembership, AppMembership.role_id == Role.id).where(
                    AppMembership.user_id == user_id,
                    AppMembership.app_id == app_id,
                )
            )
            role_name = result.scalar_one_or_none()
            if role_name == "Admin":
                return []

        return list(_ADMIN_ONLY_CATEGORIES)

    async def _attach_actor_names(self, events: list[Any]) -> None:
        """Resolve actor_id → user full_name/email on each event (best-effort).

        Sets `actor_name`/`actor_email` attributes on the ORM objects so
        AuditEventResponse.model_validate picks them up. System/unknown actors
        keep None and the UI falls back gracefully.
        """
        actor_ids = {e.actor_id for e in events if e.actor_id}
        if not actor_ids:
            return
        result = await self.db.execute(
            select(User.id, User.full_name, User.email).where(User.id.in_(actor_ids))
        )
        users = {row[0]: (row[1], row[2]) for row in result.fetchall()}
        for event in events:
            name, email = users.get(event.actor_id, (None, None))
            event.actor_name = name
            event.actor_email = email

    async def query_events(
        self,
        params: AuditFilterParams,
        user_id: str | None = None,
    ) -> tuple[list[Any], int]:
        org_ids: list[str] | None = None
        app_ids: list[str] | None = None
        excluded_categories: list[str] = []

        if user_id:
            if not params.org_id and not params.app_id:
                # No explicit scope → restrict to user's orgs
                org_ids = await self.get_user_org_ids(user_id)
            elif params.org_id and not params.app_id:
                # Org-scoped: restrict to apps in that org the user can see
                excluded_categories = await self.get_excluded_categories(user_id, params.org_id, None)
            elif params.app_id:
                excluded_categories = await self.get_excluded_categories(
                    user_id, params.org_id or "", params.app_id
                )

        events, total = await self.audit_repo.list(
            org_id=params.org_id,
            org_ids=org_ids,
            app_id=params.app_id,
            actor_id=params.actor_id,
            event_category=params.event_category,
            excluded_categories=excluded_categories or None,
            event_type=params.event_type,
            resource_type=params.resource_type,
            resource_id=params.resource_id,
            status=params.status,
            # Normalised here rather than at every call site: the column is naive
            # (see `retention_cutoff`) and an aware bound is a 500, not a filter.
            from_date=as_naive_utc(params.from_date) if params.from_date else None,
            to_date=as_naive_utc(params.to_date) if params.to_date else None,
            offset=params.offset,
            limit=params.limit,
        )
        await self._attach_actor_names(events)
        return events, total

    async def purge_old_events(self, app_id: str) -> int:
        """Delete audit events for `app_id` older than AUDIT_RETENTION_DAYS. Returns deleted count."""
        from app.db.routing import data_db_for_app

        cutoff = retention_cutoff()
        result = await (await data_db_for_app(self.db, app_id)).execute(
            delete(AuditEvent).where(
                AuditEvent.app_id == app_id,
                AuditEvent.created_at < cutoff,
            )
        )
        return result.rowcount

    async def query_app_events(
        self,
        app_id: str,
        org_id: str,
        user_id: str,
        event_category: str | None = None,
        event_type: str | None = None,
        resource_type: str | None = None,
        actor_id: str | None = None,
        status: str | None = None,
        from_date: datetime | None = None,
        to_date: datetime | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[Any], int]:
        cutoff = retention_cutoff()
        effective_from = max(as_naive_utc(from_date), cutoff) if from_date else cutoff
        to_date = as_naive_utc(to_date) if to_date else None
        excluded_categories = await self.get_excluded_categories(user_id, org_id, app_id)
        events, total = await self.audit_repo.list(
            app_id=app_id,
            event_category=event_category,
            excluded_categories=excluded_categories or None,
            event_type=event_type,
            resource_type=resource_type,
            actor_id=actor_id,
            status=status,
            from_date=effective_from,
            to_date=to_date,
            offset=offset,
            limit=limit,
        )
        await self._attach_actor_names(events)
        return events, total

    async def export_events_csv(self, params: AuditFilterParams, user_id: str | None = None) -> str:
        params.limit = 10000
        params.offset = 0
        events, _ = await self.query_events(params, user_id=user_id)

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "id", "org_id", "app_id", "actor_id", "actor_name", "actor_email", "actor_ip", "trace_id",
            "event_category", "event_type", "resource_type", "resource_id",
            "status", "created_at",
        ])
        for event in events:
            writer.writerow([
                event.id,
                event.org_id,
                event.app_id,
                event.actor_id,
                getattr(event, "actor_name", None),
                getattr(event, "actor_email", None),
                event.actor_ip,
                event.trace_id,
                event.event_category,
                event.event_type,
                event.resource_type,
                event.resource_id,
                event.status,
                event.created_at.isoformat() if event.created_at else "",
            ])

        return output.getvalue()
