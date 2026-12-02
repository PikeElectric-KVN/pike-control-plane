import uuid
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class AgentChatMessage(Base):
    """One message in a chat history with an agent.

    Scoping depends on `visibility`. Ordinary agents write "private" rows, keyed
    on (agent_id, user_id) — each user has their own conversation, because a
    support or HR agent chat is personal. The App Builder (see
    SHARED_HISTORY_AGENT_IDS in services/agent_service.py) writes "shared" rows
    keyed on (agent_id, app_id): every member of the app sees the whole
    conversation, since it is the team's record of how the app was built.
    `user_id` is always set and is the author stamp used for attribution.

    Rows predating the shared-history migration (180) are all "private", so no
    conversation written under the old per-user expectation is retroactively
    exposed.
    """
    __tablename__ = "agent_chat_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # For system agents (agent.app_id IS NULL), app_id scopes the session to
    # the app the user was in when they chatted. Without this, the App Builder
    # (a single fixed-UUID system agent) bleeds history across all apps.
    app_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_calls: Mapped[list | None] = mapped_column(JSON, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Conversation/session grouping. NULL = legacy (pre-sessions) messages —
    # treated as one implicit "previous" conversation. A fresh chat generates
    # a new session_id, so opening the chat starts empty.
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # "private" = only user_id sees it; "shared" = every member of app_id sees it.
    visibility: Mapped[str] = mapped_column(String(16), nullable=False, default="private",
                                            server_default="private")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, index=True)
