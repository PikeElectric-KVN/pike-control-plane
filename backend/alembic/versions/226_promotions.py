"""Promotions: governed Dev → QA → UAT → Prod moves of apps and data models

Every install carries both halves, because a middle environment (QA, UAT) is
the target of the hop below it and the source of the hop above.

Source side (the environment a promotion leaves):
  * `peer_links`         — one read-only key per downstream environment. Only
                           the key's sha256 is stored; it is shown once.
  * `promotion_requests` — what an org admin asked to promote, and its fate.
  * `promotion_bundles`  — the bundles frozen at request time (bytes purged
                           once the request is final).

Target side (the environment it lands in):
  * `promotion_upstreams` — the environment this one pulls from, with its key
                            Fernet-encrypted.
  * `promotion_logs`      — every decision taken here, and what it did.

Revision ID: 226
Revises: 225
Create Date: 2026-11-09
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "226"
down_revision = "225"
branch_labels = None
depends_on = None

_OPEN = "status IN ('pending', 'in_progress')"


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        "peer_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("target_env", sa.String(64), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("key_prefix", sa.String(30), nullable=False),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("last_used_at", sa.DateTime, nullable=True),
        sa.Column("revoked_at", sa.DateTime, nullable=True),
        *_ts(),
    )
    # One live key per downstream environment.
    op.create_index(
        "uq_peer_links_active_env", "peer_links", [sa.text("lower(target_env)")],
        unique=True, postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "promotion_requests",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),  # app | data_model
        sa.Column("org_id", sa.String(36), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("org_slug", sa.String(255), nullable=False),
        sa.Column("org_name", sa.String(255), nullable=False),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("app_name", sa.String(255), nullable=True),
        sa.Column("lineage_id", sa.String(36), nullable=True),
        # app_id, or "model:<org_id>" — what "one open request at a time" is about.
        sa.Column("subject_key", sa.String(80), nullable=False),
        sa.Column("version_number", sa.Integer, nullable=True),
        sa.Column("model_version", sa.Integer, nullable=True),
        sa.Column("model_fingerprint", sa.String(64), nullable=True),
        sa.Column("target_env", sa.String(64), nullable=False, index=True),
        sa.Column("reference_tables", sa.JSON, nullable=False, server_default="[]"),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("requested_by", sa.String(36), nullable=True),
        sa.Column("requester_email", sa.String(255), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("claimed_by_link_id", sa.String(36), nullable=True),
        sa.Column("decided_by", sa.String(255), nullable=True),
        sa.Column("decision_note", sa.Text, nullable=True),
        sa.Column("decided_at", sa.DateTime, nullable=True),
        sa.Column("target_version", sa.Integer, nullable=True),
        sa.Column("result", sa.JSON, nullable=True),
        *_ts(),
    )
    op.create_index(
        "uq_promotion_requests_open", "promotion_requests", ["subject_key", sa.text("lower(target_env)")],
        unique=True, postgresql_where=sa.text(_OPEN),
    )

    op.create_table(
        "promotion_bundles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request_id", sa.String(36), sa.ForeignKey("promotion_requests.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(20), nullable=False),  # app | model
        sa.Column("content", sa.LargeBinary, nullable=True),
        sa.Column("manifest", sa.JSON, nullable=True),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("request_id", "kind", name="uq_promotion_bundles_request_kind"),
    )

    op.create_table(
        "promotion_upstreams",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("base_url", sa.String(500), nullable=False),
        sa.Column("key_ciphertext", sa.Text, nullable=False),
        sa.Column("key_prefix", sa.String(30), nullable=False),
        sa.Column("upstream_env", sa.String(64), nullable=True),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("last_checked_at", sa.DateTime, nullable=True),
        sa.Column("created_by", sa.String(36), nullable=True),
        *_ts(),
    )

    op.create_table(
        "promotion_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("upstream_id", sa.String(36), sa.ForeignKey("promotion_upstreams.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("upstream_name", sa.String(64), nullable=False),
        sa.Column("source_request_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source_org_slug", sa.String(255), nullable=True),
        sa.Column("app_name", sa.String(255), nullable=True),
        sa.Column("lineage_id", sa.String(36), nullable=True, index=True),
        sa.Column("version_number", sa.Integer, nullable=True),
        sa.Column("model_version", sa.Integer, nullable=True),
        sa.Column("target_org_id", sa.String(36), nullable=True, index=True),
        sa.Column("target_app_id", sa.String(36), nullable=True),
        sa.Column("mode", sa.String(20), nullable=True),  # create | update | model
        sa.Column("status", sa.String(20), nullable=False),  # applying | applied | failed | rejected
        sa.Column("decided_by", sa.String(36), nullable=True),
        sa.Column("decided_by_email", sa.String(255), nullable=True),
        sa.Column("decision_note", sa.Text, nullable=True),
        sa.Column("result", sa.JSON, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("report_status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("report_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("report_error", sa.Text, nullable=True),
        *_ts(),
    )
    # One log per source request, whichever upstream row it came through:
    # re-adding the upstream must not let the same request apply twice.
    op.create_index(
        "uq_promotion_logs_source", "promotion_logs", ["upstream_name", "source_request_id"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_promotion_logs_source", table_name="promotion_logs")
    op.drop_table("promotion_logs")
    op.drop_table("promotion_upstreams")
    op.drop_table("promotion_bundles")
    op.drop_index("uq_promotion_requests_open", table_name="promotion_requests")
    op.drop_table("promotion_requests")
    op.drop_index("uq_peer_links_active_env", table_name="peer_links")
    op.drop_table("peer_links")
