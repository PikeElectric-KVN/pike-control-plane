from typing import Optional
from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import AuditEvent


class AuditRepository:
    """`audit_events` is data-plane — one table per shard, not one globally.

    `self.db` is the CONTROL session; every statement below is routed to the
    shard(s) holding the orgs in scope. Callers must therefore give a scope:
    `org_id`, `org_ids`, or an `app_id` the org can be derived from. There is no
    unscoped listing, because there is no session that could answer one.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, **kwargs) -> AuditEvent:
        from app.db.routing import data_db

        data_db_ = await data_db(self.db, kwargs["org_id"])
        event = AuditEvent(**kwargs)
        data_db_.add(event)
        await data_db_.flush()
        return event

    async def list(
        self,
        org_id: Optional[str] = None,
        org_ids: Optional[list[str]] = None,   # scoping when no specific org_id
        app_id: Optional[str] = None,
        app_ids: Optional[list[str]] = None,   # scoping when no specific app_id
        actor_id: Optional[str] = None,
        event_category: Optional[str] = None,
        excluded_categories: Optional[list[str]] = None,
        event_type: Optional[str] = None,
        resource_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        status: Optional[str] = None,
        from_date=None,
        to_date=None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[AuditEvent], int]:
        from app.db.routing import data_db, data_db_for_app, data_dbs_for_orgs

        # ── Resolve which shard(s) can answer this ────────────────────────────
        # A single org (or an app, whose org determines the shard) is one
        # session and the query is unchanged. A SET of orgs may straddle shards,
        # so it fans out and merges below.
        targets: list[tuple[AsyncSession, Optional[list[str]]]]
        if org_id:
            targets = [(await data_db(self.db, org_id), None)]
        elif org_ids is not None:
            if not org_ids:
                return [], 0   # user has no org memberships
            targets = list(await data_dbs_for_orgs(self.db, org_ids))
        elif app_id:
            targets = [(await data_db_for_app(self.db, app_id), None)]
        else:
            raise ValueError(
                "AuditRepository.list needs org_id, org_ids or app_id — "
                "`audit_events` is per-shard and cannot be listed globally"
            )

        def _conditions(scoped_org_ids: Optional[list[str]]) -> list:
            conditions = []
            if org_id:
                conditions.append(AuditEvent.org_id == org_id)
            elif scoped_org_ids is not None:
                conditions.append(AuditEvent.org_id.in_(scoped_org_ids))
            if app_id:
                conditions.append(AuditEvent.app_id == app_id)
            elif app_ids is not None:
                if not app_ids:
                    pass  # don't add a filter — org-level events have null app_id
                else:
                    conditions.append(
                        (AuditEvent.app_id.in_(app_ids)) | (AuditEvent.app_id.is_(None))
                    )
            if actor_id:
                conditions.append(AuditEvent.actor_id == actor_id)
            if event_category:
                conditions.append(AuditEvent.event_category == event_category)
            if excluded_categories:
                conditions.append(AuditEvent.event_category.notin_(excluded_categories))
            if event_type:
                conditions.append(AuditEvent.event_type == event_type)
            if resource_type:
                conditions.append(AuditEvent.resource_type == resource_type)
            if resource_id:
                conditions.append(AuditEvent.resource_id == resource_id)
            if status:
                conditions.append(AuditEvent.status == status)
            if from_date:
                conditions.append(AuditEvent.created_at >= from_date)
            if to_date:
                conditions.append(AuditEvent.created_at <= to_date)
            return conditions

        # ── Single shard: the original query, verbatim ────────────────────────
        if len(targets) == 1:
            session, scoped = targets[0]
            where_clause = and_(*_conditions(scoped))  # and_() with no args → TRUE
            total = (await session.execute(
                select(func.count()).select_from(AuditEvent).where(where_clause)
            )).scalar_one()
            result = await session.execute(
                select(AuditEvent)
                .where(where_clause)
                .order_by(AuditEvent.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            return result.scalars().all(), total

        # ── Several shards: over-fetch, merge, slice ──────────────────────────
        # `OFFSET n` cannot be pushed down — the nth global row may sit at any
        # depth on any shard — so each shard yields its first `offset + limit`
        # and the merge does the skipping. That is `shards x (offset + limit)`
        # rows in memory; `limit` is capped at 500 by the route and `offset` by
        # how far a user can page, so the bound is small and predictable.
        merged: list[AuditEvent] = []
        total = 0
        for session, scoped in targets:
            where_clause = and_(*_conditions(scoped))
            total += (await session.execute(
                select(func.count()).select_from(AuditEvent).where(where_clause)
            )).scalar_one()
            rows = (await session.execute(
                select(AuditEvent)
                .where(where_clause)
                .order_by(AuditEvent.created_at.desc())
                .limit(offset + limit)
            )).scalars().all()
            merged.extend(rows)
        merged.sort(key=lambda e: e.created_at, reverse=True)
        return merged[offset:offset + limit], total
