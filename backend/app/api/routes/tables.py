from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ActingApp,
    acting_app_for_table,
    get_current_user,
    get_db,
    org_table_access,
    require_app_config_access,
    require_app_member,
    require_org_member,
    require_org_table_app,
)
from app.api.routes.fields import _published_field_ids
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app import App as AppModel
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.user import User
from app.schemas.field import FieldResponse
from app.schemas.table import TableCreate, TableResponse, TableUpdate
from app.services.app_service import AppService
from app.services.permission_service import PermissionService
from app.services.table_service import TableService
from app.repositories.field_repo import FieldRepository

router = APIRouter()


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


async def _table_with_fields(table, field_repo: FieldRepository) -> TableResponse:
    fields, _ = await field_repo.list_by_table(table.id)
    resp = TableResponse.model_validate(table)
    resp.fields = [FieldResponse.model_validate(f) for f in fields]
    if table.share_subscription_id:
        resp.replica = await replica_info(field_repo.db, table.share_subscription_id)
    return resp


async def replica_info(db: AsyncSession, subscription_id: str) -> dict | None:
    """Where a shared copy comes from, for the read-only badge."""
    from app.models.org import Org
    from app.models.share import TableShare, TableShareSubscription

    sub = await db.get(TableShareSubscription, subscription_id)
    share = await db.get(TableShare, sub.share_id) if sub else None
    if sub is None or share is None:
        return None
    org = await db.get(Org, share.provider_org_id)
    return {
        "subscription_id": sub.id, "share_name": share.name,
        "provider_org_name": org.name if org else None,
        "status": sub.status,
        "last_synced_at": sub.last_synced_at.isoformat() if sub.last_synced_at else None,
        "last_error": sub.last_error,
    }


@router.get("/apps/{app_id}/tables", response_model=PaginatedResponse[TableResponse], tags=["tables"])
async def list_tables(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[TableResponse]:
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "table", "view")
    return await _list_tables_as(app_id, db, current_user, offset, limit)


async def _list_tables_as(
    app_id: str | None, db: AsyncSession, current_user: User, offset: int, limit: int,
    *, org_id: str | None = None,
) -> PaginatedResponse[TableResponse]:
    """Every table in the org, with fields filtered by `app_id`'s publishing.

    `app_id=None` (with `org_id`) is acting as the org: an owner/admin with no
    app, who sees every field — there's no app publishing to filter by."""
    perm = PermissionService(db)
    service = TableService(db, acting_app_id=app_id)
    field_repo = FieldRepository(db)
    # Org-wide: this app's own tables plus every other table in the org, which
    # apps share through one Postgres schema. Field-level publishing and row
    # security below still resolve against the CURRENT app.
    tables, total = await service.list_tables_by_app(
        app_id=app_id, offset=offset, limit=limit, org_id=org_id,
    )
    is_admin = app_id is None or await perm.is_app_admin(current_user.id, app_id)

    items = []
    for t in tables:
        resp = await _table_with_fields(t, field_repo)
        if not is_admin:
            # This app's own snapshot is enough now: `_snapshot_app` captures
            # every table in the org, so a table set up by a sibling app is in
            # there too and no longer resolves to "nothing published".
            published_ids = await _published_field_ids(app_id, t.id, db)
            if published_ids is not None:
                resp.fields = [f for f in resp.fields if f.id in published_ids]
        items.append(resp)
    return PaginatedResponse(items=items, total=total, offset=offset, limit=limit)


