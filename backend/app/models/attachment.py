import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Attachment(Base, TimestampMixin):
    """Metadata for a file stored in blob storage. The record cell holds only
    `pikeblob:{id}`; this row maps that id to the actual blob key + file info,
    scoped to an app so ids can't be used cross-app."""

    __tablename__ = "attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    # The table whose record cell references this attachment, stamped when the
    # `pikeblob:` ref is first written into a record (uploads happen before the
    # record exists, so this is NULL until then). Powers table-level access
    # control on the file endpoints — a user needs `record:view` on THIS table,
    # not just anywhere in the app. NULL = legacy/unlinked (app-level check only).
    table_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # The specific record whose cell first referenced this attachment, stamped
    # alongside table_id at record write time (first-link-wins). Enables
    # per-ROW access control: a user can reach the file only if they can see
    # that row under their role's row-level-security filter. NULL = legacy or
    # not-yet-linked (falls back to table-level, then app-level checks).
    record_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    blob_key: Mapped[str] = mapped_column(String(512), nullable=False)  # apps/{app_id}/{uuid}/{filename}
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # True when this blob holds a composed SVG document (raster + markup), so
    # the editor knows to fetch the raw XML for round-tripping.
    is_svg: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
