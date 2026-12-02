import csv
import io
import json
import re
from typing import Annotated, Any

from openpyxl import load_workbook

from fastapi import APIRouter, Depends, Form, Query, Response, UploadFile
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.actor import ActorContext
from app.api.deps import ActingApp, acting_app_for_table, get_current_user, get_db
from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.core.logger import get_logger
from app.models.user import User
from app.services.permission_service import PermissionService
from app.services.record_service import RecordService

logger = get_logger(__name__)
router = APIRouter()


# Operators that compare against a value and need a non-empty value to be meaningful.
_VALUE_OPS = {"eq", "neq", "gt", "lt", "gte", "lte", "contains", "starts_with", "in"}
# Operators that take no value.
_NULLARY_OPS = {"is_null", "is_not_null"}

_SQL_COMPARATORS = {"eq": "=", "neq": "!=", "gt": ">", "lt": "<", "gte": ">=", "lte": "<="}


_USER_ID_TOKENS = ("current_user", "{{current_user}}")
_USER_EMAIL_TOKENS = ("current_user_email", "{{current_user_email}}")

# The column `in_related` matches against; a related table is joined on its id.
_PHYSICAL_NAME_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)?$")


def _resolve_current_user(value: Any, user_id: str, user_email: str | None = None) -> Any:
    """Replace the current-user placeholders (from the UI or builder tool) with
    the caller's id or email."""
    if value in _USER_ID_TOKENS:
        return user_id
    if value in _USER_EMAIL_TOKENS:
        return user_email
    return value


def _build_condition_sql(
    cond: dict, idx: int, user_id: str,
    user_email: str | None = None,
    related_tables: dict[str, str] | None = None,
    key_prefix: str = "rls",
) -> tuple[str, dict] | None:
    """Translate a single row-filter condition into a (sql_fragment, params) tuple.

    Returns None if the condition is malformed (and should be skipped).
    """
    field = cond.get("field")
    op = cond.get("op", "eq")
    raw_value = cond.get("value")
    value = _resolve_current_user(raw_value, user_id, user_email)

    if not field or not isinstance(field, str):
        return None
    # Physical columns are created lowercased (see ProvisioningService.add_column_safe),
    # so lowercase the display-name-derived field to match the real column.
    col = field.lower()
    # Validate the column name to prevent SQL injection — only after lowercasing.
    if not re.match(r"^[a-z0-9_]+$", col):
        return None

    # Unique param key per condition so the same field used twice doesn't collide.
    param_key = f"{key_prefix}_{idx}_{col}"

    if op == "in_related":
        # `col` holds ids of rows in another table; keep this row when the row it
        # points at passes `value`'s own conditions — e.g. a leave request is
        # visible when its employee's email is the caller's. One level deep:
        # conditions inside are plain comparisons, never another in_related.
        # Anything unresolvable matches NOTHING rather than being skipped, so a
        # broken relation can't silently widen what the role sees.
        if not isinstance(value, dict):
            return "FALSE", {}
        phys = (related_tables or {}).get(str(value.get("table_id") or ""))
        if not phys or not _PHYSICAL_NAME_RE.match(phys):
            return "FALSE", {}
        sub_conds = [
            c for c in (value.get("conditions") or [])
            if isinstance(c, dict) and c.get("op") != "in_related"
        ]
        sub = _build_rls_where(
            {"conditions": sub_conds, "logic": value.get("logic", "AND")},
            user_id, user_email, key_prefix=param_key,
        )
        if sub is None:
            return "FALSE", {}
        sub_sql, sub_params = sub
        return f'"{col}" IN (SELECT "id" FROM {phys} WHERE {sub_sql})', sub_params

    if op in _NULLARY_OPS:
        sql = "IS NULL" if op == "is_null" else "IS NOT NULL"
        return f'"{col}" {sql}', {}

    if op in _VALUE_OPS:
        # A value-comparing condition with no value is not meaningful — skip it.
        # An email placeholder for a caller with no email matches nothing: the
        # filter exists to narrow, and skipping it would lift the restriction.
        if value is None or (isinstance(value, str) and value == ""):
            return ("FALSE", {}) if raw_value in _USER_EMAIL_TOKENS else None

        if raw_value in _USER_EMAIL_TOKENS and op in ("eq", "neq"):
            # Emails are typed by hand into HR-style tables; compare them the way
            # people read them, not byte for byte.
            return (
                f'LOWER(CAST("{col}" AS TEXT)) {_SQL_COMPARATORS[op]} LOWER(:{param_key})',
                {param_key: value},
            )
        if op in _SQL_COMPARATORS:
            return f'"{col}" {_SQL_COMPARATORS[op]} :{param_key}', {param_key: value}
        if op == "contains":
            return f'"{col}" LIKE :{param_key}', {param_key: f"%{value}%"}
        if op == "starts_with":
            return f'"{col}" LIKE :{param_key}', {param_key: f"{value}%"}
        if op == "in":
            if not isinstance(value, list) or not value:
                return None
            keys = [f"{param_key}_{i}" for i in range(len(value))]
            return (
                f'"{col}" IN ({", ".join(":" + k for k in keys)})',
                dict(zip(keys, value)),
            )

    return None


