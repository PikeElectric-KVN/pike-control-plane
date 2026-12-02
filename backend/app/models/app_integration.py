from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


SENDGRID = "sendgrid"
ANTHROPIC = "anthropic"
AZURE_OPENAI = "azure_openai"   # embeddings provider for the Knowledge Base (Azure AI Foundry / Azure OpenAI)
AZURE_BLOB = "azure_blob"   # blob storage for file/SVG attachments (connection string + container)
MAPS = "maps"   # basemap tile provider for map widgets (provider + key; see map_tile_service)
SUPPORTED_TYPES = (SENDGRID, ANTHROPIC, AZURE_OPENAI, AZURE_BLOB, MAPS)


class AppIntegration(Base):
    __tablename__ = "app_integrations"
    __table_args__ = (
        UniqueConstraint("app_id", "integration_type", name="uq_app_integrations_app_type"),
        CheckConstraint(
            "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_openai', 'azure_blob', 'maps')",
            name="ck_app_integrations_type",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    integration_type: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_value: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_by_user_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
