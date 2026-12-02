import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ChatAttachment(Base):
    """A file a user attached to an agent chat turn, kept so later turns of the
    same conversation can still read it (see `services/chat_attachments.py`).

    A chat request carries its files for that one turn only; the saved history
    is text. Without this row, "Build exactly this plan" after a planning turn
    reached an agent that could no longer see the spreadsheet the plan was made
    from, and `import_records_from_csv` had nothing to import. The saved user
    message references the row with an `[Attached file: … — file_id: …]` line.

    HTML apps are not stored here; they are split and staged in
    `html_app_imports`, which later turns reach the same way.
    """
    __tablename__ = "chat_attachments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    # sha256 of the bytes — re-attaching the same file to the same app reuses the row.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, index=True)
