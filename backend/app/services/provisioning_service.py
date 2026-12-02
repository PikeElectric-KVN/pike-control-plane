import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.logger import get_logger
from app.db.inspect_utils import invalidate_catalog_cache
from app.services._naming import unqualified

logger = get_logger(__name__)

# Schemas we must never CREATE or DROP via this service.
_PROTECTED_SCHEMAS = {"public", "pg_catalog", "information_schema", "pg_toast"}
# Schema names we will accept for CREATE/DROP. The `org_` / `app_` prefix is
# enforced so a bug elsewhere can never make us drop e.g. `public`.
#
# `org_` is the live namespace (one schema per org, holding every app's tables).
# `app_` is legacy — apps used to own a schema each. It stays accepted because
# migration 191 drops those old schemas through this same guard.
_MANAGED_SCHEMA_PATTERN = re.compile(r"^(app|org)_[a-z0-9_]{1,58}$")


def _validate_managed_schema(schema: str) -> None:
    if schema in _PROTECTED_SCHEMAS or not _MANAGED_SCHEMA_PATTERN.fullmatch(schema):
        raise ValueError(
            f"Refusing to operate on schema {schema!r}: not a Pike-managed schema name"
        )


# Strict identifier regexes.
#
# SQL identifiers (table names, column names, index names, sequence names)
# CANNOT be bound as parameters in any standard SQL dialect — bind parameters
# substitute for VALUES, not for the parser's identifier production. That
# means every DDL statement below is forced to interpolate its targets into
# the SQL string. CodeQL flags those interpolations under py/sql-injection.
#
# The accepted remediation for the "DDL identifier" flavor of that finding is
# a strict allowlist on the identifier itself. Pike's upstream pipelines
# already lowercase + slugify these names (table.physical_table_name is set
# once at create time and never changes), so legitimate input always matches
# `[A-Za-z_][A-Za-z0-9_]*` — optionally schema-qualified. Any other shape is
# either a programming bug or an injection attempt; either way we want to
# fail fast before the string reaches the database.
_BARE_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUALIFIED_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$")


def _validate_ident(name: str, *, allow_qualified: bool = False, label: str = "identifier") -> str:
    """Reject anything that isn't a safe SQL identifier.

    Returns the validated name so call sites can chain (`tbl = _validate_ident(name, ...)`).
    Raises ValueError on bad input — propagates naturally; callers that wrap
    DDL in try/except (the `*_safe` static methods below) MUST NOT swallow
    this, since a bad identifier is a real bug rather than a transient DB
    failure.
    """
    if not isinstance(name, str) or not name:
        raise ValueError(f"Invalid {label}: empty or non-string")
    # Postgres caps identifiers at 63 bytes; we allow a little headroom to
    # accommodate schema-qualified pairs ("schema.name" up to 127 chars).
    if len(name) > 128:
        raise ValueError(f"Invalid {label}: {name!r} exceeds 128 chars")
    pattern = _QUALIFIED_IDENT_RE if allow_qualified else _BARE_IDENT_RE
    if not pattern.fullmatch(name):
        raise ValueError(f"Invalid {label}: {name!r} is not a safe SQL identifier")
    return name


async def _column_exists(conn, physical_table_name: str, column: str) -> bool:
    """Is `column` present on `physical_table_name` right now?

    Used by the `*_safe` helpers to tell the two outcomes of a failed
    `ADD COLUMN` apart: "it was already there" (fine — the helpers are
    idempotent by contract) from "it genuinely did not get created" (which the
    caller needs to hear about, because otherwise the Field metadata row exists
    with no column behind it and every value for it is dropped in silence).
    """
    schema, _, bare = physical_table_name.partition(".")
    if not bare:
        schema, bare = None, physical_table_name
    try:
        row = await conn.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = :t AND column_name = :c "
                "  AND (:s::text IS NULL OR table_schema = :s)"
            ),
            {"t": bare, "c": column.lower(), "s": schema},
        )
        return row.scalar() is not None
    except Exception:  # noqa: BLE001 — the probe must never be the thing that fails
        return False


def _index_name(physical_table_name: str, kind: str, column: str) -> tuple[str, str]:
    """Build a derived index/constraint name for a (possibly schema-qualified)
    table. Returns (create_name, drop_ref).

    Postgres has asymmetric rules here:
      - CREATE INDEX does NOT accept a schema-qualified index name — the index
        is implicitly placed in its parent table's schema. Passing
        `schema.name` to CREATE INDEX is a syntax error.
      - DROP INDEX, on the other hand, resolves the index via the current
        search_path unless schema-qualified, so a per-app-schema index won't
        be found from a session whose search_path is `public`.

    So we return the bare name for CREATE and the schema-qualified ref for
    DROP. When there's no schema prefix, both forms are identical.
    """
    base_table = unqualified(physical_table_name)
    bare = f"{kind}_{base_table}_{column}"[:63]
    if "." in physical_table_name:
        schema = physical_table_name.split(".", 1)[0]
        return bare, f"{schema}.{bare}"
    return bare, bare

