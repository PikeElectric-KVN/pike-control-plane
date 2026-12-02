from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.form import Form, FormField


class FormRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, form_id: str) -> Optional[Form]:
        result = await self.db.execute(select(Form).where(Form.id == form_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Form], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Form))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Form).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Form], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Form).where(Form.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Form).where(Form.app_id == app_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Form:
        form = Form(**kwargs)
        self.db.add(form)
        await self.db.flush()
        await self.db.refresh(form)
        return form

    async def update(self, form: Form, **kwargs) -> Form:
        for key, value in kwargs.items():
            if value is not None:
                setattr(form, key, value)
        await self.db.flush()
        await self.db.refresh(form)
        return form

    async def delete(self, form: Form) -> None:
        await self.db.delete(form)
        await self.db.flush()


class FormFieldRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, form_field_id: str) -> Optional[FormField]:
        result = await self.db.execute(select(FormField).where(FormField.id == form_field_id))
        return result.scalar_one_or_none()

    async def list_by_form(self, form_id: str) -> list[FormField]:
        result = await self.db.execute(
            select(FormField).where(FormField.form_id == form_id).order_by(FormField.display_order)
        )
        return result.scalars().all()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[FormField], int]:
        count_result = await self.db.execute(select(func.count()).select_from(FormField))
        total = count_result.scalar_one()
        result = await self.db.execute(select(FormField).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def create(self, **kwargs) -> FormField:
        form_field = FormField(**kwargs)
        self.db.add(form_field)
        await self.db.flush()
        await self.db.refresh(form_field)
        return form_field

    async def update(self, form_field: FormField, **kwargs) -> FormField:
        # Caller (FormService.update_form_field) already filters via
        # exclude_unset, so any key that arrives here is an explicit
        # write — including None, which clears the column. Don't double-
        # filter or "reset" buttons (field_type_override, lookup_id) silently
        # no-op.
        for key, value in kwargs.items():
            setattr(form_field, key, value)
        await self.db.flush()
        await self.db.refresh(form_field)
        return form_field

    async def delete(self, form_field: FormField) -> None:
        await self.db.delete(form_field)
        await self.db.flush()
