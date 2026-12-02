"""Per-app encrypted integration keys (SendGrid, Anthropic).

Stores third-party API keys encrypted at rest, keyed by (app_id, integration_type).
Reuses the same Fernet encryption as WorkflowSecret — see app/core/encryption.py.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret, encrypt_secret
from app.core.errors import PikeException, ValidationError
from app.core.logger import get_logger
from app.models.app_integration import AppIntegration, SUPPORTED_TYPES

logger = get_logger(__name__)


@dataclass
class IntegrationMetadata:
    """Decrypted key plus typed metadata. Used by call sites that need both."""
    key: str
    metadata: dict


class IntegrationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _check_type(integration_type: str) -> None:
        if integration_type not in SUPPORTED_TYPES:
            raise ValidationError(
                f"Unsupported integration type: {integration_type}. "
                f"Supported: {', '.join(SUPPORTED_TYPES)}"
            )

    async def _get_row(self, app_id: str, integration_type: str) -> AppIntegration | None:
        result = await self.db.execute(
            select(AppIntegration).where(
                AppIntegration.app_id == app_id,
                AppIntegration.integration_type == integration_type,
            )
        )
        return result.scalar_one_or_none()

    async def get_key(self, app_id: str, integration_type: str) -> str | None:
        """Return the decrypted API key, or None if the app has not configured it."""
        self._check_type(integration_type)
        row = await self._get_row(app_id, integration_type)
        if not row:
            return None
        try:
            return decrypt_secret(row.encrypted_value)
        except ValueError:
            logger.warning(
                "integration: failed to decrypt key",
                app_id=app_id,
                integration_type=integration_type,
            )
            return None

    async def get_key_or_raise(self, app_id: str, integration_type: str, *, code: str) -> str:
        """Return the decrypted key, or raise PikeException with the given error code."""
        key = await self.get_key(app_id, integration_type)
        if not key:
            raise PikeException(
                code=code,
                message=f"{integration_type} integration is not configured for this app",
                status_code=500,
            )
        return key

    async def get_integration(self, app_id: str, integration_type: str) -> IntegrationMetadata | None:
        """Return decrypted key + metadata, or None if not configured. Used by email_action."""
        self._check_type(integration_type)
        row = await self._get_row(app_id, integration_type)
        if not row:
            return None
        try:
            key = decrypt_secret(row.encrypted_value)
        except ValueError:
            logger.warning(
                "integration: failed to decrypt key",
                app_id=app_id,
                integration_type=integration_type,
            )
            return None
        return IntegrationMetadata(key=key, metadata=row.metadata_json or {})

    async def upsert(
        self,
        app_id: str,
        integration_type: str,
        value: str,
        metadata: dict | None,
        user_id: str,
    ) -> AppIntegration:
        self._check_type(integration_type)
        if not value or not value.strip():
            raise ValidationError("Integration value must not be empty")

        row = await self._get_row(app_id, integration_type)
        now = datetime.utcnow()
        if row:
            row.encrypted_value = encrypt_secret(value)
            row.metadata_json = metadata
            row.updated_at = now
        else:
            row = AppIntegration(
                id=str(uuid.uuid4()),
                app_id=app_id,
                integration_type=integration_type,
                encrypted_value=encrypt_secret(value),
                metadata_json=metadata,
                created_by_user_id=user_id,
                created_at=now,
                updated_at=now,
            )
            self.db.add(row)
        await self.db.commit()
        await self.db.refresh(row)
        return row

    async def delete(self, app_id: str, integration_type: str) -> bool:
        self._check_type(integration_type)
        row = await self._get_row(app_id, integration_type)
        if not row:
            return False
        await self.db.delete(row)
        await self.db.commit()
        return True

    async def list_for_app(self, app_id: str) -> list[dict]:
        """Return metadata-only views for every supported type (configured or not).

        Always returns one entry per SUPPORTED_TYPES so the UI can render a
        consistent list of cards (with `configured: false` for unset ones).
        """
        result = await self.db.execute(
            select(AppIntegration).where(AppIntegration.app_id == app_id)
        )
        rows_by_type = {r.integration_type: r for r in result.scalars().all()}
        return [
            {
                "integration_type": t,
                "configured": t in rows_by_type,
                "metadata": rows_by_type[t].metadata_json if t in rows_by_type else None,
                "created_at": rows_by_type[t].created_at.isoformat() if t in rows_by_type else None,
                "updated_at": rows_by_type[t].updated_at.isoformat() if t in rows_by_type else None,
            }
            for t in SUPPORTED_TYPES
        ]