FIELD_TYPE_MAP = {
    "uuid":             "VARCHAR(36)",
    "text":             "VARCHAR(4096)",
    # Multi-line free text — unlimited length, rendered as a <textarea>.
    "textarea":         "TEXT",
    "number":           "FLOAT",
    # Integer precision variants
    "integer":          "INTEGER",
    "bigint":           "BIGINT",
    "smallint":         "SMALLINT",
    # Exact / floating precision variants
    "decimal":          "NUMERIC(18, 4)",
    "real":             "REAL",
    "double_precision": "DOUBLE PRECISION",
    "currency":         "NUMERIC(18, 2)",
    # Sequence stores the formatted "{prefix}{number}" string. Width is
    # generous so very long prefixes + counters still fit.
    "sequence":         "VARCHAR(128)",
    "date":             "DATE",
    "datetime":         "TIMESTAMP",
    "time":             "TIME",
    "timestamptz":      "TIMESTAMPTZ",
    "interval":         "INTERVAL",
    "boolean":          "BOOLEAN",
    "json":             "JSON",
    "jsonb":            "JSONB",
    # Network types
    "inet":             "INET",
    "cidr":             "CIDR",
    "macaddr":          "MACADDR",
    "select":           "VARCHAR(512)",
    "multi_select":     "VARCHAR(4096)",
    "file":             "TEXT",
    # SVG image — self-contained `<svg>` document with the original raster
    # embedded as a base64 <image> element plus editor markings as shape
    # elements. Stored as a `data:image/svg+xml;base64,…` URI. Distinct
    # from `file` so the UI knows to surface the markup editor.
    "svg":              "TEXT",
    "url":              "VARCHAR(2048)",
    "email":            "VARCHAR(512)",
    "phone":            "VARCHAR(64)",
    "rich_text":        "TEXT",
    "lookup":           "VARCHAR(4096)",
    "user":             "VARCHAR(36)",
}