def _build_rls_where(
    filter_expr: dict, user_id: str,
    user_email: str | None = None,
    related_tables: dict[str, str] | None = None,
    key_prefix: str = "rls",
) -> tuple[str, dict] | None:
    """Convert a RowSecurityFilter expression to a (sql_fragment, params) tuple.

    Stored format (see CustomRoleService.batch_set_row_filters):
        {"conditions": [{"field": ..., "op": ..., "value": ...}], "logic": "AND" | "OR"}

    `value` may be `{{current_user}}` / `{{current_user_email}}`. An `in_related`
    condition's value is `{"table_id", "conditions", "logic"}`; `related_tables`
    maps those table ids to physical names. Callers should go through
    `PermissionService.build_rls_where`, which resolves both.

    Semantics are allow-list: the resulting fragment is ANDed into the query's WHERE
    so the role sees only rows matching the filter. Returns None if no valid condition
    is produced (caller then applies no restriction).
    """
    if not isinstance(filter_expr, dict):
        return None

    conditions = filter_expr.get("conditions") or []
    logic = "OR" if str(filter_expr.get("logic", "AND")).upper() == "OR" else "AND"

    fragments: list[str] = []
    params: dict = {}
    for idx, cond in enumerate(conditions):
        if not isinstance(cond, dict):
            continue
        built = _build_condition_sql(
            cond, idx, user_id, user_email, related_tables, key_prefix,
        )
        if built is None:
            continue
        sql, cond_params = built
        fragments.append(sql)
        params.update(cond_params)

    if not fragments:
        return None

    joined = f" {logic} ".join(fragments)
    # Wrap so it composes safely with the other ANDed WHERE parts at the call site.
    return f"({joined})", params


async def _deny(db: AsyncSession, user_id: str, org_id: str, app_id: str, action: str, table_id: str) -> None:
    """Emit a PERMISSION_DENIED audit event then raise ForbiddenError."""
    await emit_event(
        db=db,
        org_id=org_id,
        event_category=EventCategory.ADMIN,
        event_type=EventType.PERMISSION_DENIED,
        actor_id=user_id,
        app_id=app_id,
        resource_type="table",
        resource_id=table_id,
        after={"action": action, "reason": "insufficient_permission"},
        status="failure",
    )
    raise ForbiddenError(f"You do not have permission to {action} records in this table")


# Replaced by `acting_app_for_table` (app/api/deps.py). The old helper resolved a
# table to its OWNER app, which meant a user working in one app had their
# permissions checked against a different app entirely whenever the table was a
# sibling's — and tables are visible org-wide, so that is a normal case, not an
# edge one.


