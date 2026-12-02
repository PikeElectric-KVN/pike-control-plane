"""move physical tables from per-app schemas into one per-org schema

Apps used to own a Postgres schema each (`app_{slug}_{shortid}`, migration 073),
and apps older than that kept their tables in `public` as `tbl_{uuid}`. The org
is the real tenancy boundary — apps inside one org are meant to share tables
via `app_tables` — so every physical table now lives in a single per-org schema
`org_{slug}_{shortid}` under a plain slug name.

This migration:
  1. adds `orgs.db_schema` and provisions one schema per org
  2. `SET SCHEMA` + `RENAME` every row in `tables` into it, deduping names
     across the whole org (two apps that both had `customers` become
     `customers` and `customers_2`)
  3. renames the derived `idx_*` / `uq_*` indexes to match the new table name,
     because ProvisioningService._index_name() derives them from the CURRENT
     physical name and would otherwise lose track of them
  4. drops the now-empty `app_*` schemas
  5. drops `apps.db_schema` (every app in an org shares one schema, so the
     old UNIQUE constraint on that column is no longer satisfiable)

RBAC is untouched: it is enforced entirely from `roles` / `app_memberships` /
`permission_grants` in Python, and the app boundary stays `tables.owner_app_id`.

Takes ACCESS EXCLUSIVE on every user table — run it in a maintenance window,
not a rolling deploy.

Revision ID: 191
Revises: 190
"""
import logging
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "191"
down_revision: Union[str, None] = "190"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Naming helpers are copied rather than imported from app.services._naming: a
# migration describes the database at THIS revision and must not change meaning
# later because the service's slug rules were tweaked.
PG_MAX_IDENT = 63
_RESERVED_SCHEMAS = {"public", "pg_catalog", "information_schema", "pg_toast"}
# Anything we interpolate into DDL must match this. Everything here is produced
# by _slugify() or read back from pg_catalog, so a non-match is a bug.
_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str, label: str = "identifier") -> str:
    if not isinstance(name, str) or not _SAFE_IDENT.fullmatch(name) or len(name) > PG_MAX_IDENT:
        raise ValueError(f"Refusing to build DDL with unsafe {label}: {name!r}")
    return name


