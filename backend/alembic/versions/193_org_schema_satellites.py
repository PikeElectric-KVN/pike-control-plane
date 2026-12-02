"""move jt_* junction tables and seq_field_* sequences into their org schema

Migration 191 moved every physical table into a per-org schema, but two classes
of *satellite* object were still created unqualified and so kept landing in
`public`:

  * `seq_field_{field_uuid}` — the counter behind an auto-number field
  * `jt_{relationship_uuid}` — the junction table behind an N:M relationship

Sharing `public` across orgs has two consequences. The small one is collision
risk. The large one is that an org's data is no longer self-contained: the org
cannot be dumped, restored or relocated to another database as a unit, because
part of it lives in a namespace every other org also writes to. That is the
blocker for per-org databases, so this migration closes it.

Resolution is by ownership, not by name-parsing:
  * a sequence belongs to `fields` -> `tables.physical_table_name`'s schema
  * a junction belongs to its relationship's from-table's schema

Objects whose owner no longer exists (a field deleted without its sequence
being dropped, a `jt_*` with no `table_relationships` row) are orphans. They
are left in `public` and logged rather than guessed at — they are unreferenced
by definition, so leaving them costs nothing and deleting them is not this
migration's call.

Indexes need no special handling: `ALTER TABLE ... SET SCHEMA` carries them
along, and `ProvisioningService._index_name()` derives the bare index name from
the *unqualified* table name, which this does not change.

Revision ID: 193
Revises: 192
"""
import logging
import re
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "193"
down_revision: Union[str, None] = "192"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Validated rather than imported from app.services._naming: a migration
# describes the database at THIS revision and must not shift meaning later
# because a service-layer helper was tweaked.
_SAFE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str, label: str = "identifier") -> str:
    if not isinstance(name, str) or not _SAFE_IDENT.fullmatch(name) or len(name) > 63:
        raise ValueError(f"Refusing to build DDL with unsafe {label}: {name!r}")
    return name


def _schema_of(physical_table_name: str | None) -> str | None:
    if physical_table_name and "." in physical_table_name:
        return physical_table_name.split(".", 1)[0]
    return None


def _exists(conn, schema: str, name: str, kind: str) -> bool:
    """True if `schema.name` exists as a relation of the given kind.

    `to_regclass` covers tables and sequences alike and returns NULL rather
    than raising when the name is unknown, which is what we want for a
    best-effort sweep.
    """
    rel = conn.execute(
        sa.text("SELECT c.relkind FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = :s AND c.relname = :r"),
        {"s": schema, "r": name},
    ).scalar()
    return rel == kind


def _move(conn, kind_sql: str, from_schema: str, to_schema: str, name: str) -> bool:
    """`ALTER <kind> from.name SET SCHEMA to`. Returns False (and logs) on failure.

    A failure here is almost always a name already taken in the target schema.
    That must not abort the whole migration for every other org, so each move
    runs in its own SAVEPOINT.
    """
    _ident(from_schema, "schema")
    _ident(to_schema, "schema")
    _ident(name, "object name")
    try:
        with conn.begin_nested():
            conn.execute(sa.text(f"ALTER {kind_sql} {from_schema}.{name} SET SCHEMA {to_schema}"))
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("193: could not move %s %s.%s to %s: %s",
                    kind_sql.lower(), from_schema, name, to_schema, exc)
        return False


def _move_sequences(conn, *, to_org: bool) -> tuple[int, int]:
    """Move every live sequence-field's sequence between public and its org schema."""
    rows = conn.execute(sa.text(
        "SELECT f.id, t.physical_table_name "
        "FROM fields f JOIN tables t ON t.id = f.table_id "
        "WHERE f.field_type = 'sequence'"
    )).fetchall()

    moved = skipped = 0
    for field_id, physical in rows:
        org_schema = _schema_of(physical)
        if not org_schema or org_schema == "public":
            # Pre-191 leftover: the table itself isn't in an org schema, so
            # there is nowhere to move the sequence to.
            skipped += 1
            continue
        name = f"seq_field_{str(field_id).replace('-', '_')}"
        src, dst = ("public", org_schema) if to_org else (org_schema, "public")
        if not _exists(conn, src, name, "S"):
            skipped += 1
            continue
        moved += _move(conn, "SEQUENCE", src, dst, name)
    return moved, skipped


def _move_junctions(conn, *, to_org: bool) -> tuple[int, int]:
    """Move N:M junction tables and rewrite `table_relationships.junction_table_name`.

    The stored name is the source of truth for every later DROP/reference, so
    it has to be rewritten in the same transaction as the move.
    """
    rows = conn.execute(sa.text(
        "SELECT r.id, r.junction_table_name, t.physical_table_name "
        "FROM table_relationships r "
        "JOIN tables t ON t.id = r.from_table_id "
        "WHERE r.junction_table_name IS NOT NULL AND r.junction_table_name <> ''"
    )).fetchall()

    moved = skipped = 0
    for rel_id, junction, physical in rows:
        org_schema = _schema_of(physical)
        if not org_schema or org_schema == "public":
            skipped += 1
            continue
        bare = junction.split(".", 1)[1] if "." in junction else junction
        qualified = f"{org_schema}.{bare}"
        src, dst = ("public", org_schema) if to_org else (org_schema, "public")
        new_stored = qualified if to_org else bare

        if _exists(conn, src, bare, "r"):
            if not _move(conn, "TABLE", src, dst, bare):
                continue
        elif not _exists(conn, dst, bare, "r"):
            # Neither side has it — the metadata row points at a table that
            # was dropped. Leave the name alone; rewriting it would only make
            # the dangling reference harder to recognise.
            skipped += 1
            continue

        if junction != new_stored:
            conn.execute(
                sa.text("UPDATE table_relationships SET junction_table_name = :n WHERE id = :i"),
                {"n": new_stored, "i": rel_id},
            )
        moved += 1
    return moved, skipped


def _report_orphans(conn) -> None:
    orphans = conn.execute(sa.text(
        "SELECT c.relname, c.relkind FROM pg_class c "
        "JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' "
        "  AND (c.relname LIKE 'seq\\_field\\_%' OR c.relname LIKE 'jt\\_%') "
        "  AND c.relkind IN ('S', 'r')"
    )).fetchall()
    if orphans:
        log.warning(
            "193: %d satellite object(s) left in public with no live owner "
            "(unreferenced; left in place rather than guessed at): %s",
            len(orphans), ", ".join(f"{r[0]}[{r[1]}]" for r in orphans),
        )


def upgrade() -> None:
    conn = op.get_bind()
    seq_moved, seq_skipped = _move_sequences(conn, to_org=True)
    jt_moved, jt_skipped = _move_junctions(conn, to_org=True)
    log.info("193: moved %d sequence(s) (%d skipped) and %d junction table(s) (%d skipped) "
             "out of public into their org schema", seq_moved, seq_skipped, jt_moved, jt_skipped)
    _report_orphans(conn)


def downgrade() -> None:
    conn = op.get_bind()
    seq_moved, _ = _move_sequences(conn, to_org=False)
    jt_moved, _ = _move_junctions(conn, to_org=False)
    log.info("193: moved %d sequence(s) and %d junction table(s) back into public",
             seq_moved, jt_moved)