@router.get("/tables/{table_id}/records", response_model=PaginatedResponse[dict[str, Any]], tags=["records"])
async def list_records(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=2000),
    filter_col: str | None = Query(None),
    filter_val: str | None = Query(None),
    search: str | None = Query(None),
    search_fields: str | None = Query(
        None,
        description="Comma-separated columns `search` matches (any type, as text). "
        "Default: every text column. A form's record picker sends its configured list.",
    ),
    sort_col: str | None = Query(None),
    sort_dir: str = Query("asc", pattern="^(asc|desc)$"),
    scope_chain: str | None = Query(None),
    lookup_matches: str | None = Query(None),
    filters: str | None = Query(
        None,
        description='JSON array of column conditions, ANDed together, e.g. '
        '[{"col":"status","op":"in","values":["open","blocked"]},'
        '{"col":"due","op":"between","value":"2026-01-01","value2":"2026-03-31"}]. '
        'Ops: eq, neq, contains, gt, lt, gte, lte, is_empty, is_not_empty, in, between.',
    ),
    updated_since: str | None = Query(
        None,
        description="ISO-8601 timestamp; return only records with updated_at strictly "
        "greater than this (for incremental/offline sync).",
    ),
) -> PaginatedResponse[dict[str, Any]]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)

    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    parsed_scope_chain: list[dict] | None = None
    if scope_chain:
        try:
            parsed_scope_chain = json.loads(scope_chain)
        except (json.JSONDecodeError, ValueError):
            parsed_scope_chain = None

    parsed_lm: list[dict] | None = None
    if lookup_matches:
        try:
            parsed_lm = json.loads(lookup_matches)
        except (json.JSONDecodeError, ValueError):
            parsed_lm = None

    parsed_filters: list[dict] | None = None
    if filters:
        try:
            parsed = json.loads(filters)
            parsed_filters = parsed if isinstance(parsed, list) else None
        except (json.JSONDecodeError, ValueError):
            parsed_filters = None

    # Apply row-level security filter
    rls_where = await perm.build_rls_where(current_user.id, app_id, table_id)

    # Column-level security: a hidden column is never searched (a match would
    # reveal its value), and its values are masked in the result.
    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    parsed_search_fields: list[str] | None = None
    if search_fields:
        hidden_lower = {str(c).lower() for c in hidden_cols}
        parsed_search_fields = [
            c.strip() for c in search_fields.split(",")
            if c.strip() and c.strip().lower() not in hidden_lower
        ] or None

    service = RecordService(db, acting_app_id=app_id)
    records, total = await service.list_records(
        table_id, offset=offset, limit=limit,
        filter_col=filter_col, filter_val=filter_val,
        search=search, sort_col=sort_col, sort_dir=sort_dir,
        scope_chain=parsed_scope_chain,
        rls_where=rls_where,
        lookup_matches=parsed_lm,
        updated_since=updated_since,
        filters=parsed_filters,
        search_fields=parsed_search_fields,
    )

    # Hidden values are masked (***** ) rather than dropped, so the column
    # still renders without leaking the data.
    records = PermissionService.mask_hidden_columns(records, hidden_cols)

    return PaginatedResponse(items=records, total=total, offset=offset, limit=limit)


@router.post("/tables/{table_id}/records", response_model=dict[str, Any], status_code=201, tags=["records"])
async def create_record(
    table_id: str,
    data: dict[str, Any],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> dict[str, Any]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)

    if not await perm.check_permission(current_user.id, app_id, "record", "create", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "create", table_id)

    # Strip read-only AND hidden fields from incoming data — neither may be
    # written by this role (a hidden field arrives masked, never the real value).
    readonly_cols = await perm.build_readonly_columns(current_user.id, app_id, table_id)
    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    data = PermissionService.strip_readonly_from_input(data, readonly_cols | hidden_cols)

    service = RecordService(db, acting_app_id=app_id)
    record = await service.create_record(
        table_id, data, actor_id=current_user.id, actor=ActorContext.from_user(current_user),
    )

    # Mask hidden columns in response
    return PermissionService.mask_hidden_columns([record], hidden_cols)[0]


@router.patch("/tables/{table_id}/records/{record_id}", response_model=dict[str, Any], tags=["records"])
async def update_record(
    table_id: str,
    record_id: str,
    data: dict[str, Any],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> dict[str, Any]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)

    if not await perm.check_permission(current_user.id, app_id, "record", "edit", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "edit", table_id)

    service = RecordService(db, acting_app_id=app_id)

    # Row-level security applies to writes the same as reads: a role restricted
    # to a row subset must not be able to update rows outside it by id. 404 (not
    # 403) so the filtered-out row's existence isn't revealed.
    rls_where = await perm.build_rls_where(current_user.id, app_id, table_id)
    if rls_where and not await service.is_row_visible(table_id, record_id, rls_where):
        from app.core.errors import NotFoundError
        raise NotFoundError(f"Record {record_id} not found")

    # Strip read-only AND hidden fields from incoming data — neither may be
    # written by this role (a hidden field arrives masked, never the real value).
    readonly_cols = await perm.build_readonly_columns(current_user.id, app_id, table_id)
    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    data = PermissionService.strip_readonly_from_input(data, readonly_cols | hidden_cols)

    record = await service.update_record(
        table_id, record_id, data, actor_id=current_user.id, actor=ActorContext.from_user(current_user),
    )

    return PermissionService.mask_hidden_columns([record], hidden_cols)[0]


