import uuid
from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class Tool(Base, TimestampMixin):
    __tablename__ = "tools"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # NULL app_id + is_system=true → platform-wide system tool visible from every app.
    # System tools' `code` field is informational (shown read-only in the tool builder
    # UI) — actual execution dispatches by tool name into a Python handler registry,
    # bypassing the sandboxed run_tool_code used for user-supplied tools.
    app_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=True, index=True)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    input_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
