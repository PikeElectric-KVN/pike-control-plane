"""Org integration CRUD — currently just SendGrid for org-level emails."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_org_member
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.models.org import OrgMembership
from app.models.org_integration import SENDGRID, SUPPORTED_TYPES
from app.models.user import User
from app.schemas.integration import (
    IntegrationResponse,
    IntegrationUpsert,
    SendgridMetadata,
    coerce_metadata,
)
from app.services.org_integration_service import OrgIntegrationService

router = APIRouter()


def _require_org_admin(membership: OrgMembership) -> None:
    if membership.role not in ("owner", "admin"):
        raise ForbiddenError("Only org owners/admins can manage org integrations")


def _validate_metadata(integration_type: str, metadata: dict | None) -> dict:
    if integration_type == SENDGRID:
        if not metadata:
            raise ValidationError("SendGrid integration requires sender_email and sender_name")
        return coerce_metadata(SendgridMetadata, metadata)
    raise ValidationError(f"Unsupported integration type: {integration_type}")


@router.get(
    "/orgs/{org_id}/integrations",
    response_model=list[IntegrationResponse],
    tags=["integrations"],
)
async def list_org_integrations(
    org_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: OrgMembership = Depends(require_org_member),
):
    rows = await OrgIntegrationService(db).list_for_org(org_id)
    return [IntegrationResponse(**r) for r in rows]


@router.get(
    "/orgs/{org_id}/integrations/{integration_type}",
    response_model=IntegrationResponse,
    tags=["integrations"],
)
async def get_org_integration(
    org_id: str,
    integration_type: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: OrgMembership = Depends(require_org_member),
):
    if integration_type not in SUPPORTED_TYPES:
        raise NotFoundError(f"Integration type '{integration_type}' is not supported")
    rows = await OrgIntegrationService(db).list_for_org(org_id)
    match = next((r for r in rows if r["integration_type"] == integration_type), None)
    if not match:
        raise NotFoundError("Integration not found")
    return IntegrationResponse(**match)


@router.put(
    "/orgs/{org_id}/integrations/{integration_type}",
    response_model=IntegrationResponse,
    tags=["integrations"],
)
async def upsert_org_integration(
    org_id: str,
    integration_type: str,
    body: IntegrationUpsert,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(require_org_member),
):
    _require_org_admin(membership)
    if integration_type not in SUPPORTED_TYPES:
        raise ValidationError(f"Integration type '{integration_type}' is not supported")
    cleaned_metadata = _validate_metadata(integration_type, body.metadata)
    row = await OrgIntegrationService(db).upsert(
        org_id=org_id,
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
    "/orgs/{org_id}/integrations/{integration_type}",
    status_code=204,
    tags=["integrations"],
)
async def delete_org_integration(
    org_id: str,
    integration_type: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    membership: OrgMembership = Depends(require_org_member),
):
    _require_org_admin(membership)
    if integration_type not in SUPPORTED_TYPES:
        raise NotFoundError(f"Integration type '{integration_type}' is not supported")
    deleted = await OrgIntegrationService(db).delete(org_id, integration_type)
    if not deleted:
        raise NotFoundError("Integration not found")
