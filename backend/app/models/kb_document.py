import uuid

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class KbDocument(Base, TimestampMixin):
    """A single source in a knowledge base — pasted text or an uploaded file.

    `raw_text` stores the extracted plain text so reindex can re-chunk/re-embed
    without re-reading the original file. `status` lets the UI show ingest
    progress/failures; `app_id` is denormalized for fast app-scoped queries.
    """

    __tablename__ = "kb_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    knowledge_base_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False, index=True)
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    source_type: Mapped[str] = mapped_column(String(16), nullable=False)  # "text" | "file"
    source_filename: Mapped[str | None] = mapped_column(String(512), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending", index=True)  # pending|processing|ready|failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Original uploaded file, when one exists (no byte copy — points at the
    # attachments row). SET NULL if the attachment is ever deleted.
    source_attachment_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("attachments.id", ondelete="SET NULL"), nullable=True, index=True)
    # 'auto' = backend char-chunks raw_text; 'external' = chunks were supplied
    # pre-made (e.g. docling in a workflow) — reindex re-embeds in place.
    chunking: Mapped[str] = mapped_column(String(16), nullable=False, default="auto", server_default="auto")
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