@router.post("/tables/{table_id}/records/bulk", response_model=list[dict[str, Any]], status_code=201, tags=["records"])
async def bulk_create_records(
    table_id: str,
    data: list[dict[str, Any]],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    upsert_key: str | None = Query(None),
    apply_defaults: bool = Query(
        True, description="Fill default values / auto-fill on new rows. Turn off to import data verbatim.",
    ),
) -> list[dict[str, Any]]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)

    if not await perm.check_permission(current_user.id, app_id, "record", "create", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "create", table_id)

    readonly_cols = await perm.build_readonly_columns(current_user.id, app_id, table_id)
    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    data = [PermissionService.strip_readonly_from_input(row, readonly_cols | hidden_cols) for row in data]

    service = RecordService(db, acting_app_id=app_id)
    records = await service.bulk_create_records(
        table_id, data, actor_id=current_user.id, upsert_key=upsert_key,
        actor=ActorContext.from_user(current_user), apply_defaults=apply_defaults,
    )

    return PermissionService.mask_hidden_columns(records, hidden_cols)


@router.post("/tables/{table_id}/formula-preview", response_model=dict[str, Any], tags=["records"])
async def formula_preview(
    table_id: str,
    data: dict[str, Any],
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> dict[str, Any]:
    """Evaluate formula fields against provided values and return the computed results."""
    app_id, _org_id = acting.acting, acting.org_id
    if not await PermissionService(db).check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    from app.services.formula_service import apply_formulas

    # The same computed columns a saved record gets: the column's own formula
    # plus this app's formula rules.
    formula_fields = await RecordService(db, acting_app_id=app_id)._get_formula_fields(table_id)
    if not formula_fields:
        return {}

    values: dict[str, Any] = data.get("values", {})
    record = dict(values)
    apply_formulas([record], formula_fields)

    return {name: record.get(name) for name, *_ in formula_fields}


@router.get("/tables/{table_id}/records/export-excel", tags=["records"])
async def export_excel(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    columns: str | None = None,
) -> Response:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)

    try:
        service = RecordService(db, acting_app_id=app_id)
        # `columns` (comma-separated, in grid order) restricts the export to the
        # data grid's visible columns; absent → export all (PITAI-302).
        col_list = [c.strip() for c in columns.split(",") if c.strip()] if columns else None
        xlsx_bytes = await service.export_to_excel_bytes(
            table_id, columns=col_list, hidden_columns=hidden_cols,
            rls_where=await perm.build_rls_where(current_user.id, app_id, table_id),
        )
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f"attachment; filename=table_{table_id}.xlsx"},
        )
    except Exception as exc:
        import traceback
        logger.error("export_excel_failed", table_id=table_id, error=str(exc), traceback=traceback.format_exc())
        raise


