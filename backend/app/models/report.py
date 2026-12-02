import uuid
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON
from app.db.base import Base, TimestampMixin


class Report(Base, TimestampMixin):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    table_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("tables.id", ondelete="SET NULL"), nullable=True, index=True)
    view_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("views.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    report_type: Mapped[str] = mapped_column(String(50), nullable=False)  # "table"|"summary"|"chart"
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    published_config: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)


class Dashboard(Base, TimestampMixin):
    __tablename__ = "dashboards"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    layout: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    published_layout: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    display_order: Mapped[int] = mapped_column(default=0, nullable=False, server_default="0")
    # "standard" = tabs/rows/cells/widgets (layout); "custom" = AI-built full
    # HTML/CSS/JS page stored in custom_content and rendered in a sandboxed iframe.
    page_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="standard", server_default="standard")
    custom_content: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    published_custom_content: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)


class Section(Base, TimestampMixin):
    """A reusable AI-built UI block.

    Same technology as a "custom" Dashboard page (HTML/CSS/JS rendered in a
    sandboxed iframe with the Pike SDK), but a first-class, reusable entity that
    can be embedded into Pages via the `section` widget type. `content` holds the
    draft {html, css, js, ai_prompt, chat_history}; `published_content` is the
    snapshot served to the published portal.
    """
    __tablename__ = "sections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    content: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    published_content: Mapped[dict | None] = mapped_column(JSON, nullable=True, default=None)
    display_order: Mapped[int] = mapped_column(default=0, nullable=False, server_default="0")
