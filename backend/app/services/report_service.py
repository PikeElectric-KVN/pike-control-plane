import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException
from app.models.report import Report, Dashboard
from app.repositories.report_repo import ReportRepository, DashboardRepository
from app.repositories.table_repo import TableRepository
from app.repositories.view_repo import ViewRepository
from app.schemas.report import DashboardCreate, DashboardUpdate, ReportCreate, ReportUpdate, ReportDataResponse
from app.services.formula_service import apply_formulas
from app.services.record_service import _build_scope_subquery, _validate_col


def _filter_rows_python(rows: list, columns: list[str], filters: list[dict]) -> list:
    """Apply filters in Python for view-based reports where we can't modify the SQL."""
    if not filters:
        return rows
    result = []
    col_idx = {c: i for i, c in enumerate(columns)}
    for row in rows:
        match = True
        for f in filters:
            field = f.get("field", "")
            op = f.get("op", "eq")
            value = str(f.get("value", ""))
            idx = col_idx.get(field)
            if idx is None:
                continue
            cell = row[idx]
            cell_str = str(cell) if cell is not None else ""
            if op == "eq" and cell_str != value:
                match = False; break
            elif op == "neq" and cell_str == value:
                match = False; break
            elif op == "contains" and value.lower() not in cell_str.lower():
                match = False; break
            elif op == "gt":
                try:
                    if not (float(cell_str) > float(value)): match = False; break
                except (ValueError, TypeError):
                    if not (cell_str > value): match = False; break
            elif op == "lt":
                try:
                    if not (float(cell_str) < float(value)): match = False; break
                except (ValueError, TypeError):
                    if not (cell_str < value): match = False; break
            elif op == "gte":
                try:
                    if not (float(cell_str) >= float(value)): match = False; break
                except (ValueError, TypeError):
                    if not (cell_str >= value): match = False; break
            elif op == "lte":
                try:
                    if not (float(cell_str) <= float(value)): match = False; break
                except (ValueError, TypeError):
                    if not (cell_str <= value): match = False; break
            elif op == "is_empty" and cell_str != "":
                match = False; break
            elif op == "is_not_empty" and cell_str == "":
                match = False; break
        if match:
            result.append(row)
    return result