@router.post("/tables/{table_id}/records/import-excel", tags=["records"])
async def import_excel(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    file: UploadFile,
    unique_fields: str = Form(default="[]"),
) -> dict[str, int]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "create", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "create", table_id)

    try:
        unique_field_list: list[str] = json.loads(unique_fields)
    except (json.JSONDecodeError, ValueError):
        unique_field_list = []

    try:
        contents = await file.read()
        wb = load_workbook(filename=io.BytesIO(contents), read_only=True, data_only=True)
        ws = wb.active
        rows_iter = iter(ws.iter_rows(values_only=True))

        header_row = next(rows_iter, None)
        if not header_row:
            return {"created": 0, "updated": 0}

        headers = [str(h).strip() if h is not None else "" for h in header_row]

        # Fetch known writable columns + their types so we can coerce values
        # and discard Excel columns that don't exist in the table.
        schema_result = await db.execute(
            text(
                "SELECT name, label, field_type FROM fields "
                "WHERE table_id = :tid AND field_type != 'formula' AND is_system = false"
            ),
            {"tid": table_id},
        )
        field_type_map: dict[str, str] = {}
        # Map a header to a column by column name OR display label — the grid
        # export uses display labels as headers.
        header_to_col: dict[str, str] = {}
        for nm, lbl, ft in schema_result.fetchall():
            field_type_map[nm] = ft
            header_to_col[nm] = nm
            if lbl:
                header_to_col[lbl] = nm

        def coerce(val: Any, ft: str) -> Any:
            """Convert an Excel cell value to the Python type asyncpg expects."""
            from datetime import date, datetime
            # openpyxl already returns date/datetime objects for those cells;
            # only coerce when the value is a string (e.g. CSV-style xlsx).
            if val is None or val == "":
                return None
            if ft in ("number", "decimal", "currency", "float"):
                try:
                    return float(val)
                except (ValueError, TypeError):
                    return None
            if ft in ("integer", "int"):
                try:
                    return int(float(str(val)))
                except (ValueError, TypeError):
                    return None
            if ft in ("boolean", "checkbox"):
                if isinstance(val, bool):
                    return val
                return str(val).lower() in ("true", "1", "yes", "on")
            if ft == "date":
                if isinstance(val, date):
                    return val
                try:
                    return datetime.strptime(str(val).strip(), "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    try:
                        return datetime.strptime(str(val).strip(), "%m/%d/%Y").date()
                    except (ValueError, TypeError):
                        return None
            if ft in ("datetime", "timestamp"):
                if isinstance(val, datetime):
                    return val
                try:
                    return datetime.fromisoformat(str(val).strip())
                except (ValueError, TypeError):
                    return None
            return str(val)  # text, email, url, phone, etc.

        readonly_cols = await perm.build_readonly_columns(current_user.id, app_id, table_id)

        # Build label→id reverse maps for relation fields so Excel display names resolve to UUIDs
        service = RecordService(db, acting_app_id=app_id)
        relation_id_maps = await service._build_relation_id_maps(table_id)

        rows: list[dict[str, Any]] = []
        for raw_row in rows_iter:
            raw_val: dict[str, Any] = {}
            for i, v in enumerate(raw_row):
                if i >= len(headers) or not headers[i]:
                    continue
                key = header_to_col.get(headers[i])
                if not key:
                    continue
                raw_val[key] = v if v is not None else ""
            row_dict: dict[str, Any] = {
                col: coerce(str(v), field_type_map[col])
                for col, v in raw_val.items()
            }
            # Resolve relation display names → UUIDs
            for col, id_map in relation_id_maps.items():
                if col in row_dict and row_dict[col] is not None:
                    cell = str(row_dict[col])
                    if cell in id_map:
                        row_dict[col] = id_map[cell]
            # Drop None values for columns not in unique_fields (keeps INSERT lean)
            row_dict = {k: v for k, v in row_dict.items() if v is not None}
            row_dict = PermissionService.strip_readonly_from_input(row_dict, readonly_cols)
            if row_dict:
                rows.append(row_dict)

        wb.close()

        return await service.bulk_upsert_records(table_id, rows, unique_field_list, actor_id=current_user.id)
    except Exception as exc:
        import traceback
        logger.error("import_excel_failed", table_id=table_id, error=str(exc), traceback=traceback.format_exc())
        raise


# ── CSV variants ────────────────────────────────────────────────────────────
#
# Mirror the Excel endpoints above using Python's stdlib `csv` module. The
# value-coercion + relation-resolution logic is shared with import_excel so
# both paths produce the same row shape before hitting `bulk_upsert_records`.


def _coerce_csv_value(val: Any, ft: str) -> Any:
    """CSV-source coercion: same shape as the Excel path's coerce(), but the
    input is always a string (or None) since `csv.DictReader` yields strings.
    Kept separate so this file remains scannable instead of one mega-coerce
    living in two places."""
    from datetime import date, datetime
    if val is None or val == "":
        return None
    s = str(val).strip()
    if ft in ("number", "decimal", "currency", "float"):
        try:
            return float(s)
        except (ValueError, TypeError):
            return None
    if ft in ("integer", "int"):
        try:
            return int(float(s))
        except (ValueError, TypeError):
            return None
    if ft in ("boolean", "checkbox"):
        return s.lower() in ("true", "1", "yes", "on")
    if ft == "date":
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            try:
                return datetime.strptime(s, "%m/%d/%Y").date()
            except (ValueError, TypeError):
                return None
    if ft in ("datetime", "timestamp"):
        try:
            return datetime.fromisoformat(s)
        except (ValueError, TypeError):
            return None
    return s


@router.get("/tables/{table_id}/records/export-csv", tags=["records"])
async def export_csv(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> Response:
    """Export every record in the table as CSV. Mirrors export-excel — the
    DataGrid viewer adds per-grid column-override post-processing on top of
    this raw export when needed."""
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)

    service = RecordService(db, acting_app_id=app_id)
    # Fetch ALL rows — the export endpoint pages through internally. The
    # service exposes a paginated list_records; we bypass paging by asking
    # for the full set in one go via a large limit. (Same semantics that
    # `listAllRecords` uses on the frontend.)
    rows, _total = await service.list_records(
        table_id=table_id, offset=0, limit=100_000,
        rls_where=await perm.build_rls_where(current_user.id, app_id, table_id),
    )

    # Column order = field-table order, excluding system audit columns and
    # any fields hidden for the current user's role by field-level security.
    cols_result = await db.execute(
        text("SELECT name FROM fields WHERE table_id = :tid ORDER BY display_order, name"),
        {"tid": table_id},
    )
    columns = [r[0] for r in cols_result.fetchall() if r[0] not in hidden_cols]

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_csv_cell(row.get(c)) for c in columns])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=table_{table_id}.csv"},
    )


