from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ActingApp, acting_app_for_table, get_db, get_current_user
from app.core.errors import ForbiddenError, NotFoundError
from app.models.user import User
from app.repositories.validation_rule_repo import ValidationRuleRepository
from app.schemas.validation_rule import ValidationRuleCreate, ValidationRuleResponse, ValidationRuleUpdate
from app.services.permission_service import PermissionService

router = APIRouter(prefix="/tables/{table_id}/validation-rules", tags=["validation-rules"])


async def _require(db: AsyncSession, user_id: str, app_id: str, action: str) -> str:
    """Require the '{action}' rule permission in the ACTING app.

    Not the table's owner: tables are visible org-wide, so the app a user is
    working in is often not the one that created the table, and their rule
    permissions live on the app they are in (see `ActingApp`).
    """
    if not await PermissionService(db).check_permission(user_id, app_id, "rule", action):
        raise ForbiddenError(f"You do not have '{action}' permission on validation rules")
    return app_id


@router.get("", response_model=list[ValidationRuleResponse])
async def list_rules(
    table_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    acting: ActingApp = Depends(acting_app_for_table),
):
    await _require(db, current_user.id, acting.acting, "view")
    repo = ValidationRuleRepository(db)
    return await repo.list_for_table(table_id)


@router.post("", response_model=ValidationRuleResponse, status_code=201)
async def create_rule(
    table_id: str,
    body: ValidationRuleCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    acting: ActingApp = Depends(acting_app_for_table),
):
    await _require(db, current_user.id, acting.acting, "create")
    repo = ValidationRuleRepository(db)
    return await repo.create(table_id, body)


@router.put("/{rule_id}", response_model=ValidationRuleResponse)
async def update_rule(
    table_id: str,
    rule_id: str,
    body: ValidationRuleUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    acting: ActingApp = Depends(acting_app_for_table),
):
    await _require(db, current_user.id, acting.acting, "edit")
    repo = ValidationRuleRepository(db)
    rule = await repo.get(rule_id)
    if not rule or rule.table_id != table_id:
        raise NotFoundError("Validation rule not found")
    return await repo.update(rule, body)


@router.delete("/{rule_id}", status_code=204)
async def delete_rule(
    table_id: str,
    rule_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    acting: ActingApp = Depends(acting_app_for_table),
):
    await _require(db, current_user.id, acting.acting, "delete")
    repo = ValidationRuleRepository(db)
    rule = await repo.get(rule_id)
    if not rule or rule.table_id != table_id:
        raise NotFoundError("Validation rule not found")
    await repo.delete(rule)
    
