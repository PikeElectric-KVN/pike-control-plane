"""Section CRUD + publish — reusable AI-built UI blocks.

A Section uses the same generation/rendering technology as a custom Dashboard
page (see CustomPageService + CustomPageFrame), but is a first-class reusable
entity embeddable into Pages via the `section` widget. This service mirrors the
Dashboard methods in ReportService; AI generation is delegated to
CustomPageService (which is entity-agnostic — it takes app_id + prompt +
current content).
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError
from app.models.report import Section
from app.repositories.report_repo import SectionRepository
from app.schemas.section import SectionCreate, SectionUpdate


class SectionService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.section_repo = SectionRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def create_section(self, app_id: str, data: SectionCreate, actor_id: str | None = None) -> Section:
        section = await self.section_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            content=data.content,
            display_order=data.display_order,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.SECTION_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="section", resource_id=section.id,
            after={"name": section.name},
        )
        return section

    async def get_section(self, section_id: str) -> Section:
        section = await self.section_repo.get_by_id(section_id)
        if not section:
            raise NotFoundError(f"Section {section_id} not found")
        return section

    async def update_section(self, section_id: str, data: SectionUpdate, actor_id: str | None = None) -> Section:
        section = await self.get_section(section_id)
        before = {"name": section.name}
        updates = data.model_dump(exclude_none=True)
        updated = await self.section_repo.update(section, **updates)
        org_id = await self._get_org_id(section.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.SECTION_UPDATED, actor_id=actor_id, app_id=section.app_id,
            resource_type="section", resource_id=section_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_section(self, section_id: str, actor_id: str | None = None) -> None:
        section = await self.get_section(section_id)
        org_id = await self._get_org_id(section.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.SECTION_DELETED, actor_id=actor_id, app_id=section.app_id,
            resource_type="section", resource_id=section_id,
            before={"name": section.name},
        )
        await self.section_repo.delete(section)

    async def list_sections_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Section], int]:
        return await self.section_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def reorder_sections(self, app_id: str, ordered_ids: list[str]) -> None:
        sections, _ = await self.section_repo.list_by_app(app_id=app_id, limit=1000)
        id_to_section = {s.id: s for s in sections}
        for idx, section_id in enumerate(ordered_ids):
            if section_id in id_to_section:
                await self.section_repo.update(id_to_section[section_id], display_order=idx)

    async def publish_section(self, section_id: str) -> Section:
        section = await self.get_section(section_id)
        return await self.section_repo.update(section, published_content=section.content)