def _csv_cell(v: Any) -> str:
    """Render a value for a CSV cell. None → empty; lists/dicts → JSON; rest → str()."""
    if v is None:
        return ""
    if isinstance(v, (list, dict)):
        return json.dumps(v, default=str)
    return str(v)


@router.post("/tables/{table_id}/records/import-csv", tags=["records"])
async def import_csv(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    file: UploadFile,
    unique_fields: str = Form(default="[]"),
) -> dict[str, int]:
    """Upsert records from a CSV file. Header row maps to column names; cells
    that don't correspond to a writable field are silently dropped."""
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "create", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "create", table_id)

    try:
        unique_field_list: list[str] = json.loads(unique_fields)
    except (json.JSONDecodeError, ValueError):
        unique_field_list = []

    try:
        contents = (await file.read()).decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(contents))
        if not reader.fieldnames:
            return {"created": 0, "updated": 0}

        schema_result = await db.execute(
            text(
                "SELECT name, label, field_type FROM fields "
                "WHERE table_id = :tid AND field_type != 'formula' AND is_system = false"
            ),
            {"tid": table_id},
        )
        field_type_map: dict[str, str] = {}
        # Resolve a header to a column by BOTH column name AND display label —
        # the data-grid CSV export uses display labels ("Emp Number") as headers,
        # so importing that file must map them back to the column (emp_number).
        header_to_col: dict[str, str] = {}
        for nm, lbl, ft in schema_result.fetchall():
            field_type_map[nm] = ft
            header_to_col[nm] = nm
            if lbl:
                header_to_col[lbl] = nm

        readonly_cols = await perm.build_readonly_columns(current_user.id, app_id, table_id)
        service = RecordService(db, acting_app_id=app_id)
        relation_id_maps = await service._build_relation_id_maps(table_id)

        rows: list[dict[str, Any]] = []
        for raw_row in reader:
            row_dict: dict[str, Any] = {}
            for col, cell in raw_row.items():
                key = header_to_col.get((col or "").strip())
                if not key:
                    continue
                row_dict[key] = _coerce_csv_value(cell, field_type_map[key])
            # Resolve relation display names → UUIDs
            for col, id_map in relation_id_maps.items():
                if col in row_dict and row_dict[col] is not None:
                    cell_s = str(row_dict[col])
                    if cell_s in id_map:
                        row_dict[col] = id_map[cell_s]
            # Drop None values so INSERTs stay lean
            row_dict = {k: v for k, v in row_dict.items() if v is not None}
            row_dict = PermissionService.strip_readonly_from_input(row_dict, readonly_cols)
            if row_dict:
                rows.append(row_dict)

        return await service.bulk_upsert_records(
            table_id, rows, unique_field_list, actor_id=current_user.id,
        )
    except Exception as exc:
        import traceback
        logger.error(
            "import_csv_failed", table_id=table_id, error=str(exc),
            traceback=traceback.format_exc(),
        )
        raise


@router.get("/tables/{table_id}/records/labels", response_model=dict[str, str], tags=["records"])
async def record_labels(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    ids: str = Query("", description="Comma-separated record ids (max 500)."),
    field: str | None = Query(None, description="Column to name records by; default: the table's title column."),
) -> dict[str, str]:
    """Names for a batch of records — ``{id: label}`` by the table's title
    column. Link cells, record-page headers and breadcrumbs use this instead of
    loading whole tables. Row filters and hidden columns apply."""
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)
    rls_where = await perm.build_rls_where(current_user.id, app_id, table_id)
    hidden = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    service = RecordService(db, acting_app_id=app_id)
    return await service.record_labels(
        table_id, [i.strip() for i in ids.split(",") if i.strip()],
        rls_where=rls_where, hidden=set(hidden), field=field,
    )


