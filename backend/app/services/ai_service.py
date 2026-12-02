import re

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.db.inspect_utils import table_column_info
from app.llm import FAST, resolve_llm, response_text
from app.repositories.table_repo import TableRepository


class AIQueryService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _build_schema_context(self, app_id: str) -> str:
        """Return an accurate schema by reading real columns via PRAGMA table_info."""
        table_repo = TableRepository(self.db)
        # Every table in the org — that is what this app can query.
        tables = await table_repo.list_accessible_by_app(app_id)

        lines = []
        for table in tables:
            try:
                pragma_rows = await table_column_info(self.db, table.physical_table_name)
                col_desc = ", ".join(
                    f"{row[1]} ({row[2] or 'text'}{'  PK' if row[5] else ''})"
                    for row in pragma_rows
                )
            except Exception:
                col_desc = "id (text, PK), created_at (datetime), updated_at (datetime)"

            lines.append(
                f'Table "{table.name}" → physical name: {table.physical_table_name}\n'
                f"  Columns: {col_desc}"
            )

        return "\n\n".join(lines) if lines else "No tables defined yet."

    async def generate_sql(self, app_id: str, question: str, actor_id: str | None = None) -> dict:
        """Ask Claude to generate SQL for the given natural language question."""
        llm = await resolve_llm(self.db, app_id)

        schema = await self._build_schema_context(app_id)

        prompt = f"""You are a SQL expert. Generate a PostgreSQL SELECT query that answers the user's question.

DATABASE SCHEMA:
{schema}

RULES:
- Only write a single SELECT statement — no INSERT, UPDATE, DELETE, DROP, or any DDL.
- Use the exact physical table names (e.g. tbl_abc123), not the display names.
- Keep the query concise and correct.
- Return ONLY the raw SQL query, no explanation, no markdown code fences.

USER QUESTION: {question}

SQL:"""

        message = await llm.client.messages.create(
            model=llm.model_for(FAST),
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )

        raw = response_text(message).strip()

        # Strip any accidental markdown fences
        raw = re.sub(r"^```sql\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"^```\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)
        sql = raw.strip()

        # Safety: reject if it's not a SELECT
        if not re.match(r"^\s*select\b", sql, re.IGNORECASE):
            raise PikeException(
                code="AI_UNSAFE_QUERY",
                message="AI generated a non-SELECT query — rejected for safety.",
                status_code=422,
            )

        # Run the query through the same guard as AI Chat: org allowlist, the
        # caller's row filters and hidden fields applied inside the statement,
        # read-only transaction.
        from app.services.ai_chat_service import AIChatService
        from app.services.permission_service import PermissionService

        try:
            columns, rows = await AIChatService(self.db).run_guarded_select(sql, app_id, actor_id)
            data_rows = [dict(zip(columns, row)) for row in rows[:500]]
            if actor_id:
                hidden = await PermissionService(self.db).build_hidden_columns_all_tables(actor_id, app_id)
                data_rows = PermissionService.mask_hidden_columns(data_rows, hidden)
                columns = [c for c in columns if c not in hidden]
            return {
                "sql": sql,
                "columns": columns,
                "rows": data_rows,
                "row_count": len(rows),
                "error": None,
            }
        except PikeException as exc:
            return {"sql": sql, "columns": [], "rows": [], "row_count": 0, "error": exc.message}
        except Exception as exc:
            return {
                "sql": sql,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "error": str(exc),
            }
