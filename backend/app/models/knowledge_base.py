import uuid

from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class KnowledgeBase(Base, TimestampMixin):
    """A per-app collection of reference documents an agent can search (RAG).

    Scoped to an app (like Lookup); the embedding provider/model/dim are pinned
    per-KB so all its chunks are internally consistent.
    """

    __tablename__ = "knowledge_bases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Special-purpose marker; 'templates' = the app's document-template bank
    # (generate_document action). NULL = ordinary RAG KB. At most one
    # 'templates' KB per app (partial unique index, migration 172).
    purpose: Mapped[str | None] = mapped_column(String(32), nullable=True)
    embedding_provider: Mapped[str] = mapped_column(String(32), nullable=False, default="azure_openai")
    embedding_model: Mapped[str] = mapped_column(String(100), nullable=False, default="text-embedding-3-small")
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=1536)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False, default=2000)     # characters
    chunk_overlap: Mapped[int] = mapped_column(Integer, nullable=False, default=200)   # characters
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
