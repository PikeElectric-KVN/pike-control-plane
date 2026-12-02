import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, ValidationError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.report import ReportCreate, ReportResponse, ReportUpdate, ReportDataResponse
from app.services.permission_service import PermissionService
from app.services.report_service import ReportService

router = APIRouter()

# Maps report_type values to the permission resource type
_REPORT_TYPE_RESOURCE: dict[str, str] = {
    "chart": "chart",
    "kanban": "kanban",
    "map": "map",
    "schedule": "schedule",
    "timesheet": "timesheet",
}


def _parse_json_param(name: str, raw: str | None):
    """Decode a JSON-encoded query parameter, or 422 if it will not decode.

    `json.JSONDecodeError` is not a `PikeException`, so an unguarded parse falls
    through to the catch-all handler in main.py and answers 500 — a server fault
    raised by a malformed query string the client controls.
    """
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{name} must be valid JSON: {exc.msg}") from exc


def _resource_for(report_type: str | None) -> str:
    """Return the permission resource type for a given report_type."""
    return _REPORT_TYPE_RESOURCE.get(report_type or "", "report")


async def _report_context(report_id: str, db: AsyncSession) -> tuple[str, str]:
    """Return (app_id, report_type) for a report."""
    row = (await db.execute(
        text("SELECT app_id, report_type FROM reports WHERE id = :id"), {"id": report_id}
    )).fetchone()
    return (row[0], row[1]) if row else ("", "report")


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


