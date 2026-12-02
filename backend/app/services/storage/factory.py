"""Resolve a StorageBackend for an app: per-app azure_blob integration first,
then a platform-wide fallback, else None (blob storage unavailable)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.app_integration import AZURE_BLOB
from app.services.storage.azure_blob import AzureBlobBackend
from app.services.storage.base import StorageBackend


async def get_storage_backend(db: AsyncSession, app_id: str) -> StorageBackend | None:
    # Lazy import avoids a circular import (integration_service ← models).
    from app.services.integration_service import IntegrationService

    integ = await IntegrationService(db).get_integration(app_id, AZURE_BLOB)
    if integ and integ.key:
        container = (integ.metadata or {}).get("container")
        if container:
            return AzureBlobBackend(integ.key, container)

    if settings.PLATFORM_AZURE_STORAGE_CONNECTION_STRING and settings.PLATFORM_AZURE_STORAGE_CONTAINER:
        return AzureBlobBackend(
            settings.PLATFORM_AZURE_STORAGE_CONNECTION_STRING,
            settings.PLATFORM_AZURE_STORAGE_CONTAINER,
        )
    return None
