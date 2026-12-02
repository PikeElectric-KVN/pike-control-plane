"""Workflow secrets CRUD — secrets are stored encrypted, never returned in plaintext."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access
from app.core.encryption import decrypt_secret, encrypt_secret
from app.core.errors import ConflictError, NotFoundError, ForbiddenError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.models.workflow_secret import WorkflowSecret
from app.services.permission_service import PermissionService

router = APIRouter()


class SecretCreate(BaseModel):
    name: str
    description: str | None = None
    value: str


class SecretUpdate(BaseModel):
    description: str | None = None
    value: str | None = None


class SecretResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: str | None
    created_at: str
    updated_at: str

    class Config:
        from_attributes = True


def _to_response(s: WorkflowSecret) -> SecretResponse:
    return SecretResponse(
        id=s.id,
        app_id=s.app_id,
        name=s.name,
        description=s.description,
        created_at=s.created_at.isoformat(),
        updated_at=s.updated_at.isoformat(),
    )


async def _require_admin(
    app_id: str,
    current_user: User,
    db: AsyncSession,
) -> None:
    perm = PermissionService(db)
    if not await perm.is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only app admins can manage workflow secrets")


@router.get("/apps/{app_id}/workflow-secrets", response_model=list[SecretResponse], tags=["workflow-secrets"])
async def list_secrets(
    app_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    result = await db.execute(
        select(WorkflowSecret)
        .where(WorkflowSecret.app_id == app_id)
        .order_by(WorkflowSecret.name)
    )
    return [_to_response(s) for s in result.scalars().all()]


@router.post("/apps/{app_id}/workflow-secrets", response_model=SecretResponse, status_code=201, tags=["workflow-secrets"])
async def create_secret(
    app_id: str,
    body: SecretCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    await _require_admin(app_id, current_user, db)
    name = body.name.strip()

    # `workflow_secrets` has UniqueConstraint('app_id', 'name'), and re-saving a
    # secret under a name you already use is the ordinary thing to do on this
    # screen — the user means "rotate it". Without this check the INSERT raises
    # asyncpg's UniqueViolationError, which is not a PikeException: the caller
    # gets a 500 and the session is left in an aborted transaction.
    clash = (await db.execute(
        select(WorkflowSecret).where(
            WorkflowSecret.app_id == app_id, WorkflowSecret.name == name
        )
    )).scalar_one_or_none()
    if clash:
        raise ConflictError(f"A secret named '{name}' already exists in this app")

    secret = WorkflowSecret(
        id=str(uuid.uuid4()),
        app_id=app_id,
        name=name,
        description=body.description,
        encrypted_value=encrypt_secret(body.value),
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    db.add(secret)
    await db.commit()
    await db.refresh(secret)
    return _to_response(secret)


@router.put("/apps/{app_id}/workflow-secrets/{secret_id}", response_model=SecretResponse, tags=["workflow-secrets"])
async def update_secret(
    app_id: str,
    secret_id: str,
    body: SecretUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    await _require_admin(app_id, current_user, db)
    secret = await db.get(WorkflowSecret, secret_id)
    if not secret or secret.app_id != app_id:
        raise NotFoundError("Secret not found")
    if body.description is not None:
        secret.description = body.description
    if body.value is not None:
        secret.encrypted_value = encrypt_secret(body.value)
    secret.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(secret)
    return _to_response(secret)


@router.delete("/apps/{app_id}/workflow-secrets/{secret_id}", status_code=204, tags=["workflow-secrets"])
async def delete_secret(
    app_id: str,
    secret_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _member: AppMembership = Depends(require_app_config_access),
):
    await _require_admin(app_id, current_user, db)
    secret = await db.get(WorkflowSecret, secret_id)
    if not secret or secret.app_id != app_id:
        raise NotFoundError("Secret not found")
    await db.delete(secret)
    await db.commit()
