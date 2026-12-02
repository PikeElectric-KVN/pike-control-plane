import json
import re
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.db.inspect_utils import table_column_info
# Aliased: `process_message` has a local `response_text` (the reply field).
from app.llm import FAST, resolve_llm
from app.llm import response_text as llm_response_text
from app.models.ai_chat_history import AIChatHistory
from app.repositories.table_repo import TableRepository
from app.services.attachment_parser import build_content_with_attachments

# Output ceiling for an AI Chat reply. Anthropic requires `max_tokens` on every
# request, so this is a headroom figure, not a budget the user manages — at 1024
# long answers were truncated mid-sentence and surfaced as an error.
DEFAULT_CHAT_MAX_TOKENS = 32000


#: The relations a statement names are the identifiers that follow FROM, JOIN,
#: UPDATE or INSERT INTO. Captured as written — an optional schema, a dot, the
#: table — so an UNQUALIFIED name is captured too. That is the whole point:
#: `execute_action` can only refuse a bare `users` if the scan hands it one.
_RELATION_REF = re.compile(
    r"\b(?:from|join|update|into)\s+(?:only\s+)?"
    r'(?P<name>"?[a-zA-Z_][a-zA-Z0-9_$]*"?(?:\s*\.\s*"?[a-zA-Z_][a-zA-Z0-9_$]*"?)?)',
    re.IGNORECASE,
)

#: `EXTRACT(DAY FROM ts)`, `SUBSTRING(s FROM 2)` and `TRIM(BOTH ' ' FROM s)` put
#: a FROM inside a function call, where what follows is a column. Removed before
#: the scan so a date expression is not read as a reference to a table `ts` and
#: refused — the guard below is deliberately strict, which makes every false
#: positive a statement the user cannot run at all.
_FROM_IN_FUNCTION = re.compile(
    r"\b(?:extract|substring|trim|position|overlay)\s*\([^()]*\)", re.IGNORECASE
)

