"""Shared tables between orgs — master data (e.g. Employees) owned by one org,
used read-only by others. See docs/shared-tables.md.

* `TableShare` — the PROVIDER org offers one of its tables: which columns
  travel, the default row filter, and whether every org can see the offer.
* `TableShareSubscription` — a SUBSCRIBER org's request for it, the provider's
  decision (with the row filter that applies to this subscriber), and the
  state of the read-only replica the platform keeps in the subscriber's org.

Changes are captured on the provider by a Postgres trigger into a per-org log
(`{schema}._pike_share_changes`) and applied to the replica by
`share_sync_service`. Replicas refuse every write except the sync engine's.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

OPEN_SUB_STATUSES = ("pending", "active")
FINAL_SUB_STATUSES = ("rejected", "revoked", "ended")


def _uuid() -> str:
    return str(uuid.uuid4())


class TableShare(Base, TimestampMixin):
    __tablename__ = "table_shares"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    provider_org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    table_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Field ids whose columns travel. `id`, `created_on`, `updated_on` always do.
    field_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # RLS condition format ({"conditions": [...], "logic": "AND"|"OR"}); no user tokens.
    default_row_filter: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    listed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")  # active | retired
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class TableShareSubscription(Base, TimestampMixin):
    __tablename__ = "table_share_subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    share_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("table_shares.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    subscriber_org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    # pending | active | rejected | revoked | ended
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    row_filter: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # No FK: `tables.share_subscription_id` points the other way, and one
    # direction is enough for integrity.
    replica_table_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_seq: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    needs_full_sync: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    failing_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