@router.post("/apps/{app_id}/tables", response_model=TableResponse, status_code=201, tags=["tables"])
async def create_table(
    app_id: str,
    data: TableCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> TableResponse:
    await _require(PermissionService(db), current_user.id, app_id, "table", "create")
    app_service = AppService(db)
    app = await app_service.get_app(app_id)

    service = TableService(db, acting_app_id=app_id)
    field_repo = FieldRepository(db)
    table = await service.create_table(
        app_id=app_id,
        org_id=app.org_id,
        data=data,
        actor_id=current_user.id,
    )
    return await _table_with_fields(table, field_repo)


# ── Org level: the Tables screen lives on the org, as its tables do ────────────
#
# Roles still live on apps, so each org route acts as the app in the org whose
# role grants the action (`org_table_access`) — a user keeps exactly the table
# rights they had from the app-level screens, now without picking an app.


@router.get("/orgs/{org_id}/table-access", tags=["tables"])
async def get_org_table_access(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict[str, Any]:
    """What the caller can do on the org's Tables / DB Designer screens.

    `apps` names the app each action is carried out as. The frontend sends
    `apps.view` as its X-Pike-App-Id on these screens and uses the others for
    the app-scoped calls the screens still make (table export / import).
    """
    apps = await org_table_access(db, current_user, org_id)
    return {
        "org_id": org_id,
        "apps": apps,
        "can": {action: app_id is not None for action, app_id in apps.items()},
    }


# Not `GET /orgs/{org_id}/tables`: that path already serves the id+name list
# the role and app-settings screens use (routes/orgs.py), to real org members
# only. This is the Tables screen's listing — fields included, filtered by the
# acting app's publishing — and is gated by table rights instead.
@router.get("/orgs/{org_id}/tables/with-fields", response_model=PaginatedResponse[TableResponse], tags=["tables"])
async def list_org_tables_with_fields(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[TableResponse]:
    app_id = await require_org_table_app(db, current_user, org_id, "view")
    return await _list_tables_as(app_id, db, current_user, offset, limit, org_id=org_id)


@router.post("/orgs/{org_id}/tables", response_model=TableResponse, status_code=201, tags=["tables"])
async def create_org_table(
    org_id: str,
    data: TableCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> TableResponse:
    app_id = await require_org_table_app(db, current_user, org_id, "create")
    table = await TableService(db, acting_app_id=app_id).create_table(
        app_id=app_id, org_id=org_id, data=data, actor_id=current_user.id,
    )
    return await _table_with_fields(table, FieldRepository(db))


@router.get("/tables/{table_id}", response_model=TableResponse, tags=["tables"])
async def get_table(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> TableResponse:
    app_id = acting.acting
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "table", "view")
    service = TableService(db, acting_app_id=app_id)
    field_repo = FieldRepository(db)
    table = await service.get_table(table_id)
    resp = await _table_with_fields(table, field_repo)
    # Non-admins see only the last-published schema — draft fields are hidden.
    # Gated on the acting app's own snapshot, which covers every table in the org.
    is_admin = await perm.is_app_admin(current_user.id, app_id)
    if not is_admin:
        published_ids = await _published_field_ids(app_id, table_id, db)
        if published_ids is not None:
            resp.fields = [f for f in resp.fields if f.id in published_ids]
    # Annotate embedded fields with the caller's role field-security so the
    # table grid can mask hidden values (*****) and lock hidden/read-only cells.
    # This mirrors the fields-list endpoint; admins/super-admins get empty sets.
    hidden = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    readonly = await perm.build_readonly_columns(current_user.id, app_id, table_id)
    if hidden or readonly:
        for fr in resp.fields:
            fr.restricted_hidden = fr.name in hidden
            fr.restricted_readonly = fr.name in readonly
    return resp


@router.get("/tables/{table_id}/stats", tags=["tables"])
async def get_table_stats(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> dict:
    """Return Postgres-native health stats for a Pike table.

    All numbers come from `pg_class` + `pg_stat_user_tables` +
    `pg_total_relation_size` / `pg_indexes_size`. Row count is an exact
    `COUNT(*)` — fast for the table sizes Pike apps typically hold;
    swap to `reltuples` if very large tables become common.
    """
    from sqlalchemy import text as _text
    from app.core.errors import NotFoundError as _NotFound

    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "view")
    service = TableService(db, acting_app_id=app_id)
    table = await service.get_table(table_id)
    phys = table.physical_table_name or ""
    if "." in phys:
        schema, relname = phys.split(".", 1)
    else:
        schema, relname = "public", phys
    if not relname:
        raise _NotFound("Table has no physical name yet.")

    # Try the catalog read; tables that haven't been provisioned yet (or
    # were dropped under us) come back empty — surface a friendly skeleton.
    catalog = (await db.execute(
        _text(
            "SELECT "
            "  c.reltuples::bigint AS est_rows, "
            "  pg_total_relation_size(c.oid) AS total_bytes, "
            "  pg_relation_size(c.oid) AS heap_bytes, "
            "  pg_indexes_size(c.oid) AS indexes_bytes, "
            "  s.n_live_tup, s.n_dead_tup, "
            "  s.last_vacuum, s.last_autovacuum, "
            "  s.last_analyze, s.last_autoanalyze, "
            "  s.seq_scan, s.idx_scan, "
            "  (SELECT COUNT(*) FROM pg_indexes "
            "   WHERE schemaname = :schema AND tablename = :relname) AS index_count "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_stat_user_tables s "
            "  ON s.schemaname = n.nspname AND s.relname = c.relname "
            "WHERE n.nspname = :schema AND c.relname = :relname"
        ),
        {"schema": schema, "relname": relname},
    )).mappings().fetchone()

    if not catalog:
        return {
            "physical_name": phys,
            "available": False,
            "reason": "Physical table not found in pg_class.",
        }

    # Exact row count — fast for the table sizes Pike apps typically hold.
    try:
        row_count = (await db.execute(_text(f"SELECT COUNT(*) FROM {phys}"))).scalar() or 0
    except Exception:
        # If the physical table is unreadable for any reason, fall back to
        # the estimator so the panel still loads.
        row_count = int(catalog["est_rows"] or 0)

    total = int(catalog["total_bytes"] or 0)
    heap = int(catalog["heap_bytes"] or 0)
    indexes = int(catalog["indexes_bytes"] or 0)
    toast = max(0, total - heap - indexes)
    live = int(catalog["n_live_tup"] or 0)
    dead = int(catalog["n_dead_tup"] or 0)
    bloat_pct = (dead / (live + dead) * 100.0) if (live + dead) > 0 else 0.0
    seq = int(catalog["seq_scan"] or 0)
    idx = int(catalog["idx_scan"] or 0)
    idx_ratio_pct = (idx / (seq + idx) * 100.0) if (seq + idx) > 0 else None

    # Heuristic health summary — small list of human-readable warnings.
    warnings: list[str] = []
    if bloat_pct >= 20:
        warnings.append(f"High bloat: {dead:,} dead tuples ({bloat_pct:.0f}% of rows). Consider VACUUM.")
    last_analyze_combined = catalog["last_analyze"] or catalog["last_autoanalyze"]
    if last_analyze_combined is None and row_count > 100:
        warnings.append("No ANALYZE has run yet — query planner stats may be inaccurate.")
    if idx_ratio_pct is not None and idx_ratio_pct < 50 and row_count > 1000:
        warnings.append(
            f"Heavy sequential scans ({seq:,} seq vs {idx:,} index). "
            "Likely missing an index on a frequently-filtered column."
        )
    health = "good" if not warnings else ("warning" if len(warnings) == 1 else "attention")

    return {
        "physical_name": phys,
        "available": True,
        "row_count": int(row_count),
        "row_count_estimate": int(catalog["est_rows"] or 0),
        "size": {
            "total_bytes": total,
            "heap_bytes": heap,
            "indexes_bytes": indexes,
            "toast_bytes": toast,
        },
        "bloat": {
            "live_tuples": live,
            "dead_tuples": dead,
            "dead_pct": round(bloat_pct, 1),
        },
        "vacuum": {
            "last_vacuum": str(catalog["last_vacuum"]) if catalog["last_vacuum"] else None,
            "last_autovacuum": str(catalog["last_autovacuum"]) if catalog["last_autovacuum"] else None,
            "last_analyze": str(catalog["last_analyze"]) if catalog["last_analyze"] else None,
            "last_autoanalyze": str(catalog["last_autoanalyze"]) if catalog["last_autoanalyze"] else None,
        },
        "scans": {
            "sequential": seq,
            "index": idx,
            "index_use_pct": round(idx_ratio_pct, 1) if idx_ratio_pct is not None else None,
        },
        "index_count": int(catalog["index_count"] or 0),
        "health": health,
        "warnings": warnings,
    }


@router.patch("/tables/{table_id}", response_model=TableResponse, tags=["tables"])
async def update_table(
    table_id: str,
    data: TableUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> TableResponse:
    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = TableService(db, acting_app_id=app_id)
    table = await service.update_table(table_id, data, actor_id=current_user.id)
    return TableResponse.model_validate(table)


@router.delete("/tables/{table_id}", status_code=204, tags=["tables"])
async def delete_table(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> None:
    # Gated on the acting app's `table.delete` grant. This used to gate on the
    # table's OWNER app, on the reasoning that only the owner should be able to
    # destroy data its siblings might read — but tables have no owner now, and
    # that rule mostly meant whichever app happened to run CREATE TABLE first
    # held a veto. The real protection is the `delete` permission itself, which
    # is a deliberate, separately-granted role capability.
    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "delete")
    service = TableService(db, acting_app_id=app_id)
    await service.delete_table(table_id, actor_id=current_user.id)


_SYSTEM_COLS = {"id", "created_at", "updated_at", "created_by", "updated_by", "created_on", "updated_on"}


@router.get("/apps/{app_id}/search", tags=["search"])
async def global_search(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    q: str = Query(..., min_length=1),
    per_table: int = Query(5, ge=1, le=20),
) -> list[dict[str, Any]]:
    """Search across all tables in an app. Returns up to per_table matches per table."""
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "table", "view")

    from app.db.routing import data_db

    service = TableService(db, acting_app_id=app_id)
    tables, _ = await service.list_tables_by_app(app_id=app_id, offset=0, limit=500)

    results: list[dict[str, Any]] = []
    search_param = f"%{q}%"

    for table in tables:
        # The same three gates as reading the table's records: may the role
        # read this table at all, which rows (row filter), which columns
        # (hidden fields are neither searched — that would let a hidden value
        # be probed for — nor returned).
        if not await perm.check_permission(current_user.id, app_id, "record", "view", table.id):
            continue
        hidden = await perm.build_hidden_columns(current_user.id, app_id, table.id)
        rls = await perm.build_rls_where(current_user.id, app_id, table.id)
        phys = table.physical_table_name
        data = await data_db(db, table.org_id)
        try:
            probe = await data.execute(text(f"SELECT * FROM {phys} LIMIT 0"))
            searchable = [c for c in probe.keys() if c not in _SYSTEM_COLS and c not in hidden]
        except Exception:
            continue

        if not searchable:
            continue

        where_clause = "(" + " OR ".join(f'CAST("{c}" AS TEXT) ILIKE :q' for c in searchable) + ")"
        params: dict[str, Any] = {"q": search_param, "limit": per_table}
        if rls:
            where_clause += f" AND {rls[0]}"
            params.update(rls[1])
        try:
            rows = (await data.execute(
                text(f"SELECT * FROM {phys} WHERE {where_clause} LIMIT :limit"), params,
            )).fetchall()
            cols = probe.keys()
            for row in rows:
                row_dict = dict(zip(cols, row))
                results.append({
                    "table_id": table.id,
                    "table_name": table.name,
                    "record_id": str(row_dict.get("id", "")),
                    "fields": {
                        k: (str(v) if v is not None else None)
                        for k, v in row_dict.items()
                        if k not in _SYSTEM_COLS and k != "id" and k not in hidden
                    },
                })
        except Exception:
            continue

    return results
