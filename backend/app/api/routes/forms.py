from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.actor import ActorContext
from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.form import (
    FormCreate,
    FormFieldCreate,
    FormFieldResponse,
    FormFieldUpdate,
    FormResponse,
    FormSubmitRequest,
    FormUpdate,
)
from app.core.logger import get_logger
from app.services.form_service import FormService
from app.services.permission_service import PermissionService

logger = get_logger(__name__)
router = APIRouter()


async def _form_app_id(form_id: str, db: AsyncSession) -> str:
    """Resolve app_id from form_id."""
    row = (await db.execute(text("SELECT app_id FROM forms WHERE id = :id"), {"id": form_id})).fetchone()
    return row[0] if row else ""


async def _form_field_app_id(form_field_id: str, db: AsyncSession) -> str:
    """Resolve app_id from form_field_id via forms table."""
    row = (await db.execute(
        text("SELECT f.app_id FROM form_fields ff JOIN forms f ON ff.form_id = f.id WHERE ff.id = :id"),
        {"id": form_field_id},
    )).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


@router.get("/apps/{app_id}/forms", response_model=PaginatedResponse[FormResponse], tags=["forms"])
async def list_forms(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[FormResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "form", "view")
    service = FormService(db)
    forms, total = await service.list_forms_by_app(app_id=app_id, offset=offset, limit=limit)
    items = []
    for f in forms:
        fields = await service.list_form_fields(f.id)
        r = FormResponse.model_validate(f)
        r.field_count = len(fields)
        items.append(r)
    return PaginatedResponse(items=items, total=total, offset=offset, limit=limit)


@router.post("/apps/{app_id}/forms", response_model=FormResponse, status_code=201, tags=["forms"])
async def create_form(
    app_id: str,
    data: FormCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> FormResponse:
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    form = await service.create_form(app_id=app_id, data=data, actor_id=current_user.id)
    return FormResponse.model_validate(form)


@router.get("/forms/{form_id}", response_model=FormResponse, tags=["forms"])
async def get_form(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FormResponse:
    app_id = await _form_app_id(form_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "view")
    service = FormService(db)
    form = await service.get_form(form_id)
    response = FormResponse.model_validate(form)
    # Populated here as well as in `list_forms`: the field is on the shared
    # response model, so a client that opens a form directly rather than via the
    # listing would otherwise read the schema default of 0 and render it as an
    # empty form.
    response.field_count = len(await service.list_form_fields(form.id))
    return response


@router.patch("/forms/{form_id}", response_model=FormResponse, tags=["forms"])
async def update_form(
    form_id: str,
    data: FormUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FormResponse:
    app_id = await _form_app_id(form_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    form = await service.update_form(form_id, data, actor_id=current_user.id)
    return FormResponse.model_validate(form)


@router.delete("/forms/{form_id}", status_code=204, tags=["forms"])
async def delete_form(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _form_app_id(form_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    await service.delete_form(form_id, actor_id=current_user.id)


@router.get("/forms/{form_id}/fields", response_model=list[FormFieldResponse], tags=["forms"])
async def list_form_fields(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[FormFieldResponse]:
    app_id = await _form_app_id(form_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "view")
    service = FormService(db)
    fields = await service.list_form_fields(form_id)
    return [FormFieldResponse.model_validate(f) for f in fields]


@router.post("/forms/{form_id}/fields", response_model=FormFieldResponse, status_code=201, tags=["forms"])
async def add_form_field(
    form_id: str,
    data: FormFieldCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FormFieldResponse:
    app_id = await _form_app_id(form_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    ff = await service.add_form_field(form_id=form_id, data=data)
    return FormFieldResponse.model_validate(ff)


@router.patch("/form-fields/{form_field_id}", response_model=FormFieldResponse, tags=["forms"])
async def update_form_field(
    form_field_id: str,
    data: FormFieldUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> FormFieldResponse:
    app_id = await _form_field_app_id(form_field_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    ff = await service.update_form_field(form_field_id, data)
    return FormFieldResponse.model_validate(ff)


@router.delete("/form-fields/{form_field_id}", status_code=204, tags=["forms"])
async def delete_form_field(
    form_field_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _form_field_app_id(form_field_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "form", "edit")
    service = FormService(db)
    await service.delete_form_field(form_field_id)


@router.get("/forms/{form_id}/export", tags=["forms"])
async def export_form(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Return a self-contained JSON document of a form and its fields,
    suitable for downloading and re-importing into another app.

    `table_id` and per-field `field_id` references are kept as-is. The
    importer does not validate that those still exist in the target app —
    if the table/fields differ, the user must fix the bindings manually.
    """
    from sqlalchemy import select
    from app.models.form import Form, FormField
    from app.core.errors import NotFoundError

    form = (await db.execute(select(Form).where(Form.id == form_id))).scalar_one_or_none()
    if form is None:
        raise NotFoundError("Form not found")
    await _require(PermissionService(db), current_user.id, form.app_id, "form", "view")

    fields = list((await db.execute(
        select(FormField).where(FormField.form_id == form_id)
    )).scalars().all())

    return {
        "format": "pike-form",
        "version": 1,
        "form": {
            "name": form.name,
            "description": form.description,
            "table_id": form.table_id,
            "is_public": False,  # imports come in private by default
            "steps_config": form.steps_config,
            "success_config": form.success_config or {},
            "data_grid_attachments": form.data_grid_attachments,
            "layout_config": form.layout_config,
        },
        "fields": [
            {
                "field_id": f.field_id,
                "label": f.label,
                "is_required": f.is_required,
                "display_order": f.display_order,
                "col_span": f.col_span,
                "step_number": f.step_number,
                "field_type_override": f.field_type_override,
                "visibility_condition": f.visibility_condition,
                "validation_rules": f.validation_rules,
                "lookup_id": f.lookup_id,
            }
            for f in fields
        ],
    }


@router.post("/apps/{app_id}/forms/import", tags=["forms"])
async def import_form(
    app_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Create a new form from an exported JSON document.

    Generates a fresh form id. Caveats:
      - `table_id` is kept as-is. If it doesn't exist in the target app,
        creating fields/submitting will fail until the user re-binds.
      - Per-field `field_id` is kept as-is for the same reason.
      - `is_public` is forced to False until the user re-enables.
    """
    import uuid as _uuid
    from app.models.form import Form, FormField
    from app.core.errors import ValidationError

    await _require(PermissionService(db), current_user.id, app_id, "form", "create")

    if not isinstance(payload, dict) or payload.get("format") != "pike-form":
        raise ValidationError("Invalid form export — missing 'format: pike-form' marker.")

    form_data = payload.get("form") or {}
    if not isinstance(form_data, dict) or not form_data.get("name"):
        raise ValidationError("Invalid form export — form.name is required.")
    if not form_data.get("table_id"):
        raise ValidationError("Invalid form export — form.table_id is required.")

    raw_fields = payload.get("fields") or []
    if not isinstance(raw_fields, list):
        raise ValidationError("Invalid form export — fields must be an array.")

    new_form_id = str(_uuid.uuid4())
    new_form = Form(
        id=new_form_id,
        app_id=app_id,
        table_id=str(form_data["table_id"]),
        name=str(form_data["name"]),
        description=form_data.get("description"),
        is_public=False,
        steps_config=form_data.get("steps_config"),
        success_config=form_data.get("success_config") or {},
        data_grid_attachments=form_data.get("data_grid_attachments"),
        layout_config=form_data.get("layout_config"),
    )
    db.add(new_form)

    for f in raw_fields:
        if not isinstance(f, dict) or not f.get("field_id"):
            continue
        db.add(FormField(
            id=str(_uuid.uuid4()),
            form_id=new_form_id,
            field_id=str(f["field_id"]),
            label=f.get("label"),
            is_required=bool(f.get("is_required") or False),
            display_order=int(f.get("display_order") or 0),
            col_span=int(f.get("col_span") or 2),
            step_number=int(f.get("step_number") or 0),
            field_type_override=f.get("field_type_override"),
            visibility_condition=f.get("visibility_condition"),
            validation_rules=f.get("validation_rules"),
            lookup_id=f.get("lookup_id"),
        ))

    await db.commit()
    return {"form_id": new_form_id, "name": new_form.name}


async def _authorize_form_submit(perm: PermissionService, user_id: str, app_id: str, form, data) -> None:
    """Who may save through a form.

    A form is a screen for writing its table, so either grant is enough:
      - 'run' on the form (or forms), or
      - the record permission the save needs on the form's table — create for
        a new record, edit for an existing one — plus, for child rows in the
        submission, create / edit / delete on each child table.
    Without the second path a role allowed to add Stock Requests in the grid
    was refused by the Stock Request form on the same page.
    """
    if await perm.check_permission(user_id, app_id, "form", "run", form.id):
        return
    action = "edit" if data.record_id else "create"
    needed: list[tuple[str, str]] = [(action, form.table_id)]
    for section in form.child_sections or []:
        sid, child = section.get("id"), section.get("child_table_id")
        if not child:
            continue
        rows = (data.child_records or {}).get(sid) or []
        if any(not r.get("id") for r in rows):
            needed.append(("create", child))
        if any(r.get("id") for r in rows):
            needed.append(("edit", child))
        if (data.child_deletes or {}).get(sid):
            needed.append(("delete", child))
    for act, table_id in needed:
        if not await perm.check_permission(user_id, app_id, "record", act, table_id):
            raise ForbiddenError(
                f"You don't have permission to {act} these records — ask an admin to "
                f"allow '{act}' on the table (or 'run' on this form) for your role."
            )


@router.post("/forms/{form_id}/submit", response_model=dict[str, Any], status_code=201, tags=["forms"])
async def submit_form(
    form_id: str,
    data: FormSubmitRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    app_id = await _form_app_id(form_id, db)
    perm = PermissionService(db)
    service = FormService(db)
    form = await service.get_form(form_id)
    await _authorize_form_submit(perm, current_user.id, app_id, form, data)
    # The role's field security applies to form saves like any other write:
    # columns read-only or hidden for this role are dropped from the payload
    # (their defaults / link fills still apply server-side).
    blocked = (
        await perm.build_readonly_columns(current_user.id, app_id, form.table_id)
        | await perm.build_hidden_columns(current_user.id, app_id, form.table_id)
    )
    try:
        return await service.submit_form(
            form_id,
            field_values=data.data,
            child_records=data.child_records,
            child_deletes=data.child_deletes,
            submitter_id=current_user.id,
            record_id=data.record_id,
            context_values=data.context_values,
            submitter=ActorContext.from_user(current_user),
            blocked_columns=set(blocked),
        )
    except Exception as exc:
        import traceback
        logger.error("form_submit_failed", form_id=form_id, record_id=data.record_id, error=str(exc), traceback=traceback.format_exc())
        raise
