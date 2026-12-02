from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.table_validation_rule import TableValidationRule
from app.schemas.validation_rule import ValidationRuleCreate, ValidationRuleUpdate


class ValidationRuleRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_for_table(self, table_id: str) -> list[TableValidationRule]:
        result = await self.db.execute(
            select(TableValidationRule).where(TableValidationRule.table_id == table_id)
        )
        return list(result.scalars().all())

    async def get(self, rule_id: str) -> TableValidationRule | None:
        result = await self.db.execute(
            select(TableValidationRule).where(TableValidationRule.id == rule_id)
        )
        return result.scalar_one_or_none()

    async def create(self, table_id: str, data: ValidationRuleCreate) -> TableValidationRule:
        rule = TableValidationRule(table_id=table_id, **data.model_dump())
        self.db.add(rule)
        await self.db.commit()
        await self.db.refresh(rule)
        return rule

    async def update(self, rule: TableValidationRule, data: ValidationRuleUpdate) -> TableValidationRule:
        for field, value in data.model_dump(exclude_none=True).items():
            setattr(rule, field, value)
        await self.db.commit()
        await self.db.refresh(rule)
        return rule

    async def delete(self, rule: TableValidationRule) -> None:
        await self.db.delete(rule)
        await self.db.commit()
