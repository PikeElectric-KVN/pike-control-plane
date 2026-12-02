import re
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PikeException
from app.models.view import View
from app.repositories.view_repo import ViewRepository
from app.schemas.view import ViewCreate, ViewUpdate, ViewRunResponse, ViewCountResponse


class ViewService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.view_repo = ViewRepository(db)

    async def create_view(self, app_id: str, data: ViewCreate) -> View:
        return await self.view_repo.create(app_id=app_id, name=data.name, sql_query=data.sql_query)

    async def get_view(self, view_id: str) -> View:
        view = await self.view_repo.get_by_id(view_id)
        if not view:
            raise NotFoundError(f"View {view_id} not found")
        return view

    async def update_view(self, view_id: str, data: ViewUpdate) -> View:
        view = await self.get_view(view_id)
        updates = data.model_dump(exclude_none=True)
        return await self.view_repo.update(view, **updates)

    async def delete_view(self, view_id: str) -> None:
        view = await self.get_view(view_id)
        await self.view_repo.delete(view)

    async def list_views_by_app(self, app_id: str) -> list[View]:
        return await self.view_repo.list_by_app(app_id)

    async def _run_guarded(self, sql: str, app_id: str, actor_id: str | None) -> tuple[list[str], list]:
        """Run view SQL as `actor_id` sees the data: the org's tables only, the
        caller's row filters and hidden fields applied inside the statement,
        read-only. It used to run verbatim on the CONTROL session — so a view
        could read `users` — and every viewer saw every row."""
        from app.services.ai_chat_service import AIChatService

        return await AIChatService(self.db).run_guarded_select(sql, app_id, actor_id)

    async def run_query(
        self, sql_query: str, app_id: str, actor_id: str | None = None,
    ) -> ViewRunResponse:
        stripped = sql_query.strip()
        if not re.match(r"^select\b", stripped, re.IGNORECASE):
            raise PikeException(
                code="INVALID_QUERY",
                message="Only SELECT queries are allowed",
                status_code=400,
            )
        try:
            columns, rows = await self._run_guarded(sql_query, app_id, actor_id)
            return ViewRunResponse(
                columns=columns,
                rows=[dict(zip(columns, row)) for row in rows],
                row_count=len(rows),
            )
        except PikeException as exc:
            # A guard refusal (a table outside the org — or one that doesn't
            # exist — or no access) is reported like any other mistake in
            # operator SQL: in `error`, nothing returned.
            return ViewRunResponse(columns=[], rows=[], row_count=0, error=exc.message)
        except Exception as exc:
            return ViewRunResponse(columns=[], rows=[], row_count=0, error=str(exc))

    async def run_scalar(
        self, sql_query: str, params: dict | None = None,
    ) -> tuple[object, str | None]:
        """Run a view's SELECT bound to `params` (a record's values) and return
        the first column of the first row as a scalar — used to evaluate a
        view-backed formula per record.

        Only `:placeholder` params that actually appear in the SQL are bound
        (mirrors RuleService._execute_predicate), so the same view works whether
        or not it references a given column. Returns (value, error); value is
        None when the query yields no rows.
        """
        stripped = (sql_query or "").strip()
        if not re.match(r"^select\b", stripped, re.IGNORECASE):
            return None, "Only SELECT queries are allowed"
        placeholders = set(re.findall(r":([a-zA-Z_][a-zA-Z0-9_]*)", stripped))
        bind_values = {k: (params or {}).get(k) for k in placeholders}
        stmt = text(stripped).bindparams(*[bindparam(k) for k in placeholders])
        try:
            result = await self.db.execute(stmt, bind_values)
            row = result.fetchone()
            return (row[0] if row is not None else None), None
        except Exception as exc:
            return None, str(exc)

    @staticmethod
    def _bind_record_sql(
        sql_query: str, record: dict | None, param_column: str | None,
    ) -> tuple[str, dict]:
        """Prepare (sql, params) for evaluating a view against one record.

        Every positional `{}` placeholder is replaced with a single named bind
        `:__viewparam` set to `record[param_column]`; the record's other values
        are exposed for any `:colon` placeholders. Raises ValueError if `{}` is
        present but no `param_column` was assigned.
        """
        record = record or {}
        sql = sql_query or ""
        params = dict(record)
        if "{}" in sql:
            if not param_column:
                raise ValueError("Assign a column to the {} placeholder.")
            sql = sql.replace("{}", ":__viewparam")
            params["__viewparam"] = record.get(param_column)
        return sql, params

    async def run_record_scalar(
        self, sql_query: str, record: dict | None, param_column: str | None = None,
    ) -> tuple[object, str | None]:
        """Run a view as a per-record formula: fill its `{}` placeholder from
        `record[param_column]` (and any `:colon` params from the record), then
        return the first column of the first row. Returns (value, error)."""
        try:
            sql, params = self._bind_record_sql(sql_query, record, param_column)
        except ValueError as exc:
            return None, str(exc)
        return await self.run_scalar(sql, params)

    async def count_query(
        self, sql_query: str, app_id: str, actor_id: str | None = None,
    ) -> ViewCountResponse:
        stripped = sql_query.strip()
        if not re.match(r"^select\b", stripped, re.IGNORECASE):
            return ViewCountResponse(count=0, error="Only SELECT queries are allowed")
        try:
            columns, rows = await self._run_guarded(stripped, app_id, actor_id)
            # If the view itself is an aggregation (returns 1 row, 1 column, numeric),
            # use that value directly. Otherwise count the rows returned.
            if len(rows) == 1 and len(columns) == 1:
                val = rows[0][0]
                try:
                    return ViewCountResponse(count=int(val))
                except (TypeError, ValueError):
                    pass
            return ViewCountResponse(count=len(rows))
        except PikeException as exc:
            return ViewCountResponse(count=0, error=exc.message)
        except Exception as exc:
            return ViewCountResponse(count=0, error=str(exc))
