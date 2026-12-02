"""Per-org encrypted integration keys (currently SendGrid only).

Mirrors app/services/integration_service.py but scoped to an organization
instead of a single app. Used for org-level operations (e.g. org invitation
emails) that don't have an app context.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret, encrypt_secret
from app.core.errors import ValidationError
from app.core.logger import get_logger
from app.models.org_integration import OrgIntegration, SUPPORTED_TYPES

logger = get_logger(__name__)


@dataclass
class IntegrationMetadata:
    key: str
    metadata: dict


class OrgIntegrationService:
    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _check_type(integration_type: str) -> None:
        if integration_type not in SUPPORTED_TYPES:
            raise ValidationError(
                f"Unsupported integration type: {integration_type}. "
                f"Supported: {', '.join(SUPPORTED_TYPES)}"
            )

    async def _get_row(self, org_id: str, integration_type: str) -> OrgIntegration | None:
        result = await self.db.execute(
            select(OrgIntegration).where(
                OrgIntegration.org_id == org_id,
                OrgIntegration.integration_type == integration_type,
            )
        )
        return result.scalar_one_or_none()

    async def get_integration(self, org_id: str, integration_type: str) -> IntegrationMetadata | None:
        self._check_type(integration_type)
        row = await self._get_row(org_id, integration_type)
        if not row:
            return None
        try:
            key = decrypt_secret(row.encrypted_value)
        except ValueError:
            logger.warning(
                "org_integration: failed to decrypt key",
                org_id=org_id,
                integration_type=integration_type,
            )
            return None
        return IntegrationMetadata(key=key, metadata=row.metadata_json or {})

    async def upsert(
        self,
        org_id: str,
        integration_type: str,
        value: str,
        metadata: dict | None,
        user_id: str | None,
    ) -> OrgIntegration:
        self._check_type(integration_type)
        if not value or not value.strip():
            raise ValidationError("Integration value must not be empty")

        row = await self._get_row(org_id, integration_type)
        now = datetime.utcnow()
        if row:
            row.encrypted_value = encrypt_secret(value)
            row.metadata_json = metadata
            row.updated_at = now
        else:
            row = OrgIntegration(
                id=str(uuid.uuid4()),
                org_id=org_id,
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

    async def delete(self, org_id: str, integration_type: str) -> bool:
        self._check_type(integration_type)
        row = await self._get_row(org_id, integration_type)
        if not row:
            return False
        await self.db.delete(row)
        await self.db.commit()
        return True

    async def list_for_org(self, org_id: str) -> list[dict]:
        result = await self.db.execute(
            select(OrgIntegration).where(OrgIntegration.org_id == org_id)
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
