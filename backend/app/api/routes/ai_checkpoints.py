from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_member
from app.core.errors import PikeException
from app.models.ai_checkpoint import AICheckpoint
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.ai_checkpoint import AICheckpointCreate, AICheckpointResponse
from app.services import ai_checkpoint_service

router = APIRouter()

#: Re-exported for callers that still import it from here.
MAX_CHECKPOINTS = ai_checkpoint_service.MAX_CHECKPOINTS


@router.get("/apps/{app_id}/checkpoints", response_model=list[AICheckpointResponse], tags=["ai-checkpoints"])
async def list_checkpoints(
    app_id: str,
    resource_id: Annotated[str, Query(...)],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> list[AICheckpointResponse]:
    result = await db.execute(
        select(AICheckpoint)
        .where(
            AICheckpoint.app_id == app_id,
            AICheckpoint.user_id == current_user.id,
            AICheckpoint.resource_id == resource_id,
        )
        .order_by(AICheckpoint.created_at.desc())
        .limit(MAX_CHECKPOINTS)
    )
    return [AICheckpointResponse.model_validate(r) for r in result.scalars().all()]


@router.post("/apps/{app_id}/checkpoints", response_model=AICheckpointResponse, status_code=201, tags=["ai-checkpoints"])
async def create_checkpoint(
    app_id: str,
    data: AICheckpointCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AICheckpointResponse:
    # Insert + FIFO eviction live in the service, because the generator records
    # checkpoints on its own now and the two must not drift apart on the cap.
    cp = await ai_checkpoint_service.record(
        db,
        app_id=app_id,
        user_id=current_user.id,
        resource_type=data.resource_type,
        resource_id=data.resource_id,
        label=data.label,
        content=data.content,
    )
    if cp is None:
        # An explicit click on an empty page. Nothing to restore, so nothing is
        # stored — but the button shouldn't look broken, so say why.
        raise PikeException(
            code="EMPTY_CHECKPOINT",
            message="There's no page code to checkpoint yet.",
            status_code=400,
        )
    return AICheckpointResponse.model_validate(cp)


@router.delete("/apps/{app_id}/checkpoints/{checkpoint_id}", status_code=204, tags=["ai-checkpoints"])
async def delete_checkpoint(
    app_id: str,
    checkpoint_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> None:
    await db.execute(
        delete(AICheckpoint).where(
            AICheckpoint.id == checkpoint_id,
            AICheckpoint.app_id == app_id,
            AICheckpoint.user_id == current_user.id,
        )
    )
