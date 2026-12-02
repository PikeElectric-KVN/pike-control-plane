"""drop the Tier A row tables from the CONTROL database

This is the migration that makes the loud-failure design real.

Until it runs, both planes have `audit_events`, `attachments`,
`record_comments`, `record_tombstones`, `notifications` and
`blob_deletion_queue`: the shard has them from the `alembic_data` baseline
(d001), and the control database still has them from its own 195-migration
history. A statement that SHOULD have been routed to the org's shard but was
not therefore lands on the control copy and reads an empty-but-valid table. It
returns no rows, raises nothing, and looks exactly like "this org has no audit
events". That is the single worst failure mode in the whole split, and it is
invisible until someone notices missing data.

Dropping the control copies turns every such mis-route into `UndefinedTable` on
the first request. Loud, immediate, and impossible to ship past.

WHEN TO RUN IT
--------------
Only after EVERY org has been moved to a real shard and soaked, and after
`scripts/move_org.py purge-source` has removed the source rows. Before that
these tables are not stale duplicates — they are the live data plane, and
dropping them deletes the deployment's audit trail and attachment index.

Because every replica runs `alembic upgrade head` on boot, this migration
cannot simply do the drop and cannot simply raise either: the first would
destroy a single-database deployment, the second would stop it booting. So:

* `DROP_CONTROL_TIER_A` is false by default and the migration logs and returns.
  The revision stamps as applied. That is deliberate — a no-op that has run IS
  applied, and a deployment that never shards never needs it.
* With the flag set, the migration re-checks the two things that actually make
  the drop safe (no org still routed here, no rows left) and REFUSES on either.
  An operator who sets the flag too early gets an error, not data loss.

To run it after it has already stamped as a no-op — the normal case, since the
flag is set long after the deploy that shipped this file — use:

    DROP_CONTROL_TIER_A=true alembic downgrade 195 && \\
    DROP_CONTROL_TIER_A=true alembic upgrade 196

The downgrade recreates the six tables EMPTY. It restores the schema, never the
data; the data is on the shards by then and belongs there. That asymmetry is
why the guards below matter more than the downgrade does.

Revision ID: 196
Revises: 195
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "196"
down_revision: Union[str, None] = "195"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Dropped in FK-dependency order is unnecessary here — every cross-plane FK was
# already dropped when these tables moved, and `record_comments.parent_id` is a
# self-reference — but the order is kept stable for a readable diff against the
# d001 baseline it mirrors.
_TIER_A = (
    "notifications",
    "audit_events",
    "record_comments",
    "blob_deletion_queue",
    "attachments",
    "record_tombstones",
)


def _orgs_still_on_the_control_database(conn) -> list[str]:
    """Shard ids in use by at least one org that resolve to THIS database.

    `is_control_shard` compares the shard's DSN to `DATABASE_URL` by
    host/port/database, so it answers the question that matters — "would a
    query for an org on this shard land here?" — rather than matching on the
    shard's name, which is just a label.
    """
    from app.core.config import settings
    from app.db.routing import is_control_shard

    rows = conn.execute(
        sa.text("SELECT DISTINCT COALESCE(shard_id, :d) FROM orgs"),
        {"d": settings.DEFAULT_SHARD_ID},
    ).scalars().all()
    return sorted(s for s in rows if s and is_control_shard(s))


def _drop_inbound_fks(conn) -> None:
    """Drop foreign keys pointing INTO Tier A from tables that are staying.

    There is exactly one today: `kb_documents.source_attachment_id ->
    attachments.id ON DELETE SET NULL` (migration 170). `kb_documents` is Tier
    B, so it stays in the control database until Phase 6 — which makes this a
    genuine cross-plane FK that outlives the Phase 3 sweep, and `DROP TABLE
    attachments` fails on it.

    Looked up from `pg_constraint` rather than named literally: the constraint
    is Postgres-default-named, so a `create_all` database and a migrated one
    agree today, but a rename in either would turn a hardcoded name into a
    migration that fails halfway through. This also catches anything added
    between this file being written and being run.

    `DROP CONSTRAINT`, not `DROP TABLE ... CASCADE`: CASCADE would also take
    views and anything else depending on these tables, silently. Each dropped
    constraint is logged, because losing this FK is a real (accepted) loss of
    integrity — after Phase 6 `kb_documents` and `attachments` are on the same
    shard again and it could come back.
    """
    rows = conn.execute(
        sa.text(
            "SELECT conname, conrelid::regclass::text AS child "
            "FROM pg_constraint "
            "WHERE contype = 'f' "
            "  AND confrelid::regclass::text = ANY(:tables) "
            "  AND conrelid::regclass::text <> ALL(:tables)"
        ),
        {"tables": list(_TIER_A)},
    ).all()
    for conname, child in rows:
        log.warning("196: dropping cross-plane FK %s on %s", conname, child)
        conn.execute(sa.text(f'ALTER TABLE {child} DROP CONSTRAINT "{conname}"'))


def _non_empty(conn) -> dict[str, int]:
    """Row counts for any Tier A table that still holds data.

    `count(*)` and not `EXISTS`: the number is what an operator needs to decide
    whether they forgot a `purge-source` or forgot an entire org, and these
    tables are empty in the only case where this runs at all.
    """
    counts: dict[str, int] = {}
    for table in _TIER_A:
        exists = conn.execute(
            sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}
        ).scalar()
        if not exists:
            continue
        n = conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
        if n:
            counts[table] = n
    return counts


def drop_control_tier_a(conn) -> None:
    """Drop the Tier A tables and the FKs into them. No guards, no flag.

    Split out of `upgrade` and taking a plain connection so the QA harness can
    call it: `qa/automation/backend/conftest.py` builds its schema with
    `Base.metadata.create_all`, which has no Alembic history to run, and a
    shard-mode test run has to reproduce the post-196 world or it is testing a
    world that never ships. Sharing the code is what stops the harness's idea
    of "Tier A" from drifting away from the migration's.

    The guards deliberately stay in `upgrade` — they protect production data,
    and the harness's database is scratch by construction.
    """
    _drop_inbound_fks(conn)
    for table in _TIER_A:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))


def upgrade() -> None:
    from app.core.config import settings

    if not settings.DROP_CONTROL_TIER_A:
        log.warning(
            "196: skipping the Tier A drop — DROP_CONTROL_TIER_A is not set. The "
            "control database keeps audit_events/attachments/record_comments/"
            "record_tombstones/notifications/blob_deletion_queue, so a mis-routed "
            "data-plane query still reads an empty table instead of failing. Set "
            "the flag once every org is moved and soaked; see this file's header "
            "for how to re-run after this no-op has stamped."
        )
        return

    conn = op.get_bind()

    stranded = _orgs_still_on_the_control_database(conn)
    if stranded:
        raise RuntimeError(
            "196: refusing to drop the Tier A tables — orgs are still routed to "
            f"the control database via shard(s) {stranded}. Their records, audit "
            "events and attachments live in the tables this migration drops. Move "
            "those orgs with scripts/move_org.py first."
        )

    remaining = _non_empty(conn)
    if remaining:
        raise RuntimeError(
            "196: refusing to drop the Tier A tables — they still hold rows: "
            f"{remaining}. Every org appears to be moved, so this is almost "
            "certainly a missing `move_org.py purge-source` for one of them, or "
            "rows written here after the move by a code path that is not routed. "
            "Find out which before dropping: these counts are the only remaining "
            "record that the data existed."
        )

    drop_control_tier_a(conn)
    log.warning(
        "196: dropped %d Tier A tables from the control database. Data-plane "
        "queries that are not routed to a shard will now raise UndefinedTable.",
        len(_TIER_A),
    )


def downgrade() -> None:
    """Recreate the six tables, EMPTY, at their post-split shape.

    Post-split, not pre-split: the cross-plane foreign keys stay omitted. A
    downgrade puts the schema back so the control database can serve as a data
    plane again, and re-adding `attachments.app_id -> apps.id` would immediately
    reject any row restored from a shard whose app has since been deleted. The
    shape here is d001's, which is the shape the rows that would come back are
    actually in.

    `kb_documents.source_attachment_id -> attachments.id` is not restored
    either, and for a sharper reason: the upgrade left the column's values in
    place while the rows they referenced went to a shard, so re-adding the
    constraint would fail validation on the first such row. Restoring it means
    first deciding what those dangling ids should become — a data question, not
    a schema one, and not something a downgrade should answer silently.
    """
    conn = op.get_bind()
    if conn.execute(
        sa.text("SELECT to_regclass('public.audit_events') IS NOT NULL")
    ).scalar():
        # The upgrade was a no-op (flag unset), so there is nothing to undo and
        # recreating would collide with the live tables.
        log.warning("196: downgrade is a no-op — the Tier A tables are still present")
        return

    op.create_table(
        "record_tombstones",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_record_tombstones_table_id", "record_tombstones", ["table_id"])
    op.create_index("ix_record_tombstones_deleted_at", "record_tombstones", ["deleted_at"])
    op.create_index(
        "ix_record_tombstones_table_deleted", "record_tombstones", ["table_id", "deleted_at"]
    )

    op.create_table(
        "attachments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("app_id", sa.String(length=36), nullable=False),
        sa.Column("table_id", sa.String(length=36), nullable=True),
        sa.Column("record_id", sa.String(length=36), nullable=True),
        sa.Column("blob_key", sa.String(length=512), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_svg", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_attachments_app_id", "attachments", ["app_id"])
    op.create_index("ix_attachments_table_id", "attachments", ["table_id"])
    op.create_index("ix_attachments_record_id", "attachments", ["record_id"])

    op.create_table(
        "blob_deletion_queue",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("blob_key", sa.String(length=512), nullable=False),
        sa.Column("backend_source", sa.String(length=16), nullable=False, server_default="platform"),
        sa.Column("encrypted_connection_string", sa.Text(), nullable=True),
        sa.Column("container", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_blob_deletion_queue_app_id", "blob_deletion_queue", ["app_id"])
    op.create_index(
        "ix_blob_deletion_queue_claim", "blob_deletion_queue", ["status", "next_attempt_at"]
    )

    op.create_table(
        "record_comments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("parent_id", sa.String(length=36), nullable=True),
        sa.Column("edited_at", sa.DateTime(), nullable=True),
        sa.Column("mentions", JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["record_comments.id"],
            name="fk_record_comments_parent_id", ondelete="CASCADE",
        ),
    )
    op.create_index("ix_record_comments_table_id", "record_comments", ["table_id"])
    op.create_index("ix_record_comments_record_id", "record_comments", ["record_id"])
    op.create_index("ix_record_comments_parent_id", "record_comments", ["parent_id"])

    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("org_id", sa.String(length=36), nullable=False),
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("actor_ip", sa.String(length=50), nullable=True),
        sa.Column("trace_id", sa.String(length=36), nullable=True),
        sa.Column("event_category", sa.String(length=50), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("resource_type", sa.String(length=50), nullable=True),
        sa.Column("resource_id", sa.String(length=36), nullable=True),
        sa.Column("before_snapshot", sa.JSON(), nullable=True),
        sa.Column("after_snapshot", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="success"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_events_org_id", "audit_events", ["org_id"])
    op.create_index("ix_audit_events_app_id", "audit_events", ["app_id"])
    op.create_index("ix_audit_events_actor_id", "audit_events", ["actor_id"])
    op.create_index("ix_audit_events_event_category", "audit_events", ["event_category"])
    op.create_index("ix_audit_events_event_type", "audit_events", ["event_type"])
    op.create_index("ix_audit_events_app_created", "audit_events", ["app_id", "created_at"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])
    op.create_index("ix_notifications_app_id", "notifications", ["app_id"])
