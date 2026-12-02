"""Promotions between environments (Dev → QA → UAT → Prod).

Every install has both halves — a middle environment is the target of the hop
below it and the source of the hop above. See `docs/promotions.md`.

Source side: `PeerLink`, `PromotionRequest`, `PromotionBundle`.
Target side: `PromotionUpstream`, `PromotionLog`.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


def _uuid() -> str:
    return str(uuid.uuid4())


OPEN_STATUSES = ("pending", "in_progress")
FINAL_STATUSES = ("approved", "rejected", "failed", "cancelled")


class PeerLink(Base, TimestampMixin):
    """A read-only key this environment issued to the one above it.

    Only the sha256 is kept; the key is shown once. Its holder may list and
    read the promotion requests addressed to `target_env`, download their
    frozen bundles, and claim / report on them — nothing else.
    """

    __tablename__ = "peer_links"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    target_env: Mapped[str] = mapped_column(String(64), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    key_prefix: Mapped[str] = mapped_column(String(30), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PromotionRequest(Base, TimestampMixin):
    """An org admin's request to promote an app (with the data model it
    needs) or the org's data model alone, to `target_env`."""

    __tablename__ = "promotion_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # app | data_model
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True)
    org_slug: Mapped[str] = mapped_column(String(255), nullable=False)
    org_name: Mapped[str] = mapped_column(String(255), nullable=False)
    app_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True)
    app_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lineage_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    subject_key: Mapped[str] = mapped_column(String(80), nullable=False)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_env: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # [{"id": ..., "name": ..., "rows": n}] — the tables whose rows travel.
    reference_tables: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    requester_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    claimed_by_link_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    target_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class PromotionBundle(Base):
    """A bundle frozen when the request was made, so the approver reviews
    exactly what will land. `content` is purged once the request is final."""

    __tablename__ = "promotion_bundles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    request_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("promotion_requests.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # app | model
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    manifest: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)


class PromotionUpstream(Base, TimestampMixin):
    """The environment this one pulls promotions from. One in v1."""

    __tablename__ = "promotion_upstreams"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(30), nullable=False)
    upstream_env: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class PromotionLog(Base, TimestampMixin):
    """A decision taken here on an upstream request, and what it did."""

    __tablename__ = "promotion_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    upstream_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("promotion_upstreams.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    upstream_name: Mapped[str] = mapped_column(String(64), nullable=False)
    source_request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    source_org_slug: Mapped[str | None] = mapped_column(String(255), nullable=True)
    app_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lineage_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_org_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    target_app_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    mode: Mapped[str | None] = mapped_column(String(20), nullable=True)  # create | update | model
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # applying | applied | failed | rejected
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_by_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    report_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    report_error: Mapped[str | None] = mapped_column(Text, nullable=True)
