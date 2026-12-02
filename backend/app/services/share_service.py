"""Shared tables between orgs — offers, requests, decisions, replicas.

One org (the PROVIDER) owns master data such as Employees and its integration.
It publishes a share: which columns travel, a default row filter, whether every
org may see the offer. Another org (the SUBSCRIBER) requests it; a provider
owner/admin approves — optionally with a row filter for that subscriber — and
the platform builds a READ-ONLY replica in the subscriber's org, kept in sync by
`share_sync_service`.

The provider decides what leaves (columns, rows, which orgs); inside the
subscriber org the replica is an ordinary table to its apps, so their roles,
field permissions and row security apply on top. Nobody in the subscriber org
can write to it. When a share ends — revoked, retired, unsubscribed — the
replica's rows are purged and the empty table stays, marked ended, so apps that
use it degrade instead of breaking. See docs/shared-tables.md.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, PikeException, ValidationError
from app.models.field import Field
from app.models.org import Org, OrgMembership
from app.models.share import OPEN_SUB_STATUSES, TableShare, TableShareSubscription
from app.models.table import Table
from app.models.user import User

logger = structlog.get_logger()

# Column kinds that can't travel: relation fields have no column of their own,
# and formulas are computed from columns the subscriber may not receive.
NOT_SHAREABLE = {"relation", "formula"}


# ── Row filters ───────────────────────────────────────────────────────────────


def validate_row_filter(expr: dict | None, columns: set[str]) -> dict | None:
    """Normalise a share's row filter, or refuse it.

    Same condition format as role row security, but STRICT: `_build_rls_where`
    skips a condition it can't build, which for a role narrows nothing and for
    a share would widen what leaves the org. So every condition must name a
    real column and compile; user tokens (`{{current_user}}`) and `in_related`
    mean nothing across orgs and are refused."""
    from app.api.routes.records import _build_condition_sql

    if not expr:
        return None
    if not isinstance(expr, dict):
        raise ValidationError("The row filter must be an object with 'conditions'.")
    conds = expr.get("conditions") or []
    if not conds:
        return None
    if not isinstance(conds, list):
        raise ValidationError("The row filter's conditions must be a list.")
    out = []
    for i, c in enumerate(conds):
        if not isinstance(c, dict):
            raise ValidationError(f"Row filter condition {i + 1} is not an object.")
        col = str(c.get("field") or "").lower()
        if col not in columns:
            raise ValidationError(f"Row filter condition {i + 1} names an unknown column '{c.get('field')}'.")
        if c.get("op") == "in_related":
            raise ValidationError("Row filters on a share can't follow links to other tables.")
        if "{{" in str(c.get("value") or ""):
            raise ValidationError("Row filters on a share can't use the current user — there is no user on the other side.")
        if _build_condition_sql({**c, "field": col}, i, user_id="", key_prefix="shv") is None:
            raise ValidationError(f"Row filter condition {i + 1} is incomplete.")
        out.append({**c, "field": col})
    return {"conditions": out, "logic": "OR" if str(expr.get("logic", "AND")).upper() == "OR" else "AND"}


# ── Serialisation ─────────────────────────────────────────────────────────────


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


class ShareService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Who ─────────────────────────────────────────────────────────────────

    async def is_org_admin(self, user: User, org_id: str) -> bool:
        from app.api.deps import is_super_admin
        if is_super_admin(user):
            return True
        m = (await self.db.execute(
            select(OrgMembership.role).where(OrgMembership.org_id == org_id, OrgMembership.user_id == user.id)
        )).scalar_one_or_none()
        return m in ("owner", "admin")

    async def assert_org_admin(self, user: User, org_id: str, what: str) -> None:
        if not await self.is_org_admin(user, org_id):
            raise ForbiddenError(f"Only this organization's owners and admins can {what}.")

    async def _org(self, org_id: str) -> Org:
        org = await self.db.get(Org, org_id)
        if org is None:
            raise NotFoundError("Organization not found")
        return org

    # ── Reading ─────────────────────────────────────────────────────────────

    async def shareable_fields(self, table_id: str) -> list[Field]:
        rows = (await self.db.execute(
            select(Field).where(Field.table_id == table_id, Field.is_system.is_(False))
            .order_by(Field.display_order, Field.name)
        )).scalars().all()
        return [f for f in rows if f.field_type not in NOT_SHAREABLE and not f.is_primary_key]

    async def share_dict(self, share: TableShare, *, with_subs: bool = False) -> dict[str, Any]:
        table = await self.db.get(Table, share.table_id)
        org = await self.db.get(Org, share.provider_org_id)
        fields = {f.id: f for f in await self.shareable_fields(share.table_id)}
        out: dict[str, Any] = {
            "id": share.id, "name": share.name, "description": share.description,
            "provider_org_id": share.provider_org_id, "provider_org_name": org.name if org else None,
            "table_id": share.table_id, "table_name": table.name if table else None,
            "fields": [
                {"id": fid, "name": fields[fid].name, "label": fields[fid].label, "field_type": fields[fid].field_type}
                for fid in (share.field_ids or []) if fid in fields
            ],
            "default_row_filter": share.default_row_filter,
            "listed": share.listed, "status": share.status,
            "created_at": _iso(share.created_at),
        }
        if with_subs:
            subs = (await self.db.execute(
                select(TableShareSubscription).where(TableShareSubscription.share_id == share.id)
                .order_by(TableShareSubscription.created_at.desc())
            )).scalars().all()
            out["subscriptions"] = [await self.sub_dict(s, share=share) for s in subs]
        return out

    async def sub_dict(self, sub: TableShareSubscription, *, share: TableShare | None = None) -> dict[str, Any]:
        share = share or await self.db.get(TableShare, sub.share_id)
        provider = await self.db.get(Org, share.provider_org_id) if share else None
        subscriber = await self.db.get(Org, sub.subscriber_org_id)
        requester = await self.db.get(User, sub.requested_by) if sub.requested_by else None
        decider = await self.db.get(User, sub.decided_by) if sub.decided_by else None
        replica = await self.db.get(Table, sub.replica_table_id) if sub.replica_table_id else None
        return {
            "id": sub.id, "share_id": sub.share_id, "share_name": share.name if share else None,
            "provider_org_id": share.provider_org_id if share else None,
            "provider_org_name": provider.name if provider else None,
            "subscriber_org_id": sub.subscriber_org_id,
            "subscriber_org_name": subscriber.name if subscriber else None,
            "status": sub.status, "row_filter": sub.row_filter, "note": sub.note,
            "requested_by": requester.email if requester else None,
            "decided_by": decider.email if decider else None,
            "decision_note": sub.decision_note, "decided_at": _iso(sub.decided_at),
            "replica_table_id": replica.id if replica else None,
            "replica_table_name": replica.name if replica else None,
            "last_synced_at": _iso(sub.last_synced_at), "last_error": sub.last_error,
            "row_count": sub.row_count, "created_at": _iso(sub.created_at),
        }

    async def list_provider_shares(self, org_id: str) -> list[dict]:
        shares = (await self.db.execute(
            select(TableShare).where(TableShare.provider_org_id == org_id).order_by(TableShare.created_at.desc())
        )).scalars().all()
        return [await self.share_dict(s, with_subs=True) for s in shares]

    async def catalog(self, subscriber_org_id: str) -> list[dict]:
        """Listed, active shares from OTHER orgs, each with this org's
        current subscription (if any)."""
        shares = (await self.db.execute(
            select(TableShare).where(
                TableShare.status == "active", TableShare.listed.is_(True),
                TableShare.provider_org_id != subscriber_org_id,
            ).order_by(TableShare.name)
        )).scalars().all()
        out = []
        for s in shares:
            d = await self.share_dict(s)
            mine = (await self.db.execute(
                select(TableShareSubscription).where(
                    TableShareSubscription.share_id == s.id,
                    TableShareSubscription.subscriber_org_id == subscriber_org_id,
                ).order_by(TableShareSubscription.created_at.desc()).limit(1)
            )).scalar_one_or_none()
            d["my_subscription"] = await self.sub_dict(mine, share=s) if mine else None
            out.append(d)
        return out

    async def list_subscriptions(self, subscriber_org_id: str) -> list[dict]:
        subs = (await self.db.execute(
            select(TableShareSubscription).where(TableShareSubscription.subscriber_org_id == subscriber_org_id)
            .order_by(TableShareSubscription.created_at.desc())
        )).scalars().all()
        return [await self.sub_dict(s) for s in subs]

    async def get_share(self, share_id: str) -> TableShare:
        share = await self.db.get(TableShare, share_id)
        if share is None:
            raise NotFoundError("Share not found")
        return share

    async def get_sub(self, sub_id: str) -> TableShareSubscription:
        sub = await self.db.get(TableShareSubscription, sub_id)
        if sub is None:
            raise NotFoundError("Subscription not found")
        return sub

    # ── Provider: publish / edit / retire ───────────────────────────────────

    async def _validated_fields(self, table_id: str, field_ids: list[str]) -> list[str]:
        allowed = {f.id for f in await self.shareable_fields(table_id)}
        wanted = list(dict.fromkeys(field_ids or []))
        if not wanted:
            raise ValidationError("Pick at least one column to share.")
        bad = [f for f in wanted if f not in allowed]
        if bad:
            raise ValidationError("Some columns can't be shared (system, relation or formula columns, or not in this table).")
        return wanted

    async def _columns_of(self, table_id: str) -> set[str]:
        rows = (await self.db.execute(select(Field.name, Field.field_type).where(Field.table_id == table_id))).all()
        return {n.lower() for n, t in rows if t != "relation"}

    async def publish(
        self, user: User, org_id: str, *, table_id: str, name: str, description: str | None,
        field_ids: list[str], row_filter: dict | None, listed: bool = True,
    ) -> TableShare:
        await self.assert_org_admin(user, org_id, "share tables with other organizations")
        table = await self.db.get(Table, table_id)
        if table is None or table.org_id != org_id:
            raise NotFoundError("Table not found in this organization")
        if table.share_subscription_id:
            raise ValidationError("This table is itself a copy of another organization's share; it can't be shared on.")
        name = (name or "").strip() or table.name
        share = TableShare(
            provider_org_id=org_id, table_id=table_id, name=name[:255],
            description=(description or "").strip() or None,
            field_ids=await self._validated_fields(table_id, field_ids),
            default_row_filter=validate_row_filter(row_filter, await self._columns_of(table_id)),
            listed=bool(listed), status="active", created_by=user.id,
        )
        self.db.add(share)
        await self.db.flush()
        await self._audit(org_id, EventType.SHARE_PUBLISHED, user.id, share.id,
                          {"name": share.name, "table": table.name, "columns": len(share.field_ids)})
        return share

    async def update_share(self, user: User, share_id: str, patch: dict) -> TableShare:
        share = await self.get_share(share_id)
        await self.assert_org_admin(user, share.provider_org_id, "edit this share")
        if share.status != "active":
            raise ConflictError("This share is retired.")
        if "name" in patch and (patch["name"] or "").strip():
            share.name = patch["name"].strip()[:255]
        if "description" in patch:
            share.description = (patch["description"] or "").strip() or None
        if "listed" in patch and patch["listed"] is not None:
            share.listed = bool(patch["listed"])
        if "default_row_filter" in patch:
            share.default_row_filter = validate_row_filter(patch["default_row_filter"], await self._columns_of(share.table_id))
        if patch.get("field_ids") is not None:
            new_ids = await self._validated_fields(share.table_id, patch["field_ids"])
            old_ids = list(share.field_ids or [])
            share.field_ids = new_ids
            await self.db.flush()
            if set(new_ids) != set(old_ids):
                await self._apply_column_change(share, old_ids, new_ids)
        await self.db.flush()
        await self._audit(share.provider_org_id, EventType.SHARE_UPDATED, user.id, share.id,
                          {k: v for k, v in patch.items() if k != "default_row_filter"})
        return share

    async def retire_share(self, user: User, share_id: str) -> TableShare:
        share = await self.get_share(share_id)
        await self.assert_org_admin(user, share.provider_org_id, "retire this share")
        subs = (await self.db.execute(
            select(TableShareSubscription).where(
                TableShareSubscription.share_id == share.id,
                TableShareSubscription.status.in_(OPEN_SUB_STATUSES),
            )
        )).scalars().all()
        for sub in subs:
            if sub.status == "active":
                await self._end(sub, "revoked", user, "The share was retired.")
            else:
                sub.status, sub.decided_by, sub.decided_at = "rejected", user.id, datetime.utcnow()
                sub.decision_note = "The share was retired."
        share.status = "retired"
        await self.db.flush()
        await self._maybe_drop_capture(share.table_id)
        await self._audit(share.provider_org_id, EventType.SHARE_RETIRED, user.id, share.id, {"name": share.name})
        return share

    # ── Subscriber: request / unsubscribe / resync ──────────────────────────

    async def request(self, user: User, subscriber_org_id: str, share_id: str, note: str | None) -> TableShareSubscription:
        await self.assert_org_admin(user, subscriber_org_id, "subscribe to shared tables")
        share = await self.get_share(share_id)
        if share.status != "active" or not share.listed:
            raise NotFoundError("Share not found")
        if share.provider_org_id == subscriber_org_id:
            raise ValidationError("An organization can't subscribe to its own share.")
        open_ = (await self.db.execute(
            select(TableShareSubscription.id).where(
                TableShareSubscription.share_id == share.id,
                TableShareSubscription.subscriber_org_id == subscriber_org_id,
                TableShareSubscription.status.in_(OPEN_SUB_STATUSES),
            )
        )).scalar_one_or_none()
        if open_:
            raise PikeException(code="SHARE_ALREADY_REQUESTED",
                                message="This organization already has a request or subscription for this share.",
                                status_code=409)
        sub = TableShareSubscription(
            share_id=share.id, subscriber_org_id=subscriber_org_id, status="pending",
            note=(note or "").strip() or None, requested_by=user.id,
        )
        self.db.add(sub)
        await self.db.flush()
        subscriber = await self._org(subscriber_org_id)
        await self._audit(subscriber_org_id, EventType.SHARE_REQUESTED, user.id, sub.id, {"share": share.name})
        await self._audit(share.provider_org_id, EventType.SHARE_REQUESTED, user.id, sub.id,
                          {"share": share.name, "from": subscriber.name})
        await self._notify_admins(share.provider_org_id, f"{subscriber.name} requests '{share.name}'",
                                  f"{user.email} asked for your shared table '{share.name}'."
                                  + (f" Note: {sub.note}" if sub.note else "")
                                  + " Approve or reject it under Shared data.")
        return sub

    async def unsubscribe(self, user: User, sub_id: str) -> TableShareSubscription:
        sub = await self.get_sub(sub_id)
        await self.assert_org_admin(user, sub.subscriber_org_id, "unsubscribe")
        if sub.status == "pending":
            sub.status, sub.decided_by, sub.decided_at = "ended", user.id, datetime.utcnow()
            await self.db.flush()
            return sub
        if sub.status != "active":
            raise ConflictError(f"This subscription is already {sub.status}.")
        await self._end(sub, "ended", user, "Unsubscribed.")
        return sub

    async def resync(self, user: User, sub_id: str) -> TableShareSubscription:
        sub = await self.get_sub(sub_id)
        share = await self.get_share(sub.share_id)
        if not (await self.is_org_admin(user, sub.subscriber_org_id) or await self.is_org_admin(user, share.provider_org_id)):
            raise ForbiddenError("Only the owners and admins of either organization can resync.")
        if sub.status != "active":
            raise ConflictError(f"This subscription is {sub.status}.")
        sub.needs_full_sync = True
        await self.db.flush()
        await self._sync_now(sub)
        return sub

    async def end_for_deleted_replica(self, table: Table, actor_id: str | None) -> None:
        """`TableService.delete_table` on a replica: the subscription ends; the
        table itself is about to be dropped, so there is nothing to purge."""
        sub = await self.db.get(TableShareSubscription, table.share_subscription_id)
        table.share_subscription_id = None
        if sub is not None and sub.status in OPEN_SUB_STATUSES:
            sub.status, sub.decided_at = "ended", datetime.utcnow()
            sub.decided_by = actor_id
            sub.decision_note = "The copy was deleted."
            share = await self.db.get(TableShare, sub.share_id)
            await self.db.flush()
            if share:
                await self._maybe_drop_capture(share.table_id)
        await self.db.flush()

    # ── Provider: decide ────────────────────────────────────────────────────

    async def approve(self, user: User, sub_id: str, row_filter: dict | None = None,
                      use_default_filter: bool = True) -> TableShareSubscription:
        sub = await self.get_sub(sub_id)
        share = await self.get_share(sub.share_id)
        await self.assert_org_admin(user, share.provider_org_id, "approve requests for this share")
        if sub.status != "pending":
            raise ConflictError(f"This request is already {sub.status}.")
        if share.status != "active":
            raise ConflictError("This share is retired.")
        columns = await self._columns_of(share.table_id)
        sub.row_filter = (validate_row_filter(row_filter, columns) if row_filter
                          else (share.default_row_filter if use_default_filter else None))
        await self._ensure_capture(share)
        await self._build_replica(sub, share)
        sub.status, sub.decided_by, sub.decided_at = "active", user.id, datetime.utcnow()
        sub.needs_full_sync, sub.last_seq, sub.last_error = True, 0, None
        await self.db.flush()
        await self._sync_now(sub)
        provider = await self._org(share.provider_org_id)
        await self._audit(share.provider_org_id, EventType.SHARE_APPROVED, user.id, sub.id, {"share": share.name})
        await self._audit(sub.subscriber_org_id, EventType.SHARE_APPROVED, user.id, sub.id,
                          {"share": share.name, "from": provider.name})
        await self._notify_user(sub.requested_by, f"'{share.name}' from {provider.name} approved",
                                f"Your organization now has a read-only copy of '{share.name}', kept in sync.",
                                org_id=sub.subscriber_org_id)
        return sub

    async def reject(self, user: User, sub_id: str, note: str) -> TableShareSubscription:
        note = (note or "").strip()
        if not note:
            raise ValidationError("Say why — the requester sees this note.")
        sub = await self.get_sub(sub_id)
        share = await self.get_share(sub.share_id)
        await self.assert_org_admin(user, share.provider_org_id, "reject requests for this share")
        if sub.status != "pending":
            raise ConflictError(f"This request is already {sub.status}.")
        sub.status, sub.decided_by, sub.decided_at, sub.decision_note = "rejected", user.id, datetime.utcnow(), note
        await self.db.flush()
        provider = await self._org(share.provider_org_id)
        for org_id in (share.provider_org_id, sub.subscriber_org_id):
            await self._audit(org_id, EventType.SHARE_REJECTED, user.id, sub.id, {"share": share.name, "note": note})
        await self._notify_user(sub.requested_by, f"'{share.name}' from {provider.name} rejected", note,
                                org_id=sub.subscriber_org_id)
        return sub

    async def revoke(self, user: User, sub_id: str, note: str | None) -> TableShareSubscription:
        sub = await self.get_sub(sub_id)
        share = await self.get_share(sub.share_id)
        await self.assert_org_admin(user, share.provider_org_id, "revoke this subscription")
        if sub.status != "active":
            raise ConflictError(f"This subscription is {sub.status}.")
        await self._end(sub, "revoked", user, (note or "").strip() or "Access was revoked.")
        return sub

    # ── Internals ───────────────────────────────────────────────────────────

    async def _sync_now(self, sub: TableShareSubscription) -> None:
        from app.services.share_sync_service import ShareSyncService
        await ShareSyncService(self.db).sync(sub)

    async def _ensure_capture(self, share: TableShare) -> None:
        from app.db.routing import engine_for_org
        from app.services.share_provisioning import ensure_capture
        table = await self.db.get(Table, share.table_id)
        await ensure_capture(await engine_for_org(self.db, share.provider_org_id), table.physical_table_name, table.id)

    async def _maybe_drop_capture(self, table_id: str) -> None:
        """No active subscription left on any share of this table: stop logging."""
        from app.db.routing import engine_for_org
        from app.services.share_provisioning import drop_capture
        active = (await self.db.execute(
            select(func.count()).select_from(TableShareSubscription)
            .join(TableShare, TableShare.id == TableShareSubscription.share_id)
            .where(TableShare.table_id == table_id, TableShareSubscription.status == "active")
        )).scalar()
        if active:
            return
        table = await self.db.get(Table, table_id)
        if table is not None:
            await drop_capture(await engine_for_org(self.db, table.org_id), table.physical_table_name, table.id)

    async def _end(self, sub: TableShareSubscription, status: str, user: User | None, note: str) -> None:
        """Revoke / unsubscribe / retire: purge the replica's rows, keep the table."""
        share = await self.get_share(sub.share_id)
        sub.status, sub.decided_at, sub.decision_note = status, datetime.utcnow(), note
        if user is not None:
            sub.decided_by = user.id
        sub.lease_until = None
        await self.purge_replica(sub)
        sub.row_count = 0
        await self.db.flush()
        await self._maybe_drop_capture(share.table_id)
        event = EventType.SHARE_REVOKED if status == "revoked" else EventType.SHARE_ENDED
        for org_id in (share.provider_org_id, sub.subscriber_org_id):
            await self._audit(org_id, event, user.id if user else None, sub.id, {"share": share.name, "note": note})
        if status == "revoked":
            provider = await self._org(share.provider_org_id)
            await self._notify_admins(sub.subscriber_org_id, f"'{share.name}' from {provider.name} was revoked",
                                      f"{note} The copy's rows were removed; the table stays, empty.")

    async def purge_replica(self, sub: TableShareSubscription) -> None:
        from sqlalchemy import text
        from app.db.routing import data_db
        from app.services.provisioning_service import _validate_ident
        from app.services.share_provisioning import allow_sync_writes

        table = await self.db.get(Table, sub.replica_table_id) if sub.replica_table_id else None
        if table is None:
            return
        phys = _validate_ident(table.physical_table_name, allow_qualified=True, label="table name")
        ddb = await data_db(self.db, sub.subscriber_org_id)
        await allow_sync_writes(ddb)
        await ddb.execute(text(f"DELETE FROM {phys}"))

    def _replica_field(self, f: Field, link_targets: dict[str, str]) -> dict:
        """A provider field as the replica's field definition.

        Lookup lists are org-scoped, so a lookup column arrives as text. A link
        to another provider table points at THIS org's replica of it when there
        is one, and is a plain value otherwise. User links stay — users are
        global. Defaults, fills and sequences are dropped: nothing writes here."""
        ftype = "text" if f.field_type == "lookup" else f.field_type
        link = dict(f.link_config) if isinstance(f.link_config, dict) else None
        if link:
            kind = link.get("kind") or ("table" if link.get("table_id") else None)
            if kind == "lookup":
                link = None
            elif kind == "table" or link.get("table_id"):
                target = link_targets.get(str(link.get("table_id") or f.related_table_id or ""))
                link = {**link, "table_id": target} if target else None
        return {
            "_eid": f.id, "name": f.name, "label": f.label, "field_type": ftype,
            "is_indexed": f.is_indexed, "is_readonly": True, "display_order": f.display_order,
            "link_config": link, "result_format": f.result_format,
        }

    async def _link_targets(self, subscriber_org_id: str, provider_org_id: str) -> dict[str, str]:
        """provider table id → this subscriber's replica of it (active only)."""
        rows = (await self.db.execute(
            select(TableShare.table_id, TableShareSubscription.replica_table_id)
            .join(TableShareSubscription, TableShareSubscription.share_id == TableShare.id)
            .where(TableShare.provider_org_id == provider_org_id,
                   TableShareSubscription.subscriber_org_id == subscriber_org_id,
                   TableShareSubscription.status == "active",
                   TableShareSubscription.replica_table_id.is_not(None))
        )).all()
        return {a: b for a, b in rows}

    async def _build_replica(self, sub: TableShareSubscription, share: TableShare) -> None:
        """The subscriber's read-only copy: same name (deduped), the shared
        columns, write-guard trigger. Reuses the model importer's table builder."""
        from app.db.routing import data_db, engine_for_org
        from app.services.org_service import OrgService
        from app.services.share_provisioning import ensure_replica_guard
        from app.services.table_transfer_service import TableTransferService

        provider_table = await self.db.get(Table, share.table_id)
        by_id = {f.id: f for f in await self.shareable_fields(share.table_id)}
        targets = await self._link_targets(sub.subscriber_org_id, share.provider_org_id)
        fields = [self._replica_field(by_id[fid], targets) for fid in share.field_ids if fid in by_id]

        org_id = sub.subscriber_org_id
        schema = await OrgService(self.db).ensure_org_schema(org_id)
        engine = await engine_for_org(self.db, org_id)
        tts = TableTransferService(self.db)
        used_bases = await tts._claimed_bases(org_id, schema, await data_db(self.db, org_id))
        used_names = set((await self.db.execute(select(Table.name).where(Table.org_id == org_id))).scalars().all())
        display_field = provider_table.display_field
        if display_field and display_field.lower() not in {f["name"].lower() for f in fields}:
            display_field = None
        eid_map: dict[str, str] = {}
        key = f"replica:{sub.id}"
        try:
            phys = await tts._create_table(
                org_id=org_id, schema=schema,
                td={"_eid": key, "name": provider_table.name, "display_name": provider_table.display_name,
                    "description": share.description or provider_table.description,
                    "display_field": display_field, "fields": fields},
                used_bases=used_bases, used_names=used_names, eid_map=eid_map, engine=engine,
            )
            errors = [i for i in tts.issues if i.get("severity") == "error"]
            if errors:
                raise PikeException(code="SHARE_REPLICA_FAILED",
                                    message="Could not build the copy: " + "; ".join(i["detail"] for i in errors),
                                    status_code=500)
            await ensure_replica_guard(engine, phys)
        except Exception:
            await tts.rollback_physical(engine)
            raise
        replica_id = eid_map[key]
        # Links onto a replica of another shared table resolve here, not in the importer.
        for fd in fields:
            target = (fd.get("link_config") or {}).get("table_id")
            if target:
                field = (await self.db.execute(
                    select(Field).where(Field.table_id == replica_id, Field.name == fd["name"])
                )).scalar_one_or_none()
                if field is not None:
                    field.related_table_id = target
        table = await self.db.get(Table, replica_id)
        table.share_subscription_id = sub.id
        sub.replica_table_id = replica_id
        await self.db.flush()

    async def _apply_column_change(self, share: TableShare, old_ids: list[str], new_ids: list[str]) -> None:
        """Columns added to a share appear in every replica (then a full
        resync fills them); columns taken out are dropped from them."""
        from app.db.routing import engine_for_org
        from app.services.provisioning_service import ProvisioningService
        from app.services.table_transfer_service import TableTransferService

        added = [f for f in new_ids if f not in old_ids]
        removed = [f for f in old_ids if f not in new_ids]
        by_id = {f.id: f for f in await self.shareable_fields(share.table_id)}
        removed_names = []
        for fid in removed:
            f = by_id.get(fid) or await self.db.get(Field, fid)
            if f is not None:
                removed_names.append(f.name)
        subs = (await self.db.execute(
            select(TableShareSubscription).where(
                TableShareSubscription.share_id == share.id, TableShareSubscription.status == "active",
            )
        )).scalars().all()
        for sub in subs:
            replica = await self.db.get(Table, sub.replica_table_id) if sub.replica_table_id else None
            if replica is None:
                continue
            engine = await engine_for_org(self.db, sub.subscriber_org_id)
            targets = await self._link_targets(sub.subscriber_org_id, share.provider_org_id)
            tts = TableTransferService(self.db)
            for fid in added:
                if fid in by_id:
                    await tts._create_field(replica.id, replica.physical_table_name, replica.name,
                                            {**self._replica_field(by_id[fid], targets), "_eid": f"replica:{sub.id}:{fid}"},
                                            {}, engine)
            for name in removed_names:
                field = (await self.db.execute(
                    select(Field).where(Field.table_id == replica.id, Field.name == name)
                )).scalar_one_or_none()
                if field is not None:
                    await self.db.delete(field)
                    await self.db.flush()
                    try:
                        await ProvisioningService(self.db).drop_column(replica.physical_table_name, name.lower())
                    except Exception as exc:  # noqa: BLE001 — metadata is gone; the column is inert
                        logger.warning("share_replica_drop_column_failed", table=replica.physical_table_name, error=str(exc))
            sub.needs_full_sync = True
            if removed_names:
                await self._notify_admins(sub.subscriber_org_id, f"'{share.name}' changed",
                                          f"These columns are no longer shared and were removed from your copy: {', '.join(removed_names)}.")
        await self.db.flush()

    async def _audit(self, org_id: str, event: str, actor_id: str | None, resource_id: str, after: dict) -> None:
        await emit_event(db=self.db, org_id=org_id, event_category=EventCategory.ADMIN, event_type=event,
                         actor_id=actor_id, resource_type="table_share", resource_id=resource_id, after=after)

    async def _notify_user(self, user_id: str | None, title: str, message: str, org_id: str | None = None) -> None:
        if not user_id:
            return
        from app.db.routing import data_db
        from app.models.notification import Notification
        # Notifications live on an org's shard; the user's org here is whichever
        # org the event concerns — find one they belong to.
        if org_id is None:
            org_id = (await self.db.execute(
                select(OrgMembership.org_id).where(OrgMembership.user_id == user_id).limit(1)
            )).scalar_one_or_none()
        if org_id is None:
            return
        try:
            (await data_db(self.db, org_id)).add(Notification(user_id=user_id, title=title[:255], message=message[:4000]))
        except Exception as exc:  # noqa: BLE001 — a missed bell must not undo the decision
            logger.warning("share_notify_failed", error=str(exc))

    async def _notify_admins(self, org_id: str, title: str, message: str) -> None:
        admins = (await self.db.execute(
            select(OrgMembership.user_id).where(OrgMembership.org_id == org_id,
                                                OrgMembership.role.in_(("owner", "admin")))
        )).scalars().all()
        for uid in admins:
            await self._notify_user(uid, title, message, org_id=org_id)
