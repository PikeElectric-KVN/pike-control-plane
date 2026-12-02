import uuid
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class Table(Base, TimestampMixin):
    """A table belongs to an ORG, never to an app.

    Apps reference tables; none owns one. There is deliberately no
    `owner_app_id`: every app in an org shares one Postgres schema and can
    already reference any table in it, so a single owning app was a fiction that
    only the write paths still believed. It made app export ship an incomplete
    bundle (a sibling's table was silently dropped) and made app deletion cascade
    into tables another app was using. Scope by `org_id` alone — see
    `TableRepository._org_of_app` for the read side and `ActingApp` for how a
    request picks the app whose ROLES apply.
    """

    __tablename__ = "tables"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    physical_table_name: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The column whose value names a record ("Acme Corp", "INV-1042") — used
    # for record-page titles, breadcrumbs and link labels. None = pick one
    # (see RecordService.title_column).
    display_field: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Set when this table is a READ-ONLY replica of another org's shared table
    # (see app.models.share). Its rows and schema come only from the share.
    share_subscription_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("table_share_subscriptions.id", ondelete="SET NULL"), nullable=True, index=True,
    )

import app.models.share  # noqa: E402,F401 — registers the FK target
