import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class HtmlAppImport(Base):
    """A self-contained HTML app a user attached in the App Builder chat, split
    into its code and its embedded datasets (see `html_app_import` service).

    Chat attachments live for one turn only, but rebuilding an app takes several:
    the agent proposes tables, the user confirms, then rows are loaded and the
    page is built. This row is what those later turns read.
    """
    __tablename__ = "html_app_imports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    # sha256 of the uploaded bytes — re-attaching the same file reuses the row.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # {html, css, js} with every dataset literal replaced by a placeholder.
    code: Mapped[dict] = mapped_column(JSON, nullable=False)
    # [{var, rows: [...], columns: [...]}]
    datasets: Mapped[list] = mapped_column(JSON, nullable=False)
    # {title, libs, head_tags, warnings}
    meta: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