#: `WITH recent AS (...) UPDATE t ... FROM recent` names `recent` after a FROM,
#: but it is a query-local alias, not a table, and no physical name will ever
#: match it.
_CTE_NAME = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_$]*)\s+as\s*\(", re.IGNORECASE)

#: Functions that run SQL handed to them as a STRING, or reach outside the
#: database's tables (server files, settings, other backends). Each is a way
#: around the relation allowlist — `table_to_xml('public.users', ...)` names no
#: relation the scan can see — so generated SQL calling one does not run.
_FORBIDDEN_SQL_FUNCS = re.compile(
    r"\b(?:query_to_\w+|table_to_\w+|cursor_to_\w+|schema_to_\w+|database_to_\w+"
    r"|dblink\w*|pg_read_\w+|pg_ls_\w+|pg_stat_file|lo_import|lo_export|lo_get"
    r"|set_config|current_setting|pg_terminate_backend|pg_cancel_backend"
    r"|pg_reload_conf|pg_sleep\w*)\s*\(",
    re.IGNORECASE,
)

#: Words that can follow a relation where an alias would otherwise go.
_NOT_AN_ALIAS = {
    "where", "join", "inner", "left", "right", "full", "cross", "natural", "on",
    "using", "group", "order", "limit", "offset", "having", "union", "intersect",
    "except", "window", "fetch", "for", "tablesample", "returning", "set",
}
_FOLLOWING_ALIAS = re.compile(r'\s+(?:as\s+)?("?[a-zA-Z_][a-zA-Z0-9_$]*"?)', re.IGNORECASE)


def _relation_key(name: str) -> str:
    """`"Org_X" . "Tbl"` → `org_x.tbl`, the form physical names are kept in."""
    return re.sub(r'[\s"]', "", name).lower()


def _relation_pattern(physical_name: str) -> re.Pattern:
    """Any spelling of `physical_name` Postgres would resolve: optional quotes,
    whitespace around the dot, any case."""
    parts = [re.escape(p) for p in physical_name.split(".")]
    return re.compile(r'"?' + r'"?\s*\.\s*"?'.join(parts) + r'"?', re.IGNORECASE)


def _scope_relations(sql: str, subqueries: dict[str, str]) -> str:
    """Swap every FROM/JOIN reference to a key of `subqueries` (a lowercased
    physical name) for that subquery, so the restriction applies BEFORE any
    join or aggregate sees the rows.

    The reference keeps its alias (`FROM t e` → `FROM (…) e`); an unaliased one
    is given the bare table name (`FROM org.t` → `FROM (…) AS t`) so `t.col`
    still resolves. Raises if a restricted table is still named anywhere
    afterwards — a comma join, a column qualified with the schema, a name inside
    a string — because a reference this cannot rewrite is an unfiltered one.
    """
    if not subqueries:
        return sql
    out: list[str] = []
    pos = 0
    placed: list[str] = []
    for m in _RELATION_REF.finditer(sql):
        key = _relation_key(m.group("name"))
        if key not in subqueries:
            continue
        start, end = m.span("name")
        out.append(sql[pos:start])
        alias = _FOLLOWING_ALIAS.match(sql, end)
        has_alias = bool(alias) and alias.group(1).strip('"').lower() not in _NOT_AN_ALIAS
        placed.append(f"({subqueries[key]})" + ("" if has_alias else f" AS {key.rsplit('.', 1)[-1]}"))
        out.append(f"\x00{len(placed) - 1}\x00")
        pos = end
    out.append(sql[pos:])
    rewritten = "".join(out)

    for key in subqueries:
        if _relation_pattern(key).search(rewritten):
            raise PikeException(
                code="AI_SQL_UNSCOPED",
                message=(
                    f"This query reads `{key.rsplit('.', 1)[-1]}` in a way that can't be "
                    "limited to the rows your role may see (a comma join or a schema-"
                    "qualified column). Use JOIN … ON and table aliases instead."
                ),
                status_code=403,
            )
    return re.sub(r"\x00(\d+)\x00", lambda m: placed[int(m.group(1))], rewritten)


def _referenced_relations(sql: str) -> set[str]:
    """Every relation `sql` names, as written, minus its own CTEs.

    Deliberately syntactic and deliberately over-eager: this feeds an allowlist
    check, so a name picked up in error costs a rejected statement, while one
    missed costs a write to whatever it named.
    """
    scannable = _FROM_IN_FUNCTION.sub(" ", _SQL_LITERALS.sub("''", sql))
    ctes = {m.group(1).lower() for m in _CTE_NAME.finditer(scannable)}
    names: set[str] = set()
    found = [m.group("name") for m in _RELATION_REF.finditer(scannable)]
    found += _comma_listed_relations(scannable)
    for raw in found:
        # Quotes and the whitespace Postgres tolerates around the dot are
        # stripped so `"org_x" . "tbl"` compares equal to `org_x.tbl`.
        name = re.sub(r'[\s"]', "", raw)
        if name.lower() not in ctes:
            names.add(name)
    return names


#: String literals and comments, blanked before scanning so a table name inside
#: one isn't read as a reference (and a `--` can't hide one from the scan).
_SQL_LITERALS = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.DOTALL)

#: Where a FROM list ends at its own nesting level. Join keywords are NOT here:
#: `FROM a JOIN b ON …, c` is still one FROM list, and `c` is in it.
_FROM_LIST_END = re.compile(
    r"\b(?:where|group|order|limit|offset|having|union|intersect|except|window"
    r"|fetch|for|returning)\b",
    re.IGNORECASE,
)
_LEADING_RELATION = re.compile(
    r'\s*(?:only\s+)?(?P<name>"?[a-zA-Z_][a-zA-Z0-9_$]*"?(?:\s*\.\s*"?[a-zA-Z_][a-zA-Z0-9_$]*"?)?)\s*(?P<call>\()?',
    re.IGNORECASE,
)


