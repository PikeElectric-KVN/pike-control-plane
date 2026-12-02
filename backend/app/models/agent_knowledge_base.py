from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AgentKnowledgeBase(Base):
    """Optional allow-list linking an agent to the knowledge bases it may
    search. Mirrors AgentTool. Semantics: if an agent has ZERO rows here, the
    search tool defaults to all KBs in the app; if it has rows, search is
    restricted to exactly those KBs."""

    __tablename__ = "agent_knowledge_bases"

    agent_id: Mapped[str] = mapped_column(String(36), ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    knowledge_base_id: Mapped[str] = mapped_column(String(36), ForeignKey("knowledge_bases.id", ondelete="CASCADE"), primary_key=True)
