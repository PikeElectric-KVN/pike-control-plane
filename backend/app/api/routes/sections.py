import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_member
from app.core.errors import ForbiddenError, PikeException
from app.core.logger import get_logger
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.report import CustomPageGenerateRequest
from app.schemas.section import (
    SectionCreate,
    SectionReorderRequest,
    SectionResponse,
    SectionUpdate,
)
from app.services import ai_checkpoint_service
from app.services.custom_page_service import CustomPageService, parse_sections
from app.services.permission_service import PermissionService
from app.services.section_service import SectionService

router = APIRouter()
logger = get_logger(__name__)


async def _section_app_id(section_id: str, db: AsyncSession) -> str:
    row = (await db.execute(text("SELECT app_id FROM sections WHERE id = :id"), {"id": section_id})).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


def _carry_chat_history(new_content: dict, prev_content: dict | None) -> None:
    """Preserve the chat transcript across an AI generate/refine (the model
    output only carries html/css/js, so copy the prior chat_history forward)."""
    if isinstance(prev_content, dict) and prev_content.get("chat_history"):
        new_content["chat_history"] = prev_content["chat_history"]


@router.get(
    "/apps/{app_id}/sections", response_model=PaginatedResponse[SectionResponse], tags=["sections"]
)
async def list_sections(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[SectionResponse]:
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "section", "view")
    service = SectionService(db)
    sections, _total = await service.list_sections_by_app(app_id=app_id, offset=offset, limit=limit)
    visible = [
        s for s in sections
        if await perm.check_permission(current_user.id, app_id, "section", "view", s.id)
    ]
    return PaginatedResponse(
        items=[SectionResponse.model_validate(s) for s in visible],
        total=len(visible),
        offset=offset,
        limit=limit,
    )


@router.post(
    "/apps/{app_id}/sections", response_model=SectionResponse, status_code=201, tags=["sections"]
)
async def create_section(
    app_id: str,
    data: SectionCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> SectionResponse:
    await _require(PermissionService(db), current_user.id, app_id, "section", "create")
    service = SectionService(db)
    section = await service.create_section(app_id=app_id, data=data, actor_id=current_user.id)
    return SectionResponse.model_validate(section)


@router.get("/sections/{section_id}", response_model=SectionResponse, tags=["sections"])
async def get_section(
    section_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SectionResponse:
    app_id = await _section_app_id(section_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "section", "view")
    service = SectionService(db)
    section = await service.get_section(section_id)
    return SectionResponse.model_validate(section)


@router.patch("/sections/{section_id}", response_model=SectionResponse, tags=["sections"])
async def update_section(
    section_id: str,
    data: SectionUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SectionResponse:
    app_id = await _section_app_id(section_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "section", "edit")
    service = SectionService(db)
    section = await service.update_section(section_id, data, actor_id=current_user.id)
    return SectionResponse.model_validate(section)


@router.delete("/sections/{section_id}", status_code=204, tags=["sections"])
async def delete_section(
    section_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _section_app_id(section_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "section", "delete")
    service = SectionService(db)
    await service.delete_section(section_id, actor_id=current_user.id)


@router.put("/apps/{app_id}/sections/reorder", status_code=204, tags=["sections"])
async def reorder_sections(
    app_id: str,
    data: SectionReorderRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> None:
    await _require(PermissionService(db), current_user.id, app_id, "section", "edit")
    service = SectionService(db)
    await service.reorder_sections(app_id=app_id, ordered_ids=data.ordered_ids)


@router.post("/apps/{app_id}/sections/{section_id}/generate-stream", tags=["sections"])
async def generate_section_stream(
    app_id: str,
    section_id: str,
    data: CustomPageGenerateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> StreamingResponse:
    """AI-generate (or refine) a section's HTML/CSS/JS, streamed as NDJSON.
    Lines: {type:"delta",text} ... then {type:"done",content} or
    {type:"error",message}. Persists on completion. Reuses the entity-agnostic
    CustomPageService (identical to the custom-page generator)."""
    await _require(PermissionService(db), current_user.id, app_id, "section", "edit")
    service = SectionService(db)
    section = await service.get_section(section_id)
    if section.app_id != app_id:
        raise ForbiddenError("Section does not belong to this app")
    current = section.content if data.refine else None
    attachments = [a.model_dump() for a in data.attachments]

    cp_service = CustomPageService(db)

    async def gen():
        buf: list[str] = []
        try:
            if data.plan_only:
                async for delta in cp_service.stream_plan(
                    app_id=app_id, actor_id=current_user.id, prompt=data.prompt,
                    current_content=current, attachments=attachments, max_tokens=data.max_tokens,
                ):
                    buf.append(delta)
                    yield json.dumps({"type": "delta", "text": delta}) + "\n"
                yield json.dumps({"type": "done", "plan": "".join(buf)}) + "\n"
                return
            async for delta in cp_service.stream_generate(
                app_id=app_id, actor_id=current_user.id, prompt=data.prompt, current_content=current,
                attachments=attachments, max_tokens=data.max_tokens, variant="section",
                target_id=section_id,
            ):
                buf.append(delta)
                yield json.dumps({"type": "delta", "text": delta}) + "\n"
            if current:
                content = await cp_service.finalize_refine(
                    app_id=app_id, actor_id=current_user.id, prompt=data.prompt,
                    current_content=current, attachments=attachments, text="".join(buf),
                    variant="section", target_id=section_id,
                )
            else:
                content = parse_sections("".join(buf))
            content["ai_prompt"] = data.prompt
            # Snapshot what this build is about to overwrite, so the restore list
            # has an entry even when nobody thought to press "checkpoint" first.
            # After generation, not before: a build that fails overwrote nothing.
            await ai_checkpoint_service.record_auto(
                db, app_id=app_id, user_id=current_user.id, resource_type="section",
                resource_id=section_id, prompt=data.prompt, content=section.content,
            )
            _carry_chat_history(content, section.content)
            await service.update_section(
                section_id, SectionUpdate(content=content), actor_id=current_user.id,
            )
            await db.commit()
            yield json.dumps({"type": "done", "content": content}) + "\n"
        except PikeException as exc:
            yield json.dumps({"type": "error", "message": exc.message}) + "\n"
        except Exception as exc:  # noqa: BLE001
            logger.warning("section: stream failed", error=str(exc), app_id=app_id)
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@router.post("/sections/{section_id}/publish", response_model=SectionResponse, tags=["sections"])
async def publish_section(
    section_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> SectionResponse:
    app_id = await _section_app_id(section_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "section", "edit")
    service = SectionService(db)
    section = await service.publish_section(section_id)
    return SectionResponse.model_validate(section)
