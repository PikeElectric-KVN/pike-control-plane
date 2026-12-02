"""Query PostgreSQL information_schema to return column metadata for a physical table.

Row layout (matches the old PRAGMA table_info positional convention):
  row[0]  cid          (ordinal, 0-based)
  row[1]  name         (column name)
  row[2]  type         (SQL type string)
  row[3]  notnull      (1 = NOT NULL)
  row[4]  dflt_value   (default expression or None)
  row[5]  pk           (1 = part of primary key)
"""
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ── Request-scoped catalog cache ──────────────────────────────────────────────
#
# Catalog lookups sit on the hot path: `table_column_info` runs per table on the
# AI routes, and record_service calls `_get_physical_column_types` +
# `_get_physical_columns` on EVERY write — so a CSV import pays two
# information_schema queries per row. Caching them on `Session.info` makes that
# one query per table per request.
#
# DANGER: this platform issues DDL at request time (that is why both statement
# caches are off in app/db/session.py). A stale column list is the same class of
# bug those settings exist to prevent — e.g. record_service.bulk_import calls
# ProvisioningService.add_column mid-request and then writes rows. Every DDL path
# MUST call invalidate() for the table it touched. ProvisioningService does this
# in its instance methods; its `*_safe` static variants run on their own engine
# connection with no session, so THEIR CALLERS invalidate instead.
_CATALOG_MEMO = "_catalog_memo"


def invalidate_catalog_cache(db: AsyncSession, physical_table_name: str | None = None) -> None:
    """Drop cached catalog info. Pass a table name to scope it, or None for all."""
    cache = db.info.get(_CATALOG_MEMO)
    if not cache:
        return
    if physical_table_name is None:
        cache.clear()
        return
    for key in [k for k in cache if k[1] == physical_table_name]:
        del cache[key]


async def catalog_memo(db: AsyncSession, kind: str, physical_table_name: str, factory):
    """Memoize `factory()` per (kind, table) for the life of this session."""
    cache = db.info.setdefault(_CATALOG_MEMO, {})
    key = (kind, physical_table_name)
    if key in cache:
        return cache[key]
    value = await factory()
    cache[key] = value
    return value


async def table_column_info(db: AsyncSession, physical_table_name: str) -> list:
    """Cached wrapper — see `_table_column_info_uncached` for the query."""
    return await catalog_memo(
        db, "column_info", physical_table_name,
        lambda: _table_column_info_uncached(db, physical_table_name),
    )


async def _table_column_info_uncached(db: AsyncSession, physical_table_name: str) -> list:
    """Return column info rows for a physical table.

    `physical_table_name` may be either a bare name (legacy `tbl_{uuid}` in
    `public`) or a schema-qualified `schema.table` (new per-app schemas).
    Split it so the information_schema lookup targets the right schema.
    """
    if "." in physical_table_name:
        schema_name, tname = physical_table_name.split(".", 1)
    else:
        schema_name, tname = "public", physical_table_name
    result = await db.execute(
        text("""
            SELECT
                (c.ordinal_position - 1)::int                           AS cid,
                c.column_name                                           AS name,
                c.udt_name                                              AS type,
                CASE WHEN c.is_nullable = 'NO' THEN 1 ELSE 0 END       AS notnull,
                c.column_default                                        AS dflt_value,
                CASE WHEN pk.column_name IS NOT NULL THEN 1 ELSE 0 END  AS pk
            FROM information_schema.columns c
            LEFT JOIN (
                SELECT kcu.column_name
                FROM information_schema.table_constraints tc
                JOIN information_schema.key_column_usage kcu
                    ON tc.constraint_name = kcu.constraint_name
                    AND tc.table_schema   = kcu.table_schema
                WHERE tc.table_schema    = :sname
                  AND tc.table_name      = :tname
                  AND tc.constraint_type = 'PRIMARY KEY'
            ) pk ON pk.column_name = c.column_name
            WHERE c.table_schema = :sname
              AND c.table_name   = :tname
            ORDER BY c.ordinal_position
        """),
        {"sname": schema_name, "tname": tname},
    )
    return result.fetchall()
