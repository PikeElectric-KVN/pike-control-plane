import uuid
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON
from app.db.base import Base


class AIChatHistory(Base):
    __tablename__ = "ai_chat_history"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    app_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    ai_response: Mapped[dict] = mapped_column(JSON, nullable=False)   # AIChatResponse dict (rows capped at 50)
    execution_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # set after execute confirm
    # Per-turn token usage + the cap in force, so the chat UI can render a live
    # token counter (mirrors agent_chat_messages).
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Conversation/session grouping. NULL = legacy (pre-sessions) turns —
    # treated as one implicit "previous" conversation. A fresh chat generates
    # a new session_id, so opening the chat starts empty.
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
