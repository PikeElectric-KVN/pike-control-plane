import uuid
from datetime import datetime
from sqlalchemy import ForeignKey, String, Text, Index, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class RecordComment(Base, TimestampMixin):
    __tablename__ = "record_comments"
    __table_args__ = (
        Index("ix_record_comments_record_id", "record_id"),
        Index("ix_record_comments_parent_id", "parent_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    table_id: Mapped[str] = mapped_column(String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True)
    record_id: Mapped[str] = mapped_column(String(36), nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # One level of replies, which is what Jira actually threads. A reply's own
    # `parent_id` is never set by the API, so the tree can't grow deeper.
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("record_comments.id", ondelete="CASCADE"), nullable=True
    )
    edited_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # User ids parsed out of the content at write time, so notifications and
    # highlighting never have to re-parse the text.
    mentions: Mapped[list | None] = mapped_column(JSONB, nullable=True)
