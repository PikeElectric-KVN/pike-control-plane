"""App integration CRUD — third-party API keys stored encrypted per-app.

Plaintext keys are never returned. Use PUT to set/rotate; GET only returns
metadata + `configured: bool` so the UI can show which integrations are wired up.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.models.app_integration import AZURE_BLOB, AZURE_OPENAI, MAPS, SENDGRID, SUPPORTED_TYPES
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.integration import (
    AnthropicMetadata,
    AzureBlobMetadata,
    AzureOpenAIMetadata,
    IntegrationResponse,
    IntegrationUpsert,
    MapsMetadata,
    SendgridMetadata,
    coerce_metadata,
)
from app.services.integration_service import IntegrationService
from app.services.permission_service import PermissionService

router = APIRouter()


async def _require_admin(app_id: str, current_user: User, db: AsyncSession) -> None:
    perm = PermissionService(db)
    if not await perm.is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only app admins can manage integrations")


def _validate_metadata(integration_type: str, metadata: dict | None) -> dict | None:
    """Coerce/validate the metadata blob against the schema for this integration type."""
    if integration_type == SENDGRID:
        if not metadata:
            raise ValidationError("SendGrid integration requires sender_email and sender_name")
        return coerce_metadata(SendgridMetadata, metadata)
    if integration_type == AZURE_OPENAI:
        # value = AZURE_OPENAI_API_KEY; metadata carries endpoint, deployment, api version
        if not metadata:
            raise ValidationError(
                "Azure OpenAI integration requires endpoint, embedding_model (deployment), and api_version"
            )
        return coerce_metadata(AzureOpenAIMetadata, metadata)
    if integration_type == AZURE_BLOB:
        # value = connection string; metadata.container = target container name
        if not metadata or not metadata.get("container"):
            raise ValidationError("Azure Blob integration requires a container name")
        return coerce_metadata(AzureBlobMetadata, metadata)
    if integration_type == MAPS:
        # `maps` is a supported type, so it needs its own branch — without one it
        # falls through to the Anthropic model below, whose `provider` pattern a
        # real basemap config cannot match.
        if not metadata or not metadata.get("provider"):
            raise ValidationError("Maps integration requires a basemap provider")
        return coerce_metadata(MapsMetadata, metadata)
    # anthropic: provider = 'anthropic' | 'azure'; azure requires endpoint/deployment/api_version
    return coerce_metadata(AnthropicMetadata, metadata or {})


@router.get(
    "/apps/{app_id}/integrations",
    response_model=list[IntegrationResponse],
    tags=["integrations"],
)
async def list_integrations(
    app_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    rows = await IntegrationService(db).list_for_app(app_id)
    return [IntegrationResponse(**r) for r in rows]


@router.get(
    "/apps/{app_id}/integrations/{integration_type}",
    response_model=IntegrationResponse,
    tags=["integrations"],
)
async def get_integration(
    app_id: str,
    integration_type: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    if integration_type not in SUPPORTED_TYPES:
        raise NotFoundError(f"Integration type '{integration_type}' is not supported")
    rows = await IntegrationService(db).list_for_app(app_id)
    match = next((r for r in rows if r["integration_type"] == integration_type), None)
    if not match:
        raise NotFoundError("Integration not found")
    return IntegrationResponse(**match)


@router.put(
    "/apps/{app_id}/integrations/{integration_type}",
    response_model=IntegrationResponse,
    tags=["integrations"],
)
async def upsert_integration(
    app_id: str,
    integration_type: str,
    body: IntegrationUpsert,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    await _require_admin(app_id, current_user, db)
    if integration_type not in SUPPORTED_TYPES:
        raise ValidationError(f"Integration type '{integration_type}' is not supported")
    cleaned_metadata = _validate_metadata(integration_type, body.metadata)
    row = await IntegrationService(db).upsert(
        app_id=app_id,
        integration_type=integration_type,
        value=body.value,
        metadata=cleaned_metadata,
        user_id=current_user.id,
    )
    return IntegrationResponse(
        integration_type=row.integration_type,
        configured=True,
        metadata=row.metadata_json,
        created_at=row.created_at.isoformat(),
        updated_at=row.updated_at.isoformat(),
    )


@router.delete(
    "/apps/{app_id}/integrations/{integration_type}",
    status_code=204,
    tags=["integrations"],
)
async def delete_integration(
    app_id: str,
    integration_type: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    await _require_admin(app_id, current_user, db)
    if integration_type not in SUPPORTED_TYPES:
        raise NotFoundError(f"Integration type '{integration_type}' is not supported")
    deleted = await IntegrationService(db).delete(app_id, integration_type)
    if not deleted:
        raise NotFoundError("Integration not found")