def _comma_listed_relations(sql: str) -> list[str]:
    """Relations after the FIRST item of a FROM list — `FROM a x, b y` names
    `b`, which `_RELATION_REF` (keyword + one name) never sees. A comma-joined
    table was therefore neither allowlisted nor row-filtered."""
    names: list[str] = []
    for m in re.finditer(r"\bfrom\b", sql, re.IGNORECASE):
        depth, i = 0, m.end()
        while i < len(sql):
            ch = sql[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break  # the subquery this FROM sits in has ended
                depth -= 1
            elif depth == 0 and ch == ",":
                rel = _LEADING_RELATION.match(sql, i + 1)
                # `name(` is a set-returning function, not a relation.
                if rel and not rel.group("call") and rel.group("name").strip('"').lower() != "lateral":
                    names.append(rel.group("name"))
            elif depth == 0 and _FROM_LIST_END.match(sql, i):
                break  # `\b` in the pattern sees sql[i-1], so `onset` won't stop it
            i += 1
    return names


class AIChatService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _build_schema_context(self, app_id: str, actor_id: str | None = None) -> str:
        """
        Return an accurate schema description by reading actual column names from
        the physical PostgreSQL tables via information_schema, not just the metadata.
        Covers every table in the app's org, since they all share one schema.
        """
        from app.services.permission_service import PermissionService

        table_repo = TableRepository(self.db)
        perm = PermissionService(self.db)

        # Every table in the org — apps share one schema, so the AI can query
        # any of them. Column-level hiding below is still per-(actor, app).
        visible = await table_repo.list_accessible_by_app(app_id)

        async def _pragma_desc(table_id: str, physical_name: str) -> str:
            try:
                pragma_rows = await table_column_info(self.db, physical_name)
                # Strip columns hidden for this actor so the AI never knows
                # they exist (prevents inference via SQL generation).
                hidden: set[str] = set()
                if actor_id:
                    hidden = await perm.build_hidden_columns(actor_id, app_id, table_id)
                return ", ".join(
                    f"{row[1]} ({row[2] or 'text'}{'  PK' if row[5] else ''})"
                    for row in pragma_rows
                    if row[1] not in hidden
                )
            except Exception:
                return "id (text, PK), created_at (datetime), updated_at (datetime)"

        # One flat list: tables belong to the org, so there is no "ours" versus
        # "shared from another app" to distinguish. The old split told the model
        # a difference that no longer exists and that it could not act on.
        lines = []
        for table in visible:
            col_desc = await _pragma_desc(table.id, table.physical_table_name)
            lines.append(
                f'Table "{table.name}" → physical name: {table.physical_table_name}\n'
                f"  Columns: {col_desc}"
            )

        return "\n\n".join(lines) if lines else "No tables defined yet."

    async def process_message(
        self,
        app_id: str,
        message: str,
        actor_id: str | None = None,
        history: list[dict] | None = None,
        attachments: list[dict] | None = None,
    ) -> dict:
        """
        Determine intent (query / write / text), generate SQL if needed,
        execute reads immediately, return writes as a preview (not executed).
        Accepts recent conversation history so the AI has context across turns.

        The returned dict always carries `input_tokens`/`output_tokens` so the UI
        can render a live token counter.
        """
        llm = await resolve_llm(self.db, app_id)

        schema = await self._build_schema_context(app_id, actor_id=actor_id)

        system_prompt = f"""You are an AI assistant embedded in a business data platform. \
The user can ask questions about their data or request changes to it.

DATABASE SCHEMA:
{schema}

Always respond with ONLY valid JSON (no markdown, no explanation):
{{
  "intent": "query" | "write" | "text",
  "sql": "<SQL string or null>",
  "chart_type": "bar" | "line" | "pie" | "table" | null,
  "x_key": "<column name for x-axis / labels, or null>",
  "y_keys": ["<column names for values>"],
  "title": "<short descriptive title for the result, or null>",
  "action_type": "insert" | "update" | "delete" | null,
  "preview_text": "<plain English sentence describing the write action, or null>",
  "response_text": "<friendly reply when no SQL is needed, or null>"
}}

RULES:
- intent "query"  → user wants to view/analyse data. sql must be a SELECT only. Use the schema-qualified physical table names exactly as listed above (e.g. org_acme_a1b2c3.customers).
- intent "write"  → user wants to change data. sql must be INSERT, UPDATE, or DELETE. Use the schema-qualified physical table names. Never generate DDL (CREATE/DROP/ALTER/TRUNCATE). Prefer this app's own tables; only write to a table marked "(shared from another app in this org)" when the user clearly means that table.
- intent "text"   → greeting or question with no SQL needed. Put your answer in response_text.
- chart_type: "bar" for category comparisons, "line" for trends/time series, "pie" for proportions (≤8 slices only), "table" for detail rows or many columns.
- preview_text: required for writes — a clear, human-readable sentence of exactly what will happen.
- y_keys: list of column names used as numeric values in the chart.
- Always use the exact physical table names and column names from the schema above — never guess.

POSTGRESQL SQL RULES (this database is PostgreSQL):
- For new UUIDs use gen_random_uuid() or omit the id column if it has a default.
- Use NOW() or CURRENT_TIMESTAMP for the current time.
- Use CONCAT() or || for string concatenation.
- Use ILIKE for case-insensitive string matching.
- LIMIT/OFFSET are supported in SELECT statements.
- Do NOT use LIMIT in UPDATE or DELETE — use a subquery with WHERE instead.
- Use the exact physical table names and column names from the schema above.
- Use conversation history for context: if the user says "filter that", "show more", "update it", etc., infer the subject from previous turns."""

        # Build multi-turn message list from recent history
        messages: list[dict] = []
        for entry in (history or []):
            ai_resp = entry.get("ai_response", {})
            # Pass back the essential JSON so the AI remembers what it did
            assistant_json = json.dumps({
                "intent": ai_resp.get("intent"),
                "sql": ai_resp.get("sql"),
                "title": ai_resp.get("title"),
                "row_count": ai_resp.get("row_count", 0),
                "action_type": ai_resp.get("action_type"),
                "preview_text": ai_resp.get("preview_text"),
                "response_text": ai_resp.get("response_text"),
            })
            messages.append({"role": "user", "content": entry["user_message"]})
            messages.append({"role": "assistant", "content": assistant_json})

        # Append the current user message. The shared parser handles spreadsheet
        # parsing, the 5 MB inline base64 boundary (large images / PDFs are
        # uploaded via the Files API), and the 32 MB hard limit. Anything that
        # exceeded a limit raised ValidationError, which propagates out as a
        # clean 422 to the route.
        client = llm.client
        user_content, attachment_betas = await build_content_with_attachments(
            message, attachments or [], llm=llm, db=self.db, app_id=app_id,
        )
        messages.append({"role": "user", "content": user_content})

        try:
            create_kwargs: dict = dict(
                model=llm.model_for(FAST),
                max_tokens=DEFAULT_CHAT_MAX_TOKENS,
                system=system_prompt,
                messages=messages,
            )
            # Beta-gated content (Files-API file_id sources, PDFs) requires
            # client.beta.messages.create(betas=...); the non-beta endpoint
            # rejects `betas` as an unknown kwarg.
            if attachment_betas:
                create_kwargs["betas"] = attachment_betas
                message_resp = await client.beta.messages.create(**create_kwargs)
            else:
                message_resp = await client.messages.create(**create_kwargs)
        except Exception as api_err:
            return {
                "intent": "text",
                "sql": None,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "chart_type": None,
                "x_key": None,
                "y_keys": [],
                "title": None,
                "error": None,
                "action_type": None,
                "preview_text": None,
                "response_text": f"AI service error: {api_err}. Please try again.",
                "input_tokens": 0,
                "output_tokens": 0,
            }

        # Token usage for the live counter.
        usage = getattr(message_resp, "usage", None)
        input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
        token_fields = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }

        raw = llm_response_text(message_resp).strip()
        # Strip markdown fences if present
        raw = re.sub(r"^```json\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"^```\s*", "", raw, flags=re.IGNORECASE)
        raw = re.sub(r"\s*```$", "", raw)

        # If Claude wrapped the JSON in extra prose, extract the first {...} block
        if not raw.startswith("{"):
            m = re.search(r"\{.*\}", raw, re.DOTALL)
            if m:
                raw = m.group(0)

        try:
            parsed = json.loads(raw.strip())
        except json.JSONDecodeError:
            # Fallback: treat entire response as a text reply
            return {
                "intent": "text",
                "sql": None,
                "columns": [],
                "rows": [],
                "row_count": 0,
                "chart_type": None,
                "x_key": None,
                "y_keys": [],
                "title": None,
                "error": None,
                "action_type": None,
                "preview_text": None,
                "response_text": raw.strip() or "I couldn't understand that. Please try rephrasing.",
                **token_fields,
            }

        intent = parsed.get("intent", "text")
        if intent not in ("query", "write", "text"):
            intent = "text"
        raw_sql = parsed.get("sql") or None
        sql = raw_sql if raw_sql else None
        chart_type = parsed.get("chart_type") or None
        x_key = parsed.get("x_key") or None
        title = parsed.get("title") or None
        action_type = parsed.get("action_type") or None
        preview_text = parsed.get("preview_text") or None
        response_text = parsed.get("response_text") or None

        # Ensure y_keys is always a list[str]
        raw_y = parsed.get("y_keys")
        if isinstance(raw_y, list):
            y_keys = [str(k) for k in raw_y if k]
        elif raw_y:
            y_keys = [str(raw_y)]
        else:
            y_keys = []

        base = {
            "intent": intent,
            "sql": sql,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "chart_type": chart_type,
            "x_key": x_key,
            "y_keys": y_keys,
            "title": title,
            "error": None,
            "action_type": action_type,
            "preview_text": preview_text,
            "response_text": response_text,
            **token_fields,
        }

        if intent == "query" and sql:
            # Safety: must be SELECT
            if not re.match(r"^\s*select\b", sql, re.IGNORECASE):
                base["error"] = "AI generated a non-SELECT query for a read request — rejected."
                base["intent"] = "text"
                base["response_text"] = "I can only run SELECT queries for data questions."
                return base

            try:
                columns, rows = await self.run_guarded_select(sql, app_id, actor_id)
                data_rows = [dict(zip(columns, row)) for row in rows[:500]]
                # Second layer for field security: hidden columns are already
                # projected out of every restricted table, but an output column
                # that merely shares a hidden field's name is masked too.
                if actor_id:
                    from app.services.permission_service import PermissionService
                    perm = PermissionService(self.db)
                    hidden_all = await perm.build_hidden_columns_all_tables(actor_id, app_id)
                    data_rows = PermissionService.mask_hidden_columns(data_rows, hidden_all)
                    columns = [c for c in columns if c not in hidden_all]
                base["columns"] = columns
                base["rows"] = data_rows
                base["row_count"] = len(rows)
            except PikeException as exc:
                base["error"] = exc.message
            except Exception as exc:
                base["error"] = str(exc)

        elif intent == "write" and sql:
            # Don't execute — return preview for user confirmation
            # Basic DDL guard
            ddl_pattern = r"\b(create|drop|alter|truncate)\b"
            if re.search(ddl_pattern, sql, re.IGNORECASE):
                base["error"] = "Write action contains DDL — rejected for safety."
                base["intent"] = "text"
                base["response_text"] = "I can't perform schema changes through chat."
                base["sql"] = None

        return base

    async def _referenced_tables(self, sql: str, app_id: str) -> list:
        """The org tables `sql` names, refusing any relation outside the org.

        An allowlist: `public.users`, another org's schema and anything
        unqualified (the session's search_path is `public`) are refused, not
        skipped. Shared by the read and write paths.
        """
        tables = await TableRepository(self.db).list_accessible_by_app(app_id)
        by_name = {t.physical_table_name.lower(): t for t in tables}
        referenced = _referenced_relations(sql)
        foreign = sorted(n for n in referenced if _relation_key(n) not in by_name)
        if foreign:
            raise PikeException(
                code="AI_SCOPE_VIOLATION",
                message=f"SQL references tables outside this organization: {', '.join(foreign)}",
                status_code=403,
            )
        if _FORBIDDEN_SQL_FUNCS.search(sql):
            raise PikeException(
                code="AI_SCOPE_VIOLATION",
                message="SQL calls a function that can reach outside this app's tables.",
                status_code=403,
            )
        return list({by_name[_relation_key(n)].id: by_name[_relation_key(n)] for n in referenced}.values())

    async def run_guarded_select(
        self, sql: str, app_id: str, actor_id: str | None, max_rows: int | None = None,
    ) -> tuple[list[str], list]:
        """Run a generated SELECT as `actor_id` may see it.

        Each table the caller is restricted on — a row filter, hidden fields —
        is replaced in the statement by a subquery applying both, so joins and
        aggregates only ever see permitted rows and columns. (The old approach
        filtered the RESULT, which leaked company-wide counts and failed on any
        query that didn't select the filtered column.) Runs read-only, with a
        timeout, on the app's data shard: the SQL is model-written, and nothing
        it says should be able to write, linger, or run unbounded.

        `actor_id=None` runs as the app (no per-user restriction) but keeps
        every other guard — the path for builder-authored SQL like lookups.
        """
        from app.db.routing import data_db_for_app, engine_for_app
        from app.services.permission_service import PermissionService

        if ";" in sql.strip().rstrip(";"):
            raise PikeException(code="AI_INVALID_QUERY", message="Only a single SELECT can run.", status_code=422)
        tables = await self._referenced_tables(sql, app_id)

        params: dict = {}
        subqueries: dict[str, str] = {}
        if actor_id:
            perm = PermissionService(self.db)
            data = await data_db_for_app(self.db, app_id)
            for i, table in enumerate(tables):
                label = table.display_name or table.name
                if not await perm.check_permission(actor_id, app_id, "record", "view", table.id):
                    raise PikeException(
                        code="FORBIDDEN",
                        message=f"You don't have access to {label}.",
                        status_code=403,
                    )
                rls = await perm.build_rls_where(actor_id, app_id, table.id, key_prefix=f"rls{i}")
                hidden = await perm.build_hidden_columns(actor_id, app_id, table.id)
                if not rls and not hidden:
                    continue
                cols = [
                    r[1] for r in await table_column_info(data, table.physical_table_name)
                    if r[1] not in hidden
                ]
                where = rls[0] if rls else "TRUE"
                if rls:
                    params.update(rls[1])
                subqueries[table.physical_table_name.lower()] = (
                    f"SELECT {', '.join(chr(34) + c + chr(34) for c in cols)} "
                    f"FROM {table.physical_table_name} WHERE {where}"
                )
        sql = _scope_relations(sql.strip().rstrip(";"), subqueries)

        engine = await engine_for_app(self.db, app_id)
        async with engine.connect() as conn:
            # First statement of the transaction, so it takes: `SELECT … INTO`,
            # `nextval()` and every other write a SELECT can smuggle fail here.
            await conn.execute(text("SET TRANSACTION READ ONLY"))
            await conn.execute(text("SET LOCAL statement_timeout = '15s'"))
            try:
                result = await conn.execute(text(sql), params)
                rows = result.fetchmany(max_rows) if max_rows else list(result)
                return list(result.keys()), rows
            finally:
                await conn.rollback()

    async def execute_action(
        self, app_id: str, sql: str, action_type: str, actor_id: str | None = None,
    ) -> dict:
        """
        Execute a user-confirmed write action (INSERT / UPDATE / DELETE).
        Validates the SQL and checks it only touches tables belonging to this
        org, and — given `actor_id` — that the caller may make this kind of
        change to each of those tables.
        """
        # Must not be a SELECT
        if re.match(r"^\s*select\b", sql, re.IGNORECASE):
            raise PikeException(
                code="AI_INVALID_ACTION",
                message="Cannot execute a SELECT as a write action.",
                status_code=422,
            )

        # Must not contain DDL
        ddl_pattern = r"\b(create|drop|alter|truncate)\b"
        if re.search(ddl_pattern, sql, re.IGNORECASE):
            raise PikeException(
                code="AI_UNSAFE_ACTION",
                message="Write action contains DDL keywords — rejected for safety.",
                status_code=422,
            )

        # Org-scoping: every relation the SQL names must be one this app may
        # reach. An allowlist, not a denylist of shapes — `sql` arrives from the
        # request body, and this session's search_path is `public` — where
        # `users`, `orgs` and `app_memberships` live — so "not a physical name"
        # is exactly the case that must be refused, not the one that may be
        # skipped.
        tables = await self._referenced_tables(sql, app_id)
        # A write naming no relation at all is either malformed or shaped to
        # slip past the scan. Either way it does not run.
        if not tables:
            raise PikeException(
                code="AI_SCOPE_VIOLATION",
                message="Could not determine which table this statement writes to.",
                status_code=403,
            )
        if actor_id:
            await self._check_write_access(sql, app_id, actor_id, tables)

        try:
            result = await self.db.execute(text(sql))
            rows_affected = result.rowcount if result.rowcount is not None else 0
            await self.db.commit()
            return {"rows_affected": rows_affected, "action_type": action_type, "error": None}
        except Exception as exc:
            await self.db.rollback()
            return {"rows_affected": 0, "action_type": action_type, "error": str(exc)}

    async def _check_write_access(self, sql: str, app_id: str, actor_id: str, tables: list) -> None:
        """Per-table write permission, decided from the statement itself.

        The verbs are read off the SQL rather than the client's `action_type`,
        which is only a label: a body saying "insert" with a DELETE in it must
        need delete. Tables where the caller has a row filter or hidden /
        read-only fields are refused outright — a raw statement can't be held
        to those rules (an UPDATE could reach rows outside the filter, or set a
        locked column), and the app's own forms already enforce them.
        """
        from app.services.permission_service import PermissionService

        perm = PermissionService(self.db)
        verbs = {
            action for word, action in (("insert", "create"), ("update", "edit"), ("delete", "delete"))
            if re.search(rf"\b{word}\b", sql, re.IGNORECASE)
        } or {"edit"}
        for table in tables:
            label = table.display_name or table.name
            for action in sorted(verbs):
                if not await perm.check_permission(actor_id, app_id, "record", action, table.id):
                    raise PikeException(
                        code="FORBIDDEN",
                        message=f"You don't have permission to {action} records in {label}.",
                        status_code=403,
                    )
            restricted = (
                await perm.get_row_filter_expr(actor_id, app_id, table.id)
                or await perm.get_field_restrictions(actor_id, app_id, table.id)
            )
            if restricted:
                raise PikeException(
                    code="FORBIDDEN",
                    message=(
                        f"Your role has row or field restrictions on {label}, so changes "
                        "to it can't be made through chat. Use the app's forms instead."
                    ),
                    status_code=403,
                )

    # ── Session / history helpers (mirror AgentService) ──────────────────────

    async def _data(self, app_id: str) -> AsyncSession:
        """The app's shard session — `ai_chat_history` is Tier B (d002).

        Memoized by `data_db_for_app` on `self.db`, so the reads and the delete
        below share one session and one transaction.
        """
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def list_history(
        self, app_id: str, user_id: str, session_id: str | None = None, limit: int = 100,
    ) -> list[AIChatHistory]:
        """Return this user's AI Chat turns for one session, chronologically.

        Scoped to `session_id` (a fresh chat → empty). `session_id is None`
        matches the legacy pre-sessions turns (the implicit NULL bucket).
        """
        result = await (await self._data(app_id)).execute(
            select(AIChatHistory)
            .where(
                AIChatHistory.app_id == app_id,
                AIChatHistory.user_id == user_id,
                AIChatHistory.session_id == session_id,
            )
            .order_by(AIChatHistory.created_at)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def list_sessions(self, app_id: str, user_id: str) -> list[dict[str, Any]]:
        """Group this user's AI Chat turns into sessions, newest first. Each
        entry: {session_id, title (first user message), message_count,
        updated_at}. Used by the chat's history panel."""
        rows = (await (await self._data(app_id)).execute(
            select(AIChatHistory)
            .where(AIChatHistory.app_id == app_id, AIChatHistory.user_id == user_id)
            .order_by(AIChatHistory.created_at)
        )).scalars().all()
        groups: dict[str | None, dict[str, Any]] = {}
        for m in rows:
            g = groups.get(m.session_id)
            if g is None:
                g = {"session_id": m.session_id, "title": "", "message_count": 0, "updated_at": m.created_at}
                groups[m.session_id] = g
            g["message_count"] += 1
            if m.created_at > g["updated_at"]:
                g["updated_at"] = m.created_at
            if not g["title"] and (m.user_message or "").strip():
                g["title"] = m.user_message.strip()[:80]
        for g in groups.values():
            if not g["title"]:
                g["title"] = "Untitled conversation"
        return sorted(groups.values(), key=lambda g: g["updated_at"], reverse=True)

    async def flush_history(self, app_id: str, user_id: str, session_id: str | None = None) -> int:
        """Delete this user's AI Chat history for one session. Returns rowcount."""
        result = await (await self._data(app_id)).execute(
            delete(AIChatHistory)
            .where(
                AIChatHistory.app_id == app_id,
                AIChatHistory.user_id == user_id,
                AIChatHistory.session_id == session_id,
            )
        )
        # Commits outside `get_db`, so it enforces the same order itself.
        from app.db.routing import commit_data_sessions

        await commit_data_sessions(self.db)
        await self.db.commit()
        return int(result.rowcount or 0)
