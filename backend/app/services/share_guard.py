"""Friendly refusals for shared tables.

A replica (a subscriber org's copy of another org's shared table) is read-only
for everyone: its rows and schema come only from the share. The database
enforces that with a trigger (`share_provisioning.ensure_replica_guard`) on
every path; these checks run first on the paths users actually hit, so the
error says what to do instead of surfacing a Postgres exception.

On the provider side, a column a share sends out cannot be deleted or retyped
until it is taken out of every share — subscribers' apps depend on it.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException


class ReplicaReadOnlyError(PikeException):
    def __init__(self, what: str = "change"):
        super().__init__(
            code="SHARED_TABLE_READ_ONLY",
            message=(
                f"You can't {what} here: this table is a read-only copy of a table another "
                "organization shares. Ask that organization to change it at the source."
            ),
            status_code=403,
        )


def assert_table_not_replica(table, what: str = "change this table") -> None:
    if table is not None and getattr(table, "share_subscription_id", None):
        raise ReplicaReadOnlyError(what)


async def is_replica(db: AsyncSession, table_id: str) -> bool:
    from app.models.table import Table
    sid = (await db.execute(
        select(Table.share_subscription_id).where(Table.id == table_id)
    )).scalar_one_or_none()
    return bool(sid)


async def assert_not_replica(db: AsyncSession, table_id: str, what: str = "change this table") -> None:
    if await is_replica(db, table_id):
        raise ReplicaReadOnlyError(what)


async def replica_ids(db: AsyncSession, table_ids) -> set[str]:
    from app.models.table import Table
    ids = [t for t in (table_ids or []) if t]
    if not ids:
        return set()
    rows = (await db.execute(
        select(Table.id).where(Table.id.in_(ids), Table.share_subscription_id.is_not(None))
    )).scalars().all()
    return set(rows)


async def assert_field_not_shared(db: AsyncSession, field_id: str, what: str) -> None:
    """Refuse to delete or retype a column that an active share sends out."""
    from app.models.share import TableShare
    shares = (await db.execute(
        select(TableShare.name, TableShare.field_ids).where(TableShare.status == "active")
    )).all()
    names = [name for name, fids in shares if field_id in (fids or [])]
    if names:
        raise PikeException(
            code="FIELD_SHARED",
            message=(
                f"You can't {what}: other organizations receive it through "
                f"{', '.join(repr(n) for n in names)}. Remove it from "
                f"{'that share' if len(names) == 1 else 'those shares'} first."
            ),
            status_code=409,
        )
