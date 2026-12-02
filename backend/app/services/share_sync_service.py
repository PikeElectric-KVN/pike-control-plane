"""Keeps every subscriber's replica of a shared table in step with the provider.

The provider's table carries a capture trigger that logs each change into its
org's `_pike_share_changes` (see `share_provisioning`). For each active
subscription this:

* **full sync** (first time, after a TRUNCATE, after the log was pruned past
  it, after a column change, nightly): note the log head `S`, copy every
  provider row passing the subscription's row filter — shared columns only —
  upsert it into the replica, delete replica rows that are no longer there,
  then remember `S`;
* **incremental sync**: read log entries past `last_seq`, re-read just those
  rows from the provider through the same projection and filter, upsert the
  ones that still match, delete the rest (deleted at the source, or edited out
  of the filter), advance `last_seq`.

Writes go to the subscriber's shard only, with the replica's write guard
opened for the transaction (`allow_sync_writes`); the provider is only read.
Re-applying a batch is harmless, so `last_seq` advancing after the commit gives
at-least-once delivery without a two-phase commit.

`sync_due()` is one pass of the background runner — the loop calls it every
few seconds, and tests call it directly.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import structlog
from sqlalchemy import String, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.field import Field
from app.models.share import TableShare, TableShareSubscription
from app.models.table import Table
from app.services.provisioning_service import _validate_ident
from app.services.share_provisioning import allow_sync_writes, change_log

logger = structlog.get_logger()

SYSTEM_COLUMNS = ("id", "created_at", "updated_at", "created_by", "created_on", "updated_by", "updated_on")
PAGE = 2000
LOG_BATCH = 5000
POLL_SECONDS = 10
LEASE_SECONDS = 300
LOG_MAX_AGE = timedelta(days=7)
PRUNE_EVERY = timedelta(minutes=10)


def _ids_param(name: str = "ids"):
    return bindparam(name, type_=ARRAY(String))


class _Ctx:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class ShareSyncService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db  # CONTROL session

    async def _physical_columns(self, session: AsyncSession, physical: str) -> set[str]:
        schema, base = physical.split(".", 1)
        rows = (await session.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = :s AND table_name = :t"
        ), {"s": schema, "t": base})).scalars().all()
        return {r.lower() for r in rows}

    async def _context(self, sub: TableShareSubscription) -> _Ctx | None:
        from app.api.routes.records import _build_rls_where
        from app.db.routing import data_db

        share = await self.db.get(TableShare, sub.share_id)
        provider = await self.db.get(Table, share.table_id) if share else None
        replica = await self.db.get(Table, sub.replica_table_id) if sub.replica_table_id else None
        if share is None or provider is None or replica is None:
            return None
        src = await data_db(self.db, share.provider_org_id)
        dst = await data_db(self.db, sub.subscriber_org_id)

        names = (await self.db.execute(
            select(Field.name).where(Field.id.in_(share.field_ids or []))
        )).scalars().all()
        wanted = list(SYSTEM_COLUMNS) + [n.lower() for n in names]
        have = (await self._physical_columns(src, provider.physical_table_name)) & \
            (await self._physical_columns(dst, replica.physical_table_name))
        cols = [_validate_ident(c, label="column name") for c in dict.fromkeys(wanted) if c in have]
        if "id" not in cols:
            raise RuntimeError("The shared table has no id column")

        where, params = "TRUE", {}
        if sub.row_filter:
            built = _build_rls_where(sub.row_filter, user_id="", key_prefix="shf")
            if built is None:
                # A filter that no longer compiles must not widen to "everything".
                where = "FALSE"
            else:
                where, params = built

        return _Ctx(
            share=share, provider=provider, replica=replica, src=src, dst=dst,
            src_phys=_validate_ident(provider.physical_table_name, allow_qualified=True, label="table name"),
            dst_phys=_validate_ident(replica.physical_table_name, allow_qualified=True, label="table name"),
            log=change_log(provider.physical_table_name.split(".", 1)[0]),
            cols=cols, col_sql=", ".join(f'"{c}"' for c in cols), where=where, params=params,
        )

    async def sync(self, sub: TableShareSubscription) -> dict:
        """Bring one subscription up to date. Joins the caller's transaction."""
        if sub.status != "active" or not sub.replica_table_id:
            return {"skipped": True}
        ctx = await self._context(sub)
        if ctx is None:
            return {"skipped": True}
        await allow_sync_writes(ctx.dst)
        if sub.needs_full_sync:
            stats = await self._full(ctx, sub)
        else:
            stats = await self._incremental(ctx, sub)
            if stats.get("full"):
                stats = await self._full(ctx, sub)
        sub.row_count = (await ctx.dst.execute(text(f"SELECT count(*) FROM {ctx.dst_phys}"))).scalar() or 0
        sub.last_synced_at = datetime.utcnow()
        sub.last_error, sub.failing_since = None, None
        return stats

    async def _log_head(self, ctx: _Ctx) -> int:
        exists = (await ctx.src.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": ctx.log})).scalar()
        if not exists:
            return 0
        return (await ctx.src.execute(
            text(f"SELECT COALESCE(MAX(seq), 0) FROM {ctx.log} WHERE table_id = :t"), {"t": ctx.provider.id}
        )).scalar() or 0

    async def _upsert(self, ctx: _Ctx, rows: list[dict]) -> None:
        if not rows:
            return
        updates = ", ".join(f'"{c}" = EXCLUDED."{c}"' for c in ctx.cols if c != "id")
        values = ", ".join(f":{c}" for c in ctx.cols)
        sql = f"INSERT INTO {ctx.dst_phys} ({ctx.col_sql}) VALUES ({values}) ON CONFLICT (id) DO " + (
            f"UPDATE SET {updates}" if updates else "NOTHING"
        )
        await ctx.dst.execute(text(sql), [{c: r.get(c) for c in ctx.cols} for r in rows])

    async def _delete(self, ctx: _Ctx, ids: list[str]) -> None:
        for i in range(0, len(ids), PAGE):
            await ctx.dst.execute(
                text(f"DELETE FROM {ctx.dst_phys} WHERE id = ANY(:ids)").bindparams(_ids_param()),
                {"ids": ids[i:i + PAGE]},
            )

    async def _full(self, ctx: _Ctx, sub: TableShareSubscription) -> dict:
        head = await self._log_head(ctx)
        seen: set[str] = set()
        after = ""
        while True:
            rows = (await ctx.src.execute(text(
                f"SELECT {ctx.col_sql} FROM {ctx.src_phys} WHERE ({ctx.where}) AND id > :after "
                f"ORDER BY id LIMIT {PAGE}"
            ), {**ctx.params, "after": after})).mappings().all()
            if not rows:
                break
            batch = [dict(r) for r in rows]
            await self._upsert(ctx, batch)
            seen.update(str(r["id"]) for r in batch)
            after = str(batch[-1]["id"])
            if len(batch) < PAGE:
                break
        existing = (await ctx.dst.execute(text(f"SELECT id FROM {ctx.dst_phys}"))).scalars().all()
        gone = [str(i) for i in existing if str(i) not in seen]
        await self._delete(ctx, gone)
        sub.last_seq, sub.needs_full_sync = head, False
        return {"full": True, "copied": len(seen), "deleted": len(gone)}

    async def _incremental(self, ctx: _Ctx, sub: TableShareSubscription) -> dict:
        exists = (await ctx.src.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": ctx.log})).scalar()
        if not exists:
            return {"applied": 0}
        applied = 0
        while True:
            entries = (await ctx.src.execute(text(
                f"SELECT seq, record_id, op FROM {ctx.log} WHERE table_id = :t AND seq > :last "
                f"ORDER BY seq LIMIT {LOG_BATCH}"
            ), {"t": ctx.provider.id, "last": sub.last_seq})).all()
            if not entries:
                break
            if any(op == "t" for _, _, op in entries):
                return {"full": True}
            ids = list(dict.fromkeys(str(rid) for _, rid, _ in entries if rid))
            for i in range(0, len(ids), PAGE):
                chunk = ids[i:i + PAGE]
                rows = (await ctx.src.execute(
                    text(f"SELECT {ctx.col_sql} FROM {ctx.src_phys} WHERE ({ctx.where}) AND id = ANY(:ids)")
                    .bindparams(_ids_param()),
                    {**ctx.params, "ids": chunk},
                )).mappings().all()
                batch = [dict(r) for r in rows]
                await self._upsert(ctx, batch)
                present = {str(r["id"]) for r in batch}
                await self._delete(ctx, [x for x in chunk if x not in present])
            applied += len(entries)
            sub.last_seq = max(seq for seq, _, _ in entries)
            if len(entries) < LOG_BATCH:
                break
        return {"applied": applied}


# ── Background runner ─────────────────────────────────────────────────────────

_task: asyncio.Task | None = None
_last_prune: datetime | None = None


async def sync_due(limit: int = 20) -> int:
    """One pass: claim due subscriptions (lease + SKIP LOCKED, so every backend
    instance can run this), sync each in its own transaction, record failures.
    Returns how many were synced."""
    from app.db.routing import control_session

    now = datetime.utcnow()
    async with control_session() as db:
        ids = (await db.execute(
            select(TableShareSubscription.id)
            .where(TableShareSubscription.status == "active",
                   (TableShareSubscription.lease_until.is_(None)) | (TableShareSubscription.lease_until < now))
            .order_by(TableShareSubscription.last_synced_at.asc().nulls_first())
            .limit(limit).with_for_update(skip_locked=True)
        )).scalars().all()
        for sid in ids:
            sub = await db.get(TableShareSubscription, sid)
            sub.lease_until = now + timedelta(seconds=LEASE_SECONDS)

    done = 0
    for sid in ids:
        try:
            async with control_session() as db:
                sub = await db.get(TableShareSubscription, sid)
                if sub is not None:
                    await ShareSyncService(db).sync(sub)
                    sub.lease_until = None
            done += 1
        except Exception as exc:  # noqa: BLE001 — one bad subscription must not stop the rest
            logger.warning("share_sync_failed", subscription_id=sid, error=str(exc))
            await _record_failure(sid, exc)
    return done


async def _record_failure(sub_id: str, exc: Exception) -> None:
    from app.audit.emitter import emit_event
    from app.audit.events import EventCategory, EventType
    from app.db.routing import control_session

    try:
        async with control_session() as db:
            sub = await db.get(TableShareSubscription, sub_id)
            if sub is None:
                return
            first = sub.failing_since is None
            sub.last_error = f"{type(exc).__name__}: {exc}"[:2000]
            sub.failing_since = sub.failing_since or datetime.utcnow()
            # Back off: retry after the lease rather than every poll.
            sub.lease_until = datetime.utcnow() + timedelta(seconds=60)
            if first:
                await emit_event(db=db, org_id=sub.subscriber_org_id, event_category=EventCategory.ADMIN,
                                 event_type=EventType.SHARE_SYNC_FAILED, resource_type="table_share",
                                 resource_id=sub.id, after={"error": sub.last_error}, status="failure")
    except Exception as inner:  # noqa: BLE001
        logger.warning("share_sync_failure_not_recorded", subscription_id=sub_id, error=str(inner))


async def prune_logs() -> None:
    """Drop log entries every active subscription has consumed, and anything
    older than LOG_MAX_AGE — marking subscriptions that had not consumed those
    for a full resync."""
    from app.db.routing import control_session, data_db

    async with control_session() as db:
        rows = (await db.execute(
            select(TableShare.table_id, TableShareSubscription)
            .join(TableShareSubscription, TableShareSubscription.share_id == TableShare.id)
            .where(TableShareSubscription.status == "active")
        )).all()
        by_table: dict[str, list[TableShareSubscription]] = {}
        for table_id, sub in rows:
            by_table.setdefault(table_id, []).append(sub)
        for table_id, subs in by_table.items():
            table = await db.get(Table, table_id)
            if table is None:
                continue
            log = change_log(table.physical_table_name.split(".", 1)[0])
            src = await data_db(db, table.org_id)
            if not (await src.execute(text("SELECT to_regclass(:n) IS NOT NULL"), {"n": log})).scalar():
                continue
            consumed = min(s.last_seq for s in subs)
            await src.execute(text(f"DELETE FROM {log} WHERE table_id = :t AND seq <= :s"),
                              {"t": table_id, "s": consumed})
            cutoff = datetime.utcnow() - LOG_MAX_AGE
            old_head = (await src.execute(
                text(f"SELECT MAX(seq) FROM {log} WHERE table_id = :t AND at < :c"), {"t": table_id, "c": cutoff}
            )).scalar()
            if old_head:
                await src.execute(text(f"DELETE FROM {log} WHERE table_id = :t AND seq <= :s"),
                                  {"t": table_id, "s": old_head})
                for s in subs:
                    if s.last_seq < old_head:
                        s.needs_full_sync = True


async def mark_all_for_reconcile() -> None:
    """Nightly: every active subscription gets a full resync, which repairs any
    replica that drifted for whatever reason."""
    from sqlalchemy import update
    from app.db.routing import control_session

    async with control_session() as db:
        await db.execute(update(TableShareSubscription)
                         .where(TableShareSubscription.status == "active")
                         .values(needs_full_sync=True))


async def _poll_loop() -> None:
    global _last_prune
    while True:
        try:
            await sync_due()
            if _last_prune is None or datetime.utcnow() - _last_prune > PRUNE_EVERY:
                await prune_logs()
                _last_prune = datetime.utcnow()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("share_sync_loop_error", error=str(exc))
        await asyncio.sleep(POLL_SECONDS)


async def start() -> None:
    global _task
    _task = asyncio.create_task(_poll_loop())


async def stop() -> None:
    global _task
    if _task and not _task.done():
        _task.cancel()
        try:
            await _task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    _task = None