@router.get("/apps/{app_id}/reports", response_model=PaginatedResponse[ReportResponse], tags=["reports"])
async def list_reports(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[ReportResponse]:
    # Determine which report-family resource types the user can view
    perm = PermissionService(db)
    viewable: set[str] = set()
    for rt in ["report", "chart", "kanban", "map", "schedule", "timesheet"]:
        if await perm.check_permission(current_user.id, app_id, rt, "view"):
            viewable.add(rt)
    if not viewable:
        raise ForbiddenError("You do not have view permission on any report type")

    service = ReportService(db)
    reports, _ = await service.list_reports_by_app(app_id=app_id, offset=0, limit=10000)
    filtered = [r for r in reports if _resource_for(r.report_type) in viewable]
    page = filtered[offset: offset + limit]
    return PaginatedResponse(
        items=[ReportResponse.model_validate(r) for r in page],
        total=len(filtered),
        offset=offset,
        limit=limit,
    )


@router.post("/apps/{app_id}/reports", response_model=ReportResponse, status_code=201, tags=["reports"])
async def create_report(
    app_id: str,
    data: ReportCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> ReportResponse:
    resource = _resource_for(getattr(data, "report_type", None))
    await _require(PermissionService(db), current_user.id, app_id, resource, "create")
    service = ReportService(db)
    report = await service.create_report(app_id=app_id, data=data, actor_id=current_user.id)
    return ReportResponse.model_validate(report)


@router.get("/reports/{report_id}", response_model=ReportResponse, tags=["reports"])
async def get_report(
    report_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ReportResponse:
    app_id, report_type = await _report_context(report_id, db)
    await _require(PermissionService(db), current_user.id, app_id, _resource_for(report_type), "view")
    service = ReportService(db)
    report = await service.get_report(report_id)
    return ReportResponse.model_validate(report)


@router.patch("/reports/{report_id}", response_model=ReportResponse, tags=["reports"])
async def update_report(
    report_id: str,
    data: ReportUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ReportResponse:
    app_id, report_type = await _report_context(report_id, db)
    await _require(PermissionService(db), current_user.id, app_id, _resource_for(report_type), "edit")
    service = ReportService(db)
    report = await service.update_report(report_id, data, actor_id=current_user.id)
    return ReportResponse.model_validate(report)


@router.get("/reports/{report_id}/data", response_model=ReportDataResponse, tags=["reports"])
async def get_report_data(
    report_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(500, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    search: str = Query(""),
    scope_chain: str | None = Query(None),
    lookup_matches: str | None = Query(None),
) -> ReportDataResponse:
    app_id, report_type = await _report_context(report_id, db)
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, _resource_for(report_type), "view")
    service = ReportService(db)
    report = await service.get_report(report_id)
    parsed_scope = _parse_json_param("scope_chain", scope_chain)
    parsed_lm: list[dict] | None = _parse_json_param("lookup_matches", lookup_matches)
    rls_where = None
    hidden_for_search: set[str] = set()
    if report.table_id:
        # Access is the report's own grant (a role may be given reports without
        # the underlying table), but the rows are still the ones its row filter
        # allows — which is also what every chart / KPI on the report aggregates.
        rls_where = await perm.build_rls_where(current_user.id, app_id, report.table_id)
        hidden_for_search = await perm.build_hidden_columns(current_user.id, app_id, report.table_id)
    result = await service.get_report_data(
        report, limit=limit, offset=offset, search=search, scope_chain=parsed_scope,
        lookup_matches=parsed_lm, rls_where=rls_where, hidden_columns=hidden_for_search,
        actor_id=current_user.id,
    )
    # Apply column-level security — hidden fields are masked (***** ) so the
    # report can't leak values the role isn't allowed to see. Table-based
    # reports map columns to that table's hidden fields; view-based reports have
    # arbitrary SQL columns with no field mapping, so we mask by NAME against
    # every field hidden for the role across the app (errs toward over-masking).
    if report.table_id:
        hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, report.table_id)
        result.rows = PermissionService.mask_hidden_columns(result.rows, hidden_cols)
    elif report.view_id:
        hidden_cols = await perm.build_hidden_columns_all_tables(current_user.id, app_id)
        result.rows = PermissionService.mask_hidden_columns(result.rows, hidden_cols)
    return result


@router.delete("/reports/{report_id}", status_code=204, tags=["reports"])
async def delete_report(
    report_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id, report_type = await _report_context(report_id, db)
    await _require(PermissionService(db), current_user.id, app_id, _resource_for(report_type), "delete")
    service = ReportService(db)
    await service.delete_report(report_id, actor_id=current_user.id)


@router.get("/reports/{report_id}/export", tags=["reports"])
async def export_report(
    report_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Return a self-contained JSON document of a report, suitable for
    re-importing into another app.

    `table_id` and `view_id` are kept as-is; the importer doesn't verify
    they exist in the target app, so the user may need to re-bind.
    `published_config` is dropped — imports always come in as drafts.
    """
    from sqlalchemy import select
    from app.models.report import Report
    from app.core.errors import NotFoundError

    report = (await db.execute(select(Report).where(Report.id == report_id))).scalar_one_or_none()
    if report is None:
        raise NotFoundError("Report not found")
    await _require(PermissionService(db), current_user.id, report.app_id, _resource_for(report.report_type), "view")

    return {
        "format": "pike-report",
        "version": 1,
        "report": {
            "name": report.name,
            "report_type": report.report_type,
            "table_id": report.table_id,
            "view_id": report.view_id,
            "config": report.config or {},
        },
    }


@router.post("/apps/{app_id}/reports/import", tags=["reports"])
async def import_report(
    app_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Create a new report from an exported JSON document.

    Caveats:
      - `table_id` and `view_id` are kept as-is; rebind manually if they
        don't exist in the target app.
      - The report imports as a draft (no `published_config`).
    """
    import uuid as _uuid
    from app.models.report import Report
    from app.core.errors import ValidationError

    if not isinstance(payload, dict) or payload.get("format") != "pike-report":
        raise ValidationError("Invalid report export — missing 'format: pike-report' marker.")

    report_data = payload.get("report") or {}
    if not isinstance(report_data, dict) or not report_data.get("name"):
        raise ValidationError("Invalid report export — report.name is required.")

    report_type = str(report_data.get("report_type") or "table")
    await _require(PermissionService(db), current_user.id, app_id, _resource_for(report_type), "create")

    new_report_id = str(_uuid.uuid4())
    new_report = Report(
        id=new_report_id,
        app_id=app_id,
        name=str(report_data["name"]),
        report_type=report_type,
        table_id=report_data.get("table_id"),
        view_id=report_data.get("view_id"),
        config=report_data.get("config") or {},
        published_config=None,
    )
    db.add(new_report)
    await db.commit()
    return {"report_id": new_report_id, "name": new_report.name}


@router.post("/reports/{report_id}/publish", response_model=ReportResponse, tags=["reports"])
async def publish_report(
    report_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ReportResponse:
    app_id, report_type = await _report_context(report_id, db)
    await _require(PermissionService(db), current_user.id, app_id, _resource_for(report_type), "edit")
    service = ReportService(db)
    report = await service.publish_report(report_id)
    return ReportResponse.model_validate(report)