class ReportService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.report_repo = ReportRepository(db)
        self.dashboard_repo = DashboardRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def create_report(self, app_id: str, data: ReportCreate, actor_id: str | None = None) -> Report:
        if not data.table_id and not data.view_id:
            raise PikeException(code="VALIDATION_ERROR", message="Either table_id or view_id is required", status_code=422)
        report = await self.report_repo.create(
            app_id=app_id,
            table_id=data.table_id,
            view_id=data.view_id,
            name=data.name,
            report_type=data.report_type,
            config=data.config,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.REPORT_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="report", resource_id=report.id,
            after={"name": report.name, "report_type": report.report_type},
        )
        return report

    async def get_report(self, report_id: str) -> Report:
        report = await self.report_repo.get_by_id(report_id)
        if not report:
            raise NotFoundError(f"Report {report_id} not found")
        return report

    async def update_report(self, report_id: str, data: ReportUpdate, actor_id: str | None = None) -> Report:
        report = await self.get_report(report_id)
        before = {"name": report.name}
        updates = data.model_dump(exclude_none=True)
        # When switching source type, clear the other source field explicitly
        if data.table_id is not None:
            updates["view_id"] = None
        elif data.view_id is not None:
            updates["table_id"] = None
        updated = await self.report_repo.update(report, **updates)
        org_id = await self._get_org_id(report.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.REPORT_UPDATED, actor_id=actor_id, app_id=report.app_id,
            resource_type="report", resource_id=report_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_report(self, report_id: str, actor_id: str | None = None) -> None:
        report = await self.get_report(report_id)
        org_id = await self._get_org_id(report.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.REPORT_DELETED, actor_id=actor_id, app_id=report.app_id,
            resource_type="report", resource_id=report_id,
            before={"name": report.name},
        )
        await self.report_repo.delete(report)

    @staticmethod
    def _build_conditions(config: dict) -> tuple[list[str], dict]:
        """Return (condition_clauses, params) from config.filters — no WHERE prefix."""
        filters = config.get("filters") or []
        clauses: list[str] = []
        params: dict = {}
        op_map = {
            "eq": "= :fv{i}",
            "neq": "!= :fv{i}",
            "gt": "> :fv{i}",
            "lt": "< :fv{i}",
            "gte": ">= :fv{i}",
            "lte": "<= :fv{i}",
            "contains": "LIKE :fv{i}",
        }
        for i, f in enumerate(filters):
            field = re.sub(r"[^a-zA-Z0-9_]", "", str(f.get("field", "")))
            op = str(f.get("op", "eq"))
            value = str(f.get("value", ""))
            if not field:
                continue
            col = f'"{field}"'
            if op == "is_empty":
                clauses.append(f"({col} IS NULL OR {col} = '')")
            elif op == "is_not_empty":
                clauses.append(f"({col} IS NOT NULL AND {col} != '')")
            elif op in op_map:
                key = f"fv{i}"
                clauses.append(f"{col} {op_map[op].format(i=i)}")
                params[key] = f"%{value}%" if op == "contains" else value
        return clauses, params

    async def get_report_data(
        self, report: Report, limit: int = 500, offset: int = 0, search: str = "",
        scope_chain: list[dict] | None = None,
        lookup_matches: list[dict] | None = None,
        rls_where: tuple[str, dict] | None = None,
        hidden_columns: set[str] | None = None,
        actor_id: str | None = None,
    ) -> ReportDataResponse:
        """Fetch rows for a report, applying config.filters and optional full-text search.

        `rls_where` is the caller's row-security filter on a table-based
        report's table (`PermissionService.build_rls_where`); it narrows the
        rows AND the total, which charts and KPI tiles aggregate client-side.
        `hidden_columns` are left out of the search, so a hidden value can't be
        probed for by searching it. A view-based report runs its SQL as
        `actor_id`, with that user's row filters and hidden fields applied.
        """
        config: dict = report.config or {}
        filter_clauses, params = self._build_conditions(config)

        if report.view_id:
            view_repo = ViewRepository(self.db)
            view = await view_repo.get_by_id(report.view_id)
            # A report's view is chosen by id only; one from another app is
            # treated as missing rather than run.
            if not view or view.app_id != report.app_id:
                raise NotFoundError(f"View {report.view_id} not found")
            try:
                # Through the shared SQL guard, as `actor_id`: the view's SQL
                # sees only the rows and columns the viewer's role allows —
                # every viewer used to get every row.
                from app.services.ai_chat_service import AIChatService
                columns, rows = await AIChatService(self.db).run_guarded_select(
                    view.sql_query, report.app_id, actor_id,
                )
                # Apply filters + search in Python for view-based reports
                all_python_filters = list(config.get("filters") or [])
                if search or lookup_matches:
                    def _row_matches(r) -> bool:
                        if search and any(search.lower() in str(r[i]).lower() for i in range(len(columns))):
                            return True
                        for lm in (lookup_matches or []):
                            col = lm.get("col", "")
                            vals = {str(v) for v in lm.get("values", [])}
                            if col in columns and str(r[columns.index(col)]) in vals:
                                return True
                        return False
                    rows = [r for r in rows if _row_matches(r)]
                if all_python_filters:
                    rows = _filter_rows_python(rows, columns, all_python_filters)
                total = len(rows)
                data_rows = [dict(zip(columns, row)) for row in rows[offset:offset + limit]]
                return ReportDataResponse(columns=columns, rows=data_rows, total=total)
            except PikeException:
                raise  # a guard refusal keeps its own status and message
            except Exception as exc:
                raise PikeException(
                    code="VIEW_QUERY_ERROR",
                    message=f"View query failed: {exc}",
                    status_code=422,
                ) from exc

        if report.table_id:
            table_repo = TableRepository(self.db)
            table = await table_repo.get_by_id(report.table_id)
            if not table:
                raise NotFoundError(f"Table {report.table_id} not found")
            # A report's source is only ever chosen by id; nothing else ties it
            # to the report's org, so check here rather than read another
            # tenant's table on its shard.
            app_org = (await self.db.execute(
                text("SELECT org_id FROM apps WHERE id = :id"), {"id": report.app_id}
            )).scalar_one_or_none()
            if table.org_id != app_org:
                raise NotFoundError(f"Table {report.table_id} not found")
            phys = table.physical_table_name
            from app.db.routing import data_db
            data_session = await data_db(self.db, table.org_id)

            # Build lookup-match exact-value clauses (each col = ANY(...)).
            # `col` is user-supplied and interpolated into the SQL identifier,
            # so validate it with the same guard record_service uses; skip an
            # injectable clause rather than 500 the report.
            lm_clauses: list[str] = []
            for i, lm in enumerate(lookup_matches or []):
                try:
                    col = _validate_col(lm.get("col", ""), f"lm_col_{i}")
                except ValueError:
                    continue
                values = [str(v) for v in lm.get("values", [])]
                if col and values:
                    pk = f"lm_{i}"
                    lm_clauses.append(f'"{col}" = ANY(:{pk})')
                    params[pk] = values

            # Build search clause across all non-system columns
            if search:
                col_result = await data_session.execute(text(f"SELECT * FROM {phys} LIMIT 0"))
                all_cols = [
                    c for c in col_result.keys()
                    if c not in {"id", "created_at", "updated_at", "created_by", "updated_by", "created_on", "updated_on"}
                    and c not in (hidden_columns or set())
                ]
                if all_cols:
                    search_parts = [f'CAST("{c}" AS TEXT) ILIKE :search' for c in all_cols]
                    filter_clauses.append(f"({' OR '.join(search_parts + lm_clauses)})")
                    params["search"] = f"%{search}%"
            elif lm_clauses:
                filter_clauses.append(f"({' OR '.join(lm_clauses)})")

            if scope_chain:
                scope_clause = _build_scope_subquery(scope_chain, params)
                if scope_clause:
                    filter_clauses.append(scope_clause)

            if rls_where:
                filter_clauses.append(rls_where[0])
                params.update(rls_where[1])

            where_sql = ("WHERE " + " AND ".join(filter_clauses)) if filter_clauses else ""

            count_result = await data_session.execute(
                text(f"SELECT COUNT(*) FROM {phys} {where_sql}"), params
            )
            total = count_result.scalar_one()
            result = await data_session.execute(
                text(f"SELECT * FROM {phys} {where_sql} ORDER BY created_at DESC LIMIT :limit OFFSET :offset"),
                {**params, "limit": limit, "offset": offset},
            )
            rows = result.fetchall()
            columns = list(result.keys())
            data_rows = [dict(zip(columns, r)) for r in rows]

            # Computed columns exactly as grids and forms see them: the column's
            # own formula plus the report's app's formula rules (the old query
            # read column formulas only, so a rule-computed value differed here).
            from app.services.record_service import RecordService

            rec_svc = RecordService(self.db, acting_app_id=report.app_id)
            formula_fields = await rec_svc._get_formula_fields(report.table_id)
            if formula_fields:
                apply_formulas(data_rows, formula_fields)
                formula_names = [name for name, *_ in formula_fields]
                columns = columns + [n for n in formula_names if n not in columns]
            await rec_svc._apply_view_formulas(report.table_id, data_rows)

            return ReportDataResponse(columns=columns, rows=data_rows, total=total)

        raise PikeException(code="VALIDATION_ERROR", message="Report has no data source", status_code=422)

    async def list_reports_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Report], int]:
        return await self.report_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def create_dashboard(self, app_id: str, data: DashboardCreate, actor_id: str | None = None) -> Dashboard:
        dashboard = await self.dashboard_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            layout=data.layout,
            page_kind=data.page_kind,
            custom_content=data.custom_content,
            display_order=data.display_order,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DASHBOARD_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="dashboard", resource_id=dashboard.id,
            after={"name": dashboard.name},
        )
        return dashboard

    async def get_dashboard(self, dashboard_id: str) -> Dashboard:
        dashboard = await self.dashboard_repo.get_by_id(dashboard_id)
        if not dashboard:
            raise NotFoundError(f"Dashboard {dashboard_id} not found")
        return dashboard

    async def update_dashboard(self, dashboard_id: str, data: DashboardUpdate, actor_id: str | None = None) -> Dashboard:
        dashboard = await self.get_dashboard(dashboard_id)
        before = {"name": dashboard.name}
        updates = data.model_dump(exclude_none=True)
        updated = await self.dashboard_repo.update(dashboard, **updates)
        org_id = await self._get_org_id(dashboard.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DASHBOARD_UPDATED, actor_id=actor_id, app_id=dashboard.app_id,
            resource_type="dashboard", resource_id=dashboard_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_dashboard(self, dashboard_id: str, actor_id: str | None = None) -> None:
        dashboard = await self.get_dashboard(dashboard_id)
        org_id = await self._get_org_id(dashboard.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DASHBOARD_DELETED, actor_id=actor_id, app_id=dashboard.app_id,
            resource_type="dashboard", resource_id=dashboard_id,
            before={"name": dashboard.name},
        )
        await self.dashboard_repo.delete(dashboard)

    async def list_dashboards_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Dashboard], int]:
        return await self.dashboard_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def reorder_dashboards(self, app_id: str, ordered_ids: list[str]) -> None:
        dashboards, _ = await self.dashboard_repo.list_by_app(app_id=app_id, limit=1000)
        id_to_dashboard = {d.id: d for d in dashboards}
        for idx, dashboard_id in enumerate(ordered_ids):
            if dashboard_id in id_to_dashboard:
                await self.dashboard_repo.update(id_to_dashboard[dashboard_id], display_order=idx)
        # The published app lists pages from its snapshot, frozen at publish, so
        # a reorder never reached it without a republish. Page order is chrome,
        # like the other `app.config` settings the portal reads live — keep a
        # copy there and the portal sorts its pages by it.
        from sqlalchemy.orm.attributes import flag_modified
        from app.models.app import App

        app = await self.db.get(App, app_id)
        if app is not None:
            app.config = {
                **(app.config or {}),
                "page_order": [i for i in ordered_ids if i in id_to_dashboard],
            }
            flag_modified(app, "config")
            await self.db.flush()

    async def publish_report(self, report_id: str) -> Report:
        report = await self.get_report(report_id)
        return await self.report_repo.update(report, published_config=report.config)

    async def publish_dashboard(self, dashboard_id: str) -> Dashboard:
        dashboard = await self.get_dashboard(dashboard_id)
        # Custom (AI-built) pages publish their HTML/CSS/JS; there are no embedded
        # report widgets to publish.
        if getattr(dashboard, "page_kind", "standard") == "custom":
            return await self.dashboard_repo.update(
                dashboard, published_custom_content=dashboard.custom_content,
            )
        updated = await self.dashboard_repo.update(dashboard, published_layout=dashboard.layout)
        # Also publish every report widget embedded in this dashboard
        for rid in _extract_report_ids_from_layout(dashboard.layout):
            try:
                await self.publish_report(rid)
            except Exception:
                pass
        return updated


def _extract_report_ids_from_layout(layout: dict) -> list[str]:
    """Every Report a page embeds, wherever it sits in the layout.

    A page is `tabs -> rows -> cells -> widget` today; `tab["widgets"]` is the
    legacy flat shape kept for pages saved before rows existed. Both are walked,
    and so is a `tabs` widget's `config.panels[].widgets` — a chart inside a panel
    still needs its `published_config` written or the portal renders it empty.
    """
    ids: list[str] = []

    def visit(widget: dict) -> None:
        if not isinstance(widget, dict):
            return
        if widget.get("source_id"):
            ids.append(widget["source_id"])
        # One level only, matching `_build_tab_panels`, which rejects a `tabs`
        # inside a `tabs` — but recursing costs nothing and can't loop.
        for panel in (widget.get("config") or {}).get("panels", []) or []:
            if isinstance(panel, dict):
                for child in panel.get("widgets", []) or []:
                    visit(child)

    for tab in (layout or {}).get("tabs", []):
        for row in tab.get("rows", []) or []:
            for cell in row.get("cells", []) or []:
                if cell.get("widget"):
                    visit(cell["widget"])
        for widget in tab.get("widgets", []) or []:
            visit(widget)
    return ids
