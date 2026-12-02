from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AgentMcpServer(Base):
    """Links an agent to the MCP servers it may use. Mirrors AgentTool."""

    __tablename__ = "agent_mcp_servers"

    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    mcp_server_id: Mapped[str] = mapped_column(String(36), ForeignKey("mcp_servers.id", ondelete="CASCADE"), primary_key=True)
