"""data-plane baseline: the Tier A row tables of a shard

Creates the tables that grow with RECORDS, at the shape the control history has
them in at revision 194. Squashed rather than replayed: the control history got
here over 194 migrations of a single database, and re-running that on a shard
would create every control table too.

NOT created here, on purpose:

* The per-org physical tables (`org_{slug}_{shortid}.*`), their `jt_*` junction
  tables and `seq_field_*` sequences. Those are provisioned by
  ProvisioningService at request time and arrive with the org when it moves.
  Alembic has never owned them and must not start.
* Everything the control plane keeps: identity, tenancy, RBAC and all
  configuration. A shard that had those would answer a mis-routed query with an
  empty result instead of raising UndefinedTable.

EVERY CROSS-PLANE FOREIGN KEY IS OMITTED. `attachments.app_id`,
`record_comments.table_id`, `audit_events.org_id`, `notifications.user_id` and
the `created_by` / `user_id` columns keep their values and their indexes, but
the referential constraint cannot exist — the parent row is in another
database. The columns stay `String(36)` and non-null where they were, so the
ORM models are unchanged.

What that costs, and what pays for it: several of those FKs were
`ON DELETE CASCADE`, and `delete_app` relies on the cascade to clean up
(app_service.py). Losing them silently would leak rows on every app delete, so
`DataPlaneSweeper` (app/services/data_plane_sweeper.py) replaces the cascade
explicitly and is wired into `delete_app` / `delete_org` / `delete_table` in the
same change as this migration. The one FK that survives is
`record_comments.parent_id` -> `record_comments.id`: both ends are on the shard.

Revision ID: d001
Revises:
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "d001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── record_tombstones ────────────────────────────────────────────────────
    # Deletion markers for incremental/offline sync. Never had a FK.
    op.create_table(
        "record_tombstones",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_record_tombstones_table_id", "record_tombstones", ["table_id"])
    op.create_index("ix_record_tombstones_deleted_at", "record_tombstones", ["deleted_at"])
    # The exact shape of the sync query: "deletions for table X since T".
    op.create_index(
        "ix_record_tombstones_table_deleted", "record_tombstones", ["table_id", "deleted_at"]
    )

    # ── attachments ──────────────────────────────────────────────────────────
    # app_id lost its FK to apps.id (ON DELETE CASCADE) — see module docstring.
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

    # ── blob_deletion_queue ──────────────────────────────────────────────────
    # Outbox for deleting an Azure blob after its attachments row is gone. Its
    # app_id was already FK-free by design (rows must survive the app delete
    # that enqueued them), so nothing changes here.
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
    # Drives the sweeper's claim query.
    op.create_index(
        "ix_blob_deletion_queue_claim", "blob_deletion_queue", ["status", "next_attempt_at"]
    )

    # ── record_comments ──────────────────────────────────────────────────────
    # table_id lost its FK to tables.id (CASCADE) and user_id its FK to
    # users.id (SET NULL). parent_id keeps its self-FK — both ends are here.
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

    # ── audit_events ─────────────────────────────────────────────────────────
    # Append-only; org_id lost its FK to orgs.id (CASCADE). JSON, not JSONB, to
    # match the control-plane column type exactly — a dump/restore during an
    # org move has to land in an identically-typed column.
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
    # Composite from control migration 175 — serves the app audit feed's
    # "this app, newest first" scan. Not in the ORM model, which is why it has
    # to be carried over explicitly rather than derived from metadata.
    op.create_index("ix_audit_events_app_created", "audit_events", ["app_id", "created_at"])

    # ── notifications ────────────────────────────────────────────────────────
    # user_id lost its FK to users.id (CASCADE). Users are global to the control
    # plane while notifications are per-org, so this one could never have been
    # kept whatever the cut line.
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


def downgrade() -> None:
    op.drop_table("notifications")
    op.drop_table("audit_events")
    op.drop_table("record_comments")
    op.drop_table("blob_deletion_queue")
    op.drop_table("attachments")
    op.drop_table("record_tombstones")