def _slugify(name: str, *, max_len: int = PG_MAX_IDENT, fallback: str = "x") -> str:
    s = (name or "").strip().lower()
    s = re.sub(r"[^a-z0-9]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = fallback
    if s[0].isdigit():
        s = f"_{s}"
    return s[:max_len]


def _org_schema_name(org_slug: str, org_id: str) -> str:
    shortid = (org_id or "").replace("-", "")[:6].lower() or "000000"
    slug = _slugify(org_slug, max_len=PG_MAX_IDENT - 4 - 1 - len(shortid), fallback="org")
    name = f"org_{slug}_{shortid}"
    return f"org_x_{shortid}" if name in _RESERVED_SCHEMAS else name


def _unique_table_name(base: str, existing: set[str]) -> str:
    if base not in existing:
        return base
    n = 2
    while True:
        candidate = f"{base[: PG_MAX_IDENT - len(str(n)) - 1]}_{n}"
        if candidate not in existing:
            return candidate
        n += 1


def _split(physical: str) -> tuple[str, str]:
    """`schema.table` → (schema, table); a bare name is a legacy `public` table."""
    if "." in physical:
        schema, table = physical.split(".", 1)
        return schema, table
    return "public", physical


def _index_names(conn, schema: str, table: str) -> list[str]:
    """Every index on `schema.table`, primary key included."""
    rows = conn.execute(sa.text("""
        SELECT i.relname
        FROM pg_index x
        JOIN pg_class t ON t.oid = x.indrelid
        JOIN pg_class i ON i.oid = x.indexrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = :schema AND t.relname = :table
        ORDER BY i.relname
    """), {"schema": schema, "table": table}).fetchall()
    return [r[0] for r in rows if r[0]]


def _final_index_name(original: str, old_base: str, new_base: str) -> str:
    """What an index should be called once its table becomes `new_base`.

    `ProvisioningService._index_name()` derives `idx_{table}_{col}` /
    `uq_{table}_{col}` from the table's CURRENT physical name, so those two
    have to track the rename or a later drop_column()/apply_column_indexing()
    misses the real index and builds a duplicate beside it. `{table}_pkey` is
    not derived anywhere, but it is renamed too so that two same-named tables
    merging into one org schema do not both want `projects_pkey`.
    """
    if original == old_base:
        return new_base[:PG_MAX_IDENT]
    m = re.match(rf"^(idx|uq)_{re.escape(old_base)}_(.+)$", original)
    if m:
        return f"{m.group(1)}_{new_base}_{m.group(2)}"[:PG_MAX_IDENT]
    if original.startswith(f"{old_base}_"):
        # `{table}_pkey`, `{table}_key`, and anything else Postgres auto-named.
        return f"{new_base}{original[len(old_base):]}"[:PG_MAX_IDENT]
    return original[:PG_MAX_IDENT]


def _rename_index(conn, schema: str, old_name: str, new_name: str) -> bool:
    if old_name == new_name:
        return True
    try:
        with conn.begin_nested():
            conn.execute(sa.text(
                f'ALTER INDEX "{_ident(schema, "schema")}"."{_ident(old_name, "index")}" '
                f'RENAME TO "{_ident(new_name, "index")}"'
            ))
        return True
    except Exception as exc:
        log.warning("191: could not rename index %s.%s → %s: %s",
                    schema, old_name, new_name, exc)
        return False


def _migrate_org(conn, org_id: str, org_slug: str) -> str:
    org_schema = _org_schema_name(org_slug, org_id)
    _ident(org_schema, "schema")
    conn.execute(sa.text(f'CREATE SCHEMA IF NOT EXISTS "{org_schema}"'))

    tables = conn.execute(sa.text("""
        SELECT id, name, physical_table_name
        FROM tables
        WHERE org_id = :org
        ORDER BY created_at, id
    """), {"org": org_id}).fetchall()

    # Seed from what is ALREADY in the org schema, not just from rows this loop
    # has placed. Two apps in one org routinely hold same-named tables (that is
    # the whole reason this migration dedupes), and a partially-populated org
    # schema — a re-run, or a relation with no `tables` row — must not be
    # treated as free space.
    claimed: set[str] = {
        r[0] for r in conn.execute(sa.text("""
            SELECT c.relname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
        """), {"schema": org_schema}).fetchall()
    }

    for table_id, table_name, physical in tables:
        if not physical:
            continue
        src_schema, src_table = _split(physical)
        if src_schema == org_schema:
            # Already migrated (re-run, or created after this revision).
            claimed.add(src_table)
            continue

        exists = conn.execute(
            sa.text("SELECT to_regclass(:q)"), {"q": f'"{src_schema}"."{src_table}"'}
        ).scalar()
        if exists is None:
            # Metadata row with no physical table — record it and move on
            # rather than aborting everyone else's migration.
            log.warning("191: tables.%s points at missing relation %s — skipped",
                        table_id, physical)
            continue

        new_base = _unique_table_name(
            _slugify(table_name, fallback="table"), claimed
        )
        claimed.add(new_base)
        _ident(src_schema, "schema")
        _ident(src_table, "table")
        _ident(new_base, "table")

        # Rename BEFORE moving, via a name that cannot collide in either schema.
        #
        # `SET SCHEMA` carries the table in under its SOURCE name, so moving
        # first and renaming second means the move itself collides whenever two
        # apps in this org hold the same table name: the first `projects` lands
        # as `projects`, and the second one's move fails with
        #   DuplicateTable: relation "projects" already exists in schema "org_…"
        # before the rename that would have made it `projects_2` ever runs. The
        # dedup was correct; it was just applied one step too late.
        #
        # The temp name is keyed on the table's id, so it is unique in the
        # source schema too — a straight rename to `new_base` there could
        # collide with a sibling table waiting its turn.
        uniq = str(table_id).replace("-", "")[:16]
        tmp_name = f"_m191_{uniq}"
        _ident(tmp_name, "table")

        # Indexes travel with their table and share the schema's relation
        # namespace, so they collide for exactly the same reason the table
        # does — two apps' `projects` tables both bring a `projects_pkey`.
        # Park every one of them under a table-id-keyed name for the move,
        # then settle them on their final names once the table has landed.
        original_indexes = _index_names(conn, src_schema, src_table)
        for i, index_name in enumerate(original_indexes):
            _rename_index(conn, src_schema, index_name, f"_m191i_{uniq}_{i}")

        conn.execute(sa.text(
            f'ALTER TABLE "{src_schema}"."{src_table}" RENAME TO "{tmp_name}"'
        ))
        conn.execute(sa.text(
            f'ALTER TABLE "{src_schema}"."{tmp_name}" SET SCHEMA "{org_schema}"'
        ))
        conn.execute(sa.text(
            f'ALTER TABLE "{org_schema}"."{tmp_name}" RENAME TO "{new_base}"'
        ))
        for i, index_name in enumerate(original_indexes):
            _rename_index(
                conn, org_schema, f"_m191i_{uniq}_{i}",
                _final_index_name(index_name, src_table, new_base),
            )

        conn.execute(
            sa.text("UPDATE tables SET physical_table_name = :p WHERE id = :id"),
            {"p": f"{org_schema}.{new_base}", "id": table_id},
        )
        log.info("191: %s → %s.%s", physical, org_schema, new_base)

    conn.execute(
        sa.text("UPDATE orgs SET db_schema = :s WHERE id = :id"),
        {"s": org_schema, "id": org_id},
    )
    return org_schema


def upgrade() -> None:
    conn = op.get_bind()

    op.add_column("orgs", sa.Column("db_schema", sa.String(length=63), nullable=True))
    op.create_unique_constraint("uq_orgs_db_schema", "orgs", ["db_schema"])

    # Collect the old per-app schemas before the column goes away.
    old_app_schemas = {
        row[0] for row in conn.execute(sa.text(
            "SELECT DISTINCT db_schema FROM apps WHERE db_schema IS NOT NULL"
        )).fetchall()
    }

    orgs = conn.execute(sa.text("SELECT id, slug FROM orgs ORDER BY created_at, id")).fetchall()
    for org_id, org_slug in orgs:
        _migrate_org(conn, org_id, org_slug)

    # Drop the drained `app_*` schemas. RESTRICT, not CASCADE: anything left in
    # there was not a Pike table and must not be silently destroyed — log it and
    # leave the schema in place for a human to look at.
    for schema in sorted(old_app_schemas):
        if not schema.startswith("app_") or schema in _RESERVED_SCHEMAS:
            log.warning("191: refusing to drop unexpected schema %r", schema)
            continue
        try:
            with conn.begin_nested():
                conn.execute(sa.text(f'DROP SCHEMA IF EXISTS "{_ident(schema, "schema")}" RESTRICT'))
        except Exception as exc:
            log.warning("191: schema %s not empty, left in place: %s", schema, exc)

    op.drop_constraint("uq_apps_db_schema", "apps", type_="unique")
    op.drop_column("apps", "db_schema")


def downgrade() -> None:
    """Restores the `apps.db_schema` column only.

    The table moves are NOT reversed: undoing them means deciding which app
    each table in a shared org schema belonged to and what its pre-dedup name
    was, neither of which survives the upgrade. Restore from a backup taken
    before the upgrade instead.
    """
    op.add_column("apps", sa.Column("db_schema", sa.String(length=63), nullable=True))
    op.create_unique_constraint("uq_apps_db_schema", "apps", ["db_schema"])
    op.drop_constraint("uq_orgs_db_schema", "orgs", type_="unique")
    op.drop_column("orgs", "db_schema")
