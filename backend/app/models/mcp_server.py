import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class McpServer(Base, TimestampMixin):
    """A remote MCP server an agent can use via Anthropic's MCP connector.

    Claude connects to `url` server-side and runs its tools; no local MCP
    process is managed here. The auth token (if the server needs one) is NOT
    stored on this row — `secret_name` references a per-app WorkflowSecret,
    resolved at run time so the token stays encrypted and is never echoed.
    """

    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)   # connector name (a-z0-9_-), shown to Claude
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Name of a WorkflowSecret holding the bearer token; null = no auth needed.
    secret_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Optional allow-list of tool names to expose from the server (null = all).
    allowed_tools: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