class ProvisioningService:
    """Runtime DDL. `self.db` is the CONTROL session; the DDL itself runs on
    the shard that owns the object.

    Routing is derived from the object's schema prefix rather than an explicit
    `org_id`, because that is the only key the DDL layer ever has — every method
    here is called with a qualified `org_{slug}_{shortid}.name`. Deriving it
    keeps the ~15 call sites unchanged, the same leverage `emit_event` gets from
    self-routing.

    Ordering falls out of `get_db`, which commits the data plane before the
    control plane. So a `CREATE TABLE` commits BEFORE the `tables` row that
    describes it, and a DDL failure rolls the metadata back with it. The failure
    direction is an orphaned physical object with no metadata — invisible and
    reclaimable — never metadata pointing at an object that does not exist.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _ddl_db(self, qualified_name: str | None) -> AsyncSession:
        """Session to issue DDL for `qualified_name` on.

        An unqualified name has no schema to route by and stays on the control
        session — that is the legacy `public.*` case and the bootstrap path,
        where those objects really do live.
        """
        if not qualified_name or "." not in qualified_name:
            return self.db
        from app.db.routing import data_db_for_schema

        return await data_db_for_schema(self.db, qualified_name.split(".", 1)[0])

    async def _schema_db(self, schema: str) -> AsyncSession:
        """`_ddl_db` for statements naming a schema rather than an object."""
        from app.db.routing import data_db_for_schema

        return await data_db_for_schema(self.db, schema)

    def _invalidate(self, physical_table_name: str) -> None:
        """Drop this session's cached column info for a table we just altered.

        The platform issues DDL at request time (CSV import provisions columns
        and then writes rows in the same session), so any cached column list
        must die with the DDL that invalidates it. Every mutating method below
        calls this. The `*_safe` static variants run on their own connection
        with no session, so their callers invalidate instead.

        Always the CONTROL session, even though the DDL ran on a shard: the memo
        is keyed on `Session.info` and every other invalidation site in the
        codebase passes the control session. Splitting it would leave half the
        invalidations pointing at a dict nobody reads.
        """
        invalidate_catalog_cache(self.db, physical_table_name)

    def _get_sql_type(self, field_type: str) -> str:
        return FIELD_TYPE_MAP.get(field_type, "VARCHAR(4096)")

    # ── Per-org schemas ───────────────────────────────────────────────────────

    async def create_schema(self, schema: str, org_id: str | None = None) -> None:
        """Create a per-org Postgres schema. Idempotent. Validates the name
        is in the `org_*` (or legacy `app_*`) namespace to prevent operating
        on `public` or other system schemas.

        `org_id` is required for routing here and only here: this is the one
        call that runs BEFORE `orgs.db_schema` is written, so the schema→org
        lookup every other method relies on has nothing to find yet. Without it
        a new org on a non-default shard would get its schema on the control DB.
        """
        _validate_managed_schema(schema)
        from app.db.routing import data_db

        ddl_db = (
            await data_db(self.db, org_id) if org_id else await self._schema_db(schema)
        )
        await ddl_db.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        logger.info("created_schema", schema=schema)

    async def drop_schema(self, schema: str) -> None:
        """Drop a schema and everything in it. Validates the name.

        Careful: an org schema holds EVERY app's tables. Deleting a single app
        must drop that app's tables individually (see AppService.delete_app),
        never call this."""
        _validate_managed_schema(schema)
        await (await self._schema_db(schema)).execute(
            text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        )
        logger.info("dropped_schema", schema=schema)

    @staticmethod
    async def drop_schema_safe(engine: AsyncEngine, schema: str) -> None:
        """Drop a schema on a dedicated connection so DDL errors can't abort
        the caller's ORM transaction."""
        _validate_managed_schema(schema)
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await conn.commit()
        logger.info("dropped_schema", schema=schema)

    @staticmethod
    async def create_schema_safe(
        engine: AsyncEngine,
        schema: str,
        *,
        conn: AsyncConnection | None = None,
    ) -> None:
        """Create a per-org schema. By default opens its own connection and
        commits immediately. Callers that need subsequent DDL on the same
        backend session (e.g. the import flow on Azure Postgres, where
        cross-connection visibility through the pool isn't reliable) can
        pass `conn` to reuse an existing connection — in that case the
        commit is the caller's responsibility."""
        _validate_managed_schema(schema)
        if conn is not None:
            await conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            logger.info("created_schema", schema=schema, shared_conn=True)
            return
        async with engine.connect() as own_conn:
            await own_conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            await own_conn.commit()
        logger.info("created_schema", schema=schema, shared_conn=False)

    # ── Sequence objects (for auto-numbering `sequence` fields) ───────────────

    @staticmethod
    def _sequence_name(field_id: str, schema: str | None = None) -> str:
        """Postgres identifier for a sequence-field's backing sequence.

        Field IDs are UUIDs with hyphens; replace with underscores so the
        identifier is valid without quoting.

        `schema` is the org schema that owns the field's table — pass it, via
        `schema_of(table.physical_table_name)`. Without it the sequence is
        created unqualified and lands in whatever `public` the session resolves
        to, which is shared by every org: the object then neither moves with
        its org nor is guaranteed unique against another org's. Migration 193
        relocates the ones already there. The parameter stays optional only so
        that migration can compute the old, unqualified name it is moving from.
        """
        bare = f"seq_field_{field_id.replace('-', '_')}"
        return f"{schema}.{bare}" if schema else bare

    async def create_sequence(
        self, field_id: str, start: int, increment: int, schema: str | None = None
    ) -> None:
        """Create a Postgres SEQUENCE for an auto-numbering field. Idempotent
        via IF NOT EXISTS so re-provision (on revert) doesn't double-create.

        Note: Postgres DDL does NOT accept bind parameters for START / INCREMENT
        — those must be SQL literals. We coerce to int first to keep the SQL
        injection-safe."""
        name = _validate_ident(
            self._sequence_name(field_id, schema), allow_qualified=True, label="sequence name"
        )
        start_i = int(start)
        inc_i = int(increment) or 1
        await (await self._ddl_db(name)).execute(text(
            f"CREATE SEQUENCE IF NOT EXISTS {name} START WITH {start_i} INCREMENT BY {inc_i}"
        ))
        logger.info("created_sequence", name=name, start=start_i, increment=inc_i)

    async def drop_sequence(self, field_id: str, schema: str | None = None) -> None:
        name = _validate_ident(
            self._sequence_name(field_id, schema), allow_qualified=True, label="sequence name"
        )
        await (await self._ddl_db(name)).execute(text(f"DROP SEQUENCE IF EXISTS {name}"))
        logger.info("dropped_sequence", name=name)

    async def next_sequence_value(self, field_id: str, schema: str | None = None) -> int:
        """Atomic nextval(). Returns the next integer; caller formats it."""
        name = _validate_ident(
            self._sequence_name(field_id, schema), allow_qualified=True, label="sequence name"
        )
        result = await (await self._ddl_db(name)).execute(text(f"SELECT nextval('{name}')"))
        return int(result.scalar_one())

    # ── Physical tables ───────────────────────────────────────────────────────

    async def create_physical_table(self, physical_table_name: str) -> None:
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        ddl = text(
            f"CREATE TABLE IF NOT EXISTS {physical_table_name} ("
            f"id VARCHAR(36) PRIMARY KEY, "
            f"created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            f"updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            f"created_by VARCHAR(36), "
            f"created_on TIMESTAMP, "
            f"updated_by VARCHAR(36), "
            f"updated_on TIMESTAMP)"
        )
        await (await self._ddl_db(physical_table_name)).execute(ddl)
        self._invalidate(physical_table_name)
        logger.info("created_physical_table", table=physical_table_name)

    async def referencing_tables(self, physical_table_name: str) -> list[str]:
        """Physical names of OTHER tables holding a foreign key to this one —
        what makes a plain DROP TABLE fail. Read from the catalog rather than
        `table_relationships` so junction tables and any drifted metadata count."""
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        result = await (await self._ddl_db(physical_table_name)).execute(
            text(
                "SELECT DISTINCT n.nspname || '.' || c.relname "
                "FROM pg_constraint k "
                "JOIN pg_class c ON c.oid = k.conrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE k.contype = 'f' "
                "AND k.confrelid = to_regclass(:t) "
                "AND k.conrelid <> k.confrelid"
            ),
            {"t": physical_table_name},
        )
        return sorted(r[0] for r in result.fetchall())

    async def drop_physical_table(self, physical_table_name: str) -> None:
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        await (await self._ddl_db(physical_table_name)).execute(
            text(f"DROP TABLE IF EXISTS {physical_table_name}")
        )
        self._invalidate(physical_table_name)
        logger.info("dropped_physical_table", table=physical_table_name)

    @staticmethod
    async def drop_physical_table_safe(engine: AsyncEngine, physical_table_name: str) -> None:
        """Drop a physical table using a dedicated autocommit connection.

        Use this instead of drop_physical_table() when the caller also performs
        DML in the same session — DDL failures must not abort that transaction.
        """
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        async with engine.connect() as conn:
            await conn.execute(text("SET LOCAL statement_timeout = '5s'"))
            await conn.execute(text(f"DROP TABLE IF EXISTS {physical_table_name} CASCADE"))
            await conn.commit()
        logger.info("dropped_physical_table", table=physical_table_name)

    @staticmethod
    async def create_physical_table_safe(
        engine: AsyncEngine,
        physical_table_name: str,
        *,
        conn: AsyncConnection | None = None,
        db: AsyncSession | None = None,
    ) -> None:
        """Create a physical table. Defaults to its own connection. When
        `conn` is supplied the SQL runs on the shared connection and the
        caller manages commit — used by the import flow to keep CREATE
        SCHEMA + every CREATE TABLE on the same backend session so the
        schema is visible without relying on cross-connection commit
        propagation (the failure mode we hit on Azure Postgres)."""
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        if conn is not None:
            await conn.execute(text(
                f"CREATE TABLE IF NOT EXISTS {physical_table_name} ("
                f"id VARCHAR(36) PRIMARY KEY, "
                f"created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                f"updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                f"created_by VARCHAR(36), "
                f"created_on TIMESTAMP, "
                f"updated_by VARCHAR(36), "
                f"updated_on TIMESTAMP)"
            ))
            logger.info("created_physical_table", table=physical_table_name, shared_conn=True)
            return
        async with engine.connect() as own_conn:
            await own_conn.execute(text(
                f"CREATE TABLE IF NOT EXISTS {physical_table_name} ("
                f"id VARCHAR(36) PRIMARY KEY, "
                f"created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                f"updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                f"created_by VARCHAR(36), "
                f"created_on TIMESTAMP, "
                f"updated_by VARCHAR(36), "
                f"updated_on TIMESTAMP)"
            ))
            await own_conn.commit()
        # DDL ran on a separate connection, so no session saw it. Invalidate
        # the caller's cached column info explicitly when one is supplied.
        if db is not None:
            invalidate_catalog_cache(db, physical_table_name)
        logger.info("created_physical_table", table=physical_table_name, shared_conn=False)

    @staticmethod
    async def add_column_safe(
        engine: AsyncEngine,
        physical_table_name: str,
        field_name: str,
        field_type: str,
        is_unique: bool = False,
        is_indexed: bool = False,
        *,
        conn: AsyncConnection | None = None,
        db: AsyncSession | None = None,
    ) -> bool:
        """Add a column; skips if it already exists. When `conn` is supplied the
        SQL runs on a shared connection (caller manages commit) — used by the
        import flow to keep CREATE SCHEMA + every CREATE TABLE + every ALTER
        TABLE on the same backend session.

        Returns True when the column is present afterwards (added now, or
        already there), False when the ADD COLUMN failed and it still isn't.
        Callers that write a `fields` row for this column — the import path
        does — must check: a False they ignore becomes a field the UI shows and
        the database cannot store, and every value for it is silently dropped
        on the next record load. Index creation is best-effort and does not
        affect the result."""
        sql_type = FIELD_TYPE_MAP.get(field_type, "VARCHAR(4096)")
        field_name = field_name.lower()
        # Validate identifiers BEFORE entering the try-blocks below — these
        # methods swallow DB exceptions to stay idempotent, but a malformed
        # identifier is a programming bug we want surfaced, not silenced.
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        if conn is not None:
            # Use a SAVEPOINT so an ADD COLUMN failure (e.g. column already
            # exists) doesn't poison the surrounding transaction.
            try:
                async with conn.begin_nested():
                    await conn.execute(text(
                        f'ALTER TABLE {physical_table_name} ADD COLUMN "{field_name}" {sql_type}'
                    ))
            except Exception as exc:  # noqa: BLE001
                if await _column_exists(conn, physical_table_name, field_name):
                    return True
                logger.error(
                    "add_column_failed", table=physical_table_name,
                    column=field_name, sql_type=sql_type, error=str(exc),
                )
                return False
            if is_unique:
                ref, _ = _index_name(physical_table_name, "uq", field_name)
                try:
                    async with conn.begin_nested():
                        await conn.execute(text(
                            f"CREATE UNIQUE INDEX IF NOT EXISTS {ref} ON {physical_table_name}({field_name})"
                        ))
                except Exception as exc:
                    # Best-effort index creation (the savepoint already rolled
                    # back); the column was added, so log and continue.
                    logger.warning(
                        "create_index_failed", table=physical_table_name,
                        column=field_name, index=ref, unique=True, error=str(exc),
                    )
            elif is_indexed:
                ref, _ = _index_name(physical_table_name, "idx", field_name)
                try:
                    async with conn.begin_nested():
                        await conn.execute(text(
                            f"CREATE INDEX IF NOT EXISTS {ref} ON {physical_table_name}({field_name})"
                        ))
                except Exception as exc:
                    logger.warning(
                        "create_index_failed", table=physical_table_name,
                        column=field_name, index=ref, unique=False, error=str(exc),
                    )
            logger.info("added_column", table=physical_table_name, column=field_name, shared_conn=True)
            return True

        async with engine.connect() as own_conn:
            try:
                await own_conn.execute(text(f'ALTER TABLE {physical_table_name} ADD COLUMN "{field_name}" {sql_type}'))
                await own_conn.commit()
            except Exception as exc:  # noqa: BLE001
                await own_conn.rollback()
                if await _column_exists(own_conn, physical_table_name, field_name):
                    return True
                logger.error(
                    "add_column_failed", table=physical_table_name,
                    column=field_name, sql_type=sql_type, error=str(exc),
                )
                return False
            if is_unique:
                ref, _ = _index_name(physical_table_name, "uq", field_name)
                try:
                    await own_conn.execute(text(f"CREATE UNIQUE INDEX IF NOT EXISTS {ref} ON {physical_table_name}({field_name})"))
                    await own_conn.commit()
                except Exception:
                    await own_conn.rollback()
            elif is_indexed:
                ref, _ = _index_name(physical_table_name, "idx", field_name)
                try:
                    await own_conn.execute(text(f"CREATE INDEX IF NOT EXISTS {ref} ON {physical_table_name}({field_name})"))
                    await own_conn.commit()
                except Exception:
                    await own_conn.rollback()
        # DDL ran on a separate connection, so no session saw it. Invalidate
        # the caller's cached column info explicitly when one is supplied.
        if db is not None:
            invalidate_catalog_cache(db, physical_table_name)
        logger.info("added_column", table=physical_table_name, column=field_name, shared_conn=False)
        return True

    @staticmethod
    async def add_fk_column_safe(
        engine: AsyncEngine,
        from_table: str,
        col_name: str,
        to_table: str,
        to_col: str = "id",
        *,
        db: AsyncSession | None = None,
    ) -> bool:
        """Add a FK column on a dedicated connection.

        Returns True when the column is present afterwards, False when the DDL
        failed and it isn't — see `add_column_safe` for why the caller must
        care. The index is best-effort and does not affect the result."""
        _validate_ident(from_table, allow_qualified=True, label="from_table")
        _validate_ident(to_table, allow_qualified=True, label="to_table")
        _validate_ident(col_name, label="column name")
        _validate_ident(to_col, label="referenced column")
        async with engine.connect() as conn:
            try:
                # This DDL runs on its own connection while the caller may hold
                # locks on these tables in another transaction — fail fast and
                # skip (the *_safe contract) rather than wedge the request.
                await conn.execute(text("SET LOCAL lock_timeout = '5s'"))
                await conn.execute(text(
                    f'ALTER TABLE {from_table} ADD COLUMN "{col_name}" VARCHAR(36) '
                    f"REFERENCES {to_table}({to_col})"
                ))
                await conn.commit()
            except Exception as exc:  # noqa: BLE001
                await conn.rollback()
                if await _column_exists(conn, from_table, col_name):
                    return True
                logger.error(
                    "add_fk_column_failed", table=from_table, column=col_name,
                    references=to_table, error=str(exc),
                )
                return False
            ref, _ = _index_name(from_table, "idx", col_name)
            try:
                await conn.execute(text("SET LOCAL lock_timeout = '5s'"))
                await conn.execute(text(f"CREATE INDEX IF NOT EXISTS {ref} ON {from_table}({col_name})"))
                await conn.commit()
            except Exception:
                await conn.rollback()
        # DDL ran on a separate connection, so no session saw it. Invalidate
        # the caller's cached column info explicitly when one is supplied.
        if db is not None:
            invalidate_catalog_cache(db, from_table)
        logger.info("added_fk_column", table=from_table, column=col_name)
        return True

    @staticmethod
    async def create_junction_table_safe(
        engine: AsyncEngine,
        junction_table_name: str,
        from_table: str,
        to_table: str,
    ) -> bool:
        """Create a junction table on a dedicated connection.

        Returns True when the table exists afterwards, False when the DDL
        failed — a many-to-many relationship whose junction table is missing
        stores nothing, so the caller needs to know. Indexes are best-effort."""
        _validate_ident(junction_table_name, allow_qualified=True, label="junction table name")
        _validate_ident(from_table, allow_qualified=True, label="from_table")
        _validate_ident(to_table, allow_qualified=True, label="to_table")
        async with engine.connect() as conn:
            try:
                # Same fail-fast rationale as add_fk_column_safe: the REFERENCES
                # clauses lock both endpoint tables, which the caller may hold.
                await conn.execute(text("SET LOCAL lock_timeout = '5s'"))
                await conn.execute(text(
                    f"CREATE TABLE IF NOT EXISTS {junction_table_name} ("
                    f"  id VARCHAR(36) PRIMARY KEY, "
                    f"  from_id VARCHAR(36) NOT NULL REFERENCES {from_table}(id) ON DELETE CASCADE, "
                    f"  to_id   VARCHAR(36) NOT NULL REFERENCES {to_table}(id)   ON DELETE CASCADE, "
                    f"  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
                    f")"
                ))
                await conn.commit()
            except Exception as exc:  # noqa: BLE001
                await conn.rollback()
                logger.error(
                    "create_junction_table_failed", table=junction_table_name,
                    from_table=from_table, to_table=to_table, error=str(exc),
                )
                return False
            for col in ("from_id", "to_id"):
                ref, _ = _index_name(junction_table_name, "idx", col)
                try:
                    await conn.execute(text(f"CREATE INDEX IF NOT EXISTS {ref} ON {junction_table_name}({col})"))
                    await conn.commit()
                except Exception:
                    await conn.rollback()
        logger.info("created_junction_table", table=junction_table_name)
        return True

    # ── Columns ───────────────────────────────────────────────────────────────

    async def add_column(
        self,
        physical_table_name: str,
        field_name: str,
        field_type: str,
        is_unique: bool = False,
        is_indexed: bool = False,
    ) -> None:
        """Add a plain data column, then create UNIQUE or regular index if requested."""
        sql_type = self._get_sql_type(field_type)
        field_name = field_name.lower()
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        await (await self._ddl_db(physical_table_name)).execute(
            text(f'ALTER TABLE {physical_table_name} ADD COLUMN IF NOT EXISTS "{field_name}" {sql_type}')
        )
        self._invalidate(physical_table_name)
        logger.info("added_column", table=physical_table_name, column=field_name, type=sql_type)

        if is_unique:
            await self._create_unique_index(physical_table_name, field_name)
        elif is_indexed:
            await self._create_index(physical_table_name, field_name)

    async def drop_column(self, physical_table_name: str, field_name: str) -> None:
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        # Drop any indexes on the column first before DROP COLUMN.
        # DROP INDEX needs the schema-qualified ref to find indexes outside
        # the current search_path; see _index_name for details.
        ddl_db = await self._ddl_db(physical_table_name)
        for prefix in ("uq", "idx"):
            _, drop_ref = _index_name(physical_table_name, prefix, field_name)
            try:
                # Savepoint: a failed DROP INDEX would otherwise abort the
                # shard transaction and take the DROP COLUMN below with it.
                async with ddl_db.begin_nested():
                    await ddl_db.execute(text(f"DROP INDEX IF EXISTS {drop_ref}"))
            except Exception as exc:
                # Best-effort: the index may not exist. The DROP COLUMN below
                # removes any remaining dependent index anyway, so log and
                # continue rather than failing the drop.
                logger.warning(
                    "drop_index_failed",
                    table=physical_table_name,
                    column=field_name,
                    index=drop_ref,
                    error=str(exc),
                )

        await ddl_db.execute(
            text(f'ALTER TABLE {physical_table_name} DROP COLUMN "{field_name}"')
        )
        self._invalidate(physical_table_name)
        logger.info("dropped_column", table=physical_table_name, column=field_name)

    async def rename_column(self, physical_table_name: str, old_name: str, new_name: str) -> None:
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(old_name, label="old column name")
        _validate_ident(new_name, label="new column name")
        try:
            await (await self._ddl_db(physical_table_name)).execute(
                text(f'ALTER TABLE {physical_table_name} RENAME COLUMN "{old_name}" TO "{new_name}"')
            )
            self._invalidate(physical_table_name)
            logger.info("renamed_column", table=physical_table_name, from_col=old_name, to_col=new_name)
        except Exception as e:
            logger.warning("rename_column_failed", table=physical_table_name, error=str(e))

    async def alter_column_type(
        self,
        physical_table_name: str,
        field_name: str,
        new_field_type: str,
    ) -> None:
        """Issue `ALTER TABLE ... ALTER COLUMN ... TYPE ... USING ...` to change
        a column's physical type to match a new metadata field_type. Strict by
        design: Postgres applies the cast row-by-row via `USING col::type`, so
        if any existing row holds data that cannot be cast (e.g. 'abc' in a
        text column being changed to FLOAT), the whole ALTER fails and the
        transaction rolls back — no partial conversion."""
        from app.core.errors import PikeException
        sql_type = self._get_sql_type(new_field_type)
        field_name = field_name.lower()
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        # Bare type name for the USING cast — strip length specifiers like
        # `VARCHAR(4096)` → `VARCHAR`, `NUMERIC(18, 2)` → `NUMERIC`.
        cast_type = sql_type.split("(", 1)[0].strip()
        sql = (
            f'ALTER TABLE {physical_table_name} '
            f'ALTER COLUMN "{field_name}" TYPE {sql_type} '
            f'USING "{field_name}"::{cast_type}'
        )
        try:
            await (await self._ddl_db(physical_table_name)).execute(text(sql))
            self._invalidate(physical_table_name)
            logger.info(
                "altered_column_type",
                table=physical_table_name,
                column=field_name,
                new_type=sql_type,
            )
        except Exception as exc:
            logger.warning(
                "alter_column_type_failed",
                table=physical_table_name,
                column=field_name,
                new_type=sql_type,
                error=str(exc),
            )
            # Strict mode: surface the cast failure to the API caller so they
            # see *which* rows blocked the change rather than a generic 500.
            raise PikeException(
                code="COLUMN_TYPE_CHANGE_FAILED",
                message=(
                    f"Cannot change '{field_name}' to {new_field_type}: "
                    f"existing data is not castable. {exc}"
                ),
                status_code=422,
            ) from exc

    # ── FK columns ────────────────────────────────────────────────────────────

    async def add_fk_column(
        self,
        from_table: str,
        col_name: str,
        to_table: str,
        to_col: str = "id",
    ) -> None:
        """Add a FK column to from_table referencing to_table.to_col."""
        _validate_ident(from_table, allow_qualified=True, label="from_table")
        _validate_ident(to_table, allow_qualified=True, label="to_table")
        _validate_ident(col_name, label="column name")
        _validate_ident(to_col, label="referenced column")
        await (await self._ddl_db(from_table)).execute(
            text(
                f'ALTER TABLE {from_table} ADD COLUMN "{col_name}" VARCHAR(36) '
                f"REFERENCES {to_table}({to_col})"
            )
        )
        # Index FK columns automatically for JOIN / lookup performance
        await self._create_index(from_table, col_name)
        self._invalidate(from_table)
        logger.info("added_fk_column", table=from_table, column=col_name, references=f"{to_table}.{to_col}")

    async def drop_fk_constraint(self, physical_table_name: str, field_name: str) -> None:
        """Drop any FOREIGN KEY constraint(s) on `field_name`. Used when a
        `relation` column is converted to a plain Postgres type — the FK
        REFERENCES would otherwise block / outlive the type change. No-op when
        the column has no FK (e.g. a legacy relation that never got one)."""
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        field_name = field_name.lower()
        if "." in physical_table_name:
            schema, table = physical_table_name.split(".", 1)
        else:
            schema, table = "public", physical_table_name
        # Resolve constraint name(s) from the catalog — Postgres auto-names FKs
        # (e.g. `customers_customer_id_fkey`), so we look them up by column.
        # pg_constraint is per-database, so both the lookup and the drops run
        # where the table lives, not on the control DB.
        ddl_db = await self._ddl_db(physical_table_name)
        result = await ddl_db.execute(
            text(
                "SELECT con.conname FROM pg_constraint con "
                "JOIN pg_class rel ON rel.oid = con.conrelid "
                "JOIN pg_namespace ns ON ns.oid = rel.relnamespace "
                "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY(con.conkey) "
                "WHERE con.contype = 'f' AND rel.relname = :table "
                "AND ns.nspname = :schema AND att.attname = :col"
            ),
            {"table": table, "schema": schema, "col": field_name},
        )
        for (conname,) in result.fetchall():
            _validate_ident(conname, label="constraint name")
            await ddl_db.execute(
                text(f'ALTER TABLE {physical_table_name} DROP CONSTRAINT "{conname}"')
            )
            logger.info("dropped_fk_constraint", table=physical_table_name, column=field_name, constraint=conname)

    # ── Junction tables (M:N) ─────────────────────────────────────────────────

    async def create_junction_table(
        self,
        junction_table_name: str,
        from_table: str,
        to_table: str,
    ) -> None:
        """Create a many-to-many junction table with indexed FK columns."""
        _validate_ident(junction_table_name, allow_qualified=True, label="junction table name")
        _validate_ident(from_table, allow_qualified=True, label="from_table")
        _validate_ident(to_table, allow_qualified=True, label="to_table")
        await (await self._ddl_db(junction_table_name)).execute(text(
            f"CREATE TABLE IF NOT EXISTS {junction_table_name} ("
            f"  id VARCHAR(36) PRIMARY KEY, "
            f"  from_id VARCHAR(36) NOT NULL REFERENCES {from_table}(id) ON DELETE CASCADE, "
            f"  to_id   VARCHAR(36) NOT NULL REFERENCES {to_table}(id)   ON DELETE CASCADE, "
            f"  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
            f")"
        ))
        await self._create_index(junction_table_name, "from_id")
        await self._create_index(junction_table_name, "to_id")
        logger.info("created_junction_table", table=junction_table_name)

    async def drop_junction_table(self, junction_table_name: str) -> None:
        _validate_ident(junction_table_name, allow_qualified=True, label="junction table name")
        await (await self._ddl_db(junction_table_name)).execute(
            text(f"DROP TABLE IF EXISTS {junction_table_name}")
        )
        logger.info("dropped_junction_table", table=junction_table_name)

    # ── Index helpers ─────────────────────────────────────────────────────────

    async def _create_unique_index(self, table: str, column: str) -> None:
        _validate_ident(table, allow_qualified=True, label="table name")
        _validate_ident(column, label="column name")
        ref, _ = _index_name(table, "uq", column)
        await (await self._ddl_db(table)).execute(
            text(f"CREATE UNIQUE INDEX IF NOT EXISTS {ref} ON {table}({column})")
        )
        logger.info("created_unique_index", table=table, column=column)

    async def _create_index(self, table: str, column: str) -> None:
        _validate_ident(table, allow_qualified=True, label="table name")
        _validate_ident(column, label="column name")
        ref, _ = _index_name(table, "idx", column)
        await (await self._ddl_db(table)).execute(
            text(f"CREATE INDEX IF NOT EXISTS {ref} ON {table}({column})")
        )
        logger.info("created_index", table=table, column=column)

    async def apply_column_indexing(
        self,
        physical_table_name: str,
        field_name: str,
        *,
        is_unique: bool,
        is_indexed: bool,
    ) -> None:
        """Reconcile a column's UNIQUE / regular index with the requested flags.

        Used when a field's `is_unique` / `is_indexed` is toggled after creation:
        drops any existing uq/idx index on the column, then creates the one that
        matches. Unique takes precedence (a unique index also serves as an
        index), mirroring `add_column`. Idempotent. Creating a UNIQUE index over
        duplicate data raises — that error is intentionally propagated.
        """
        _validate_ident(physical_table_name, allow_qualified=True, label="table name")
        _validate_ident(field_name, label="column name")
        field_name = field_name.lower()
        # Drop both forms first so every transition (none↔idx↔uq) is clean.
        ddl_db = await self._ddl_db(physical_table_name)
        for prefix in ("uq", "idx"):
            _, drop_ref = _index_name(physical_table_name, prefix, field_name)
            try:
                # Savepoint: see drop_column — a failed DROP INDEX must not
                # abort the shard transaction the CREATE below needs.
                async with ddl_db.begin_nested():
                    await ddl_db.execute(text(f"DROP INDEX IF EXISTS {drop_ref}"))
            except Exception as exc:
                # Best-effort: the index may not exist or not be droppable from
                # here. We still (re)create the desired index below, so log and
                # continue rather than failing the whole operation.
                logger.warning(
                    "drop_index_failed",
                    table=physical_table_name,
                    column=field_name,
                    index=drop_ref,
                    error=str(exc),
                )
        if is_unique:
            await self._create_unique_index(physical_table_name, field_name)
        elif is_indexed:
            await self._create_index(physical_table_name, field_name)