@router.get("/tables/{table_id}/records/{record_id}/children", response_model=list[dict[str, Any]], tags=["records"])
async def record_children(
    table_id: str,
    record_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> list[dict[str, Any]]:
    """The child lists shown on a record page: every column (in any table)
    that links to this table, with how many rows point at this record — only
    tables the caller may view, counted through their row filters."""
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)
    service = RecordService(db, acting_app_id=app_id)
    out: list[dict[str, Any]] = []
    for link in await service.child_links(table_id):
        child = link["table_id"]
        if not await perm.check_permission(current_user.id, app_id, "record", "view", child):
            continue
        if link["fk_column"] in await perm.build_hidden_columns(current_user.id, app_id, child):
            continue
        rls = await perm.build_rls_where(current_user.id, app_id, child)
        out.append({
            **link,
            "count": await service.count_children(child, link["fk_column"], record_id, rls),
        })
    return out


@router.get("/tables/{table_id}/records/{record_id}", response_model=dict[str, Any], tags=["records"])
async def get_record(
    table_id: str,
    record_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> dict[str, Any]:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    # Apply row-level security — fetch the record only if it passes the RLS filter
    rls_where = await perm.build_rls_where(current_user.id, app_id, table_id)

    service = RecordService(db, acting_app_id=app_id)
    rows, _ = await service.list_records(
        table_id, filter_col="id", filter_val=record_id, limit=1, rls_where=rls_where,
    )
    if not rows:
        from app.core.errors import NotFoundError
        raise NotFoundError(f"Record {record_id} not found")
    hidden_cols = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    return PermissionService.mask_hidden_columns(rows, hidden_cols)[0]


@router.delete("/tables/{table_id}/records/{record_id}", status_code=204, tags=["records"])
async def delete_record(
    table_id: str,
    record_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> None:
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)

    if not await perm.check_permission(current_user.id, app_id, "record", "delete", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "delete", table_id)

    service = RecordService(db, acting_app_id=app_id)

    # Row-level security applies to deletes too — same gate as update_record.
    rls_where = await perm.build_rls_where(current_user.id, app_id, table_id)
    if rls_where and not await service.is_row_visible(table_id, record_id, rls_where):
        from app.core.errors import NotFoundError
        raise NotFoundError(f"Record {record_id} not found")

    await service.delete_record(table_id, record_id, actor_id=current_user.id)


@router.get("/tables/{table_id}/tombstones", tags=["records"])
async def list_tombstones(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    since: str | None = Query(
        None,
        description="ISO-8601 timestamp; return record ids deleted after this. "
        "Omit to get all known deletions for the table.",
    ),
) -> dict[str, Any]:
    """Record ids deleted from this table (optionally since a timestamp).

    Powers incremental/offline sync: after pulling rows changed since the last
    sync via `updated_since`, the client pulls deletions here and drops those
    ids from its cached corpus. Requires the same `record:view` permission as
    listing records.
    """
    app_id, _org_id = acting.acting, acting.org_id
    perm = PermissionService(db)
    if not await perm.check_permission(current_user.id, app_id, "record", "view", table_id):
        await _deny(db, current_user.id, _org_id, app_id, "view", table_id)

    conditions = ["table_id = :tid"]
    q_params: dict[str, Any] = {"tid": table_id}
    if since:
        conditions.append("deleted_at > :since")
        q_params["since"] = since
    where = " AND ".join(conditions)
    # Tombstones are written alongside the physical DELETE, so they live on the
    # org's shard. `_org_id` is already resolved above for the permission check.
    from app.db.routing import data_db
    result = await (await data_db(db, _org_id)).execute(
        text(
            f"SELECT record_id, deleted_at FROM record_tombstones WHERE {where} "
            "ORDER BY deleted_at ASC"
        ),
        q_params,
    )
    rows = result.fetchall()
    return {
        "deleted_ids": [r[0] for r in rows],
        "items": [
            {"record_id": r[0], "deleted_at": r[1].isoformat() if r[1] else None}
            for r in rows
        ],
    }
