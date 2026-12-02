"""move_org -- move one org's data plane from one shard to another.

Phase 4 of the per-org database plan. Moves exactly one org at a time, inside a
maintenance window that affects only that org; every other org on either shard
keeps serving throughout. Rollback is one UPDATE, because the source data is
left in place until an operator explicitly purges it.

    uv run python scripts/move_org.py status  --org acme
    uv run python scripts/move_org.py move    --org acme --to shard1
    uv run python scripts/move_org.py verify  --org acme --against shard1
    uv run python scripts/move_org.py rollback --org acme --to shard0
    uv run python scripts/move_org.py purge-source --org acme --from shard0

What moves
----------
Two different kinds of thing, and they need two different mechanisms:

* The org's Postgres SCHEMA -- its physical record tables, the `jt_*` junction
  tables and `seq_field_*` sequences that migration 193 gathered into it. Copied
  with `pg_dump --schema` / `pg_restore`, because nothing in the application
  knows their shape: they are provisioned by DDL at request time and Alembic has
  never owned them.
* The ROW tables -- Tier A (`attachments`, `audit_events`, ...) and Tier B
  (`workflow_runs`, `kb_chunks`, ...). These exist on every shard already,
  created by the data-plane baseline, so only this org's rows move -- by scoped
  binary COPY.

The scope of "this org's rows" is resolved from the CONTROL database, never by
joining on the shard. `attachments.app_id` and `record_comments.table_id` point
at `apps` and `tables`, which are control-plane; after Phase 5 the source shard
has no such tables to join against. Resolving the id sets up front and passing
them down as arrays is the only form that keeps working.

The one exception is `workflow_step_runs`, which is scoped through a subquery on
`workflow_runs`. That is not a cross-plane join -- both tables are on the shard --
and it is the only available form, because a step run's only ancestor id lives on
the shard and so cannot be resolved from the control database at all.

Ordering, and which way it fails
--------------------------------
Copy first, flip last. Everything up to the flip writes only to the TARGET, so
the source stays authoritative and complete; a failure anywhere before the flip
un-quiesces the org and leaves it running exactly where it was, with a partial
schema on the target that nothing routes to. The flip itself is a single UPDATE.

The org is quiesced for the whole copy (`orgs.data_plane_status = 'moving'`, see
migration 195), which makes its data plane return 503 with `Retry-After`. That
is not politeness -- a write accepted mid-copy would land on the source after
the copy had already passed that row, and would be lost at the flip.

Requires `pg_dump` and `pg_restore` on PATH, matching or newer than the server.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncpg  # noqa: E402
from sqlalchemy.engine import URL, make_url  # noqa: E402

from app.core.config import settings  # noqa: E402

# ── The data-plane row tables, and how each one is scoped to a single org ─────
#
# Column lists are explicit and must match the data-plane baselines (alembic_data/
# versions/d001_data_plane_baseline.py for Tier A, d002_tier_b.py for Tier B)
# exactly: binary COPY is positional, so a column added to one side and not the
# other corrupts every row rather than failing cleanly. A mismatch is caught up
# front by `_assert_columns_match`.
#
# Every scope takes exactly ONE parameter, always `$1`, named by `param`.
# Postgres requires parameters to be numbered contiguously from $1, so a shared
# four-parameter signature would force each clause to reference all four
# whether it needed them or not.
#
# ORDER IS PARENTS-BEFORE-CHILDREN, and load-bearing. Four foreign keys survive
# the split because both of their ends land on the shard, and a COPY arriving
# out of order would violate them:
#
#     workflow_step_runs.run_id          -> workflow_runs.id
#     workflow_approvals.run_id          -> workflow_runs.id
#     kb_chunks.document_id              -> kb_documents.id
#     kb_documents.source_attachment_id  -> attachments.id
#
# That last one is why Tier B continues this tuple instead of forming a second
# one: `kb_documents` must land after Tier A's `attachments`. `purge-source`
# walks the tuple in REVERSE, for the same reason in the opposite direction.

@dataclass(frozen=True)
class RowTable:
    name: str
    columns: tuple[str, ...]
    scope: str
    param: str  # "org" | "apps" | "tables" | "workflows"


ROW_TABLES: tuple[RowTable, ...] = (
    # ── Tier A (d001) — grows with RECORDS ───────────────────────────────────
    RowTable(
        "record_tombstones",
        ("id", "table_id", "record_id", "deleted_at"),
        "table_id = ANY($1)", "tables",
    ),
    RowTable(
        "attachments",
        ("id", "app_id", "table_id", "record_id", "blob_key", "filename",
         "content_type", "size", "is_svg", "created_by", "created_at", "updated_at"),
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "blob_deletion_queue",
        ("id", "app_id", "blob_key", "backend_source", "encrypted_connection_string",
         "container", "status", "attempts", "next_attempt_at", "last_error", "created_at"),
        # Rows with a NULL app_id are unattributable and stay put: they are
        # pending blob deletions for an app that is already gone, and the
        # sweeper on the source shard will still resolve and run them.
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "record_comments",
        ("id", "table_id", "record_id", "user_id", "content", "parent_id",
         "edited_at", "mentions", "created_at", "updated_at"),
        "table_id = ANY($1)", "tables",
    ),
    RowTable(
        "audit_events",
        ("id", "org_id", "app_id", "actor_id", "actor_ip", "trace_id",
         "event_category", "event_type", "resource_type", "resource_id",
         "before_snapshot", "after_snapshot", "status", "created_at"),
        "org_id = $1", "org",
    ),
    RowTable(
        "notifications",
        ("id", "user_id", "app_id", "title", "message", "is_read", "created_at"),
        # By app, not by user: a user belongs to many orgs and their other orgs'
        # notifications must not travel with this one. An app-less notification
        # cannot be attributed to an org at all -- which is why
        # notification_action now refuses to write one.
        "app_id = ANY($1)", "apps",
    ),

    # ── Tier B (d002) — grows with ACTIVITY ──────────────────────────────────
    #
    # `tool_test_jobs` is deliberately absent. The plan lists it under Tier B,
    # but it stayed in the control database -- see the header of d002_tier_b.py.
    # There is nothing here to move because there is nothing there to move.
    RowTable(
        "workflow_runs",
        ("id", "workflow_id", "trigger_id", "triggered_at", "trigger_type",
         "record_id", "status", "steps_total", "steps_succeeded", "error",
         "duration_ms"),
        # Not by app: `workflow_runs` has no app_id. `workflows.app_id` is NOT
        # NULL, so the workflow id set resolved from the control database covers
        # every run the org can have.
        "workflow_id = ANY($1)", "workflows",
    ),
    RowTable(
        "workflow_step_runs",
        ("id", "run_id", "step_id", "step_order", "action_type", "status",
         "error", "duration_ms", "output", "logs", "started_at"),
        # The only table here scoped by a subquery rather than by a control-plane
        # id array, because a step run's sole ancestor is `workflow_runs.id` --
        # which lives on the shard and cannot be resolved control-side. The
        # subquery stays inside one database, so it is not a cross-plane join.
        # Correct on the target too: `workflow_runs` above has already landed.
        "run_id IN (SELECT id FROM workflow_runs WHERE workflow_id = ANY($1))",
        "workflows",
    ),
    RowTable(
        "workflow_approvals",
        ("id", "workflow_id", "run_id", "step_id", "app_id", "record_id",
         "record_snapshot", "context_snapshot", "remaining_step_ids",
         "approver_user_id", "status", "decision_note", "decided_by",
         "created_at", "decided_at"),
        # By workflow rather than by the nullable `app_id`, so that a pending
        # approval cannot be left behind on the source: a run stranded without
        # its approval can never be resumed.
        "workflow_id = ANY($1)", "workflows",
    ),
    RowTable(
        "kb_documents",
        ("id", "knowledge_base_id", "app_id", "title", "source_type",
         "source_filename", "mime_type", "raw_text", "status", "error",
         "char_count", "chunk_count", "created_by_user_id", "created_at",
         "updated_at", "source_attachment_id", "chunking"),
        # `app_id` is NOT NULL, and it is also what `data_db_for_app` routes on,
        # so this scope is the same rule the application reads by.
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "kb_chunks",
        ("id", "document_id", "knowledge_base_id", "app_id", "chunk_index",
         "content", "token_count", "embedding", "metadata_json", "created_at",
         "updated_at", "embed_text"),
        # `embedding` is a pgvector column. Binary COPY carries it verbatim --
        # asyncpg never decodes the values, it streams the server's own format --
        # so no `vector` codec is needed on either side. What IS needed is the
        # extension on the target, and d002 creates it there.
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "ai_chat_history",
        ("id", "app_id", "user_id", "user_message", "ai_response",
         "execution_result", "created_at", "session_id", "input_tokens",
         "output_tokens", "max_tokens"),
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "ai_build_logs",
        ("id", "app_id", "actor_id", "prompt", "summary", "plan", "created_at"),
        "app_id = ANY($1)", "apps",
    ),
    RowTable(
        "agent_chat_messages",
        ("id", "agent_id", "user_id", "role", "content", "tool_calls",
         "input_tokens", "output_tokens", "created_at", "session_id", "app_id",
         "visibility"),
        # By app, not by agent, because that is how `AgentService._data` routes:
        # `agents.app_id` is nullable for platform-wide system agents, and one
        # of those serves every app, so an agent id names no shard. Rows with a
        # NULL app_id are unattributable and stay put -- the same session that
        # wrote them is the one that will read them back.
        "app_id = ANY($1)", "apps",
    ),
)


def log(msg: str) -> None:
    print(msg, flush=True)


# ── DSNs ──────────────────────────────────────────────────────────────────────

def _libpq_dsn(dsn: str) -> str:
    """Turn a SQLAlchemy asyncpg URL into one libpq and asyncpg both accept.

    Drops the `+asyncpg` driver tag and the dialect-level pool knobs the app
    appends (`prepared_statement_cache_size`), and rewrites SQLAlchemy's
    `ssl=require` into libpq's `sslmode=require` -- `pg_dump` does not know the
    former, and passing it through produces a bewildering connection error.
    """
    url = make_url(dsn)
    query = {
        k: v for k, v in url.query.items()
        if k not in ("prepared_statement_cache_size", "ssl")
    }
    ssl_value = url.query.get("ssl")
    if ssl_value and "sslmode" not in query:
        query["sslmode"] = "require" if ssl_value in ("require", "true", "1") else str(ssl_value)
    # `render_as_string(hide_password=False)`, not `str()`: SQLAlchemy's
    # `__str__` replaces the password with `***`, which connects to nothing and
    # fails as "password authentication failed" rather than as anything that
    # points at the real cause.
    return url.set(drivername="postgresql").set(query=query).render_as_string(
        hide_password=False
    )


def _shard_dsn(shard_id: str) -> str:
    dsn = settings.shard_dsns.get(shard_id)
    if dsn is None:
        raise SystemExit(
            f"Shard {shard_id!r} has no DSN. Known shards: {sorted(settings.shard_dsns)}. "
            f"Set DB_SHARD_DSNS before moving anything."
        )
    return _libpq_dsn(dsn)


# ── Org lookup ────────────────────────────────────────────────────────────────

@dataclass
class OrgPlacement:
    id: str
    slug: str
    name: str
    db_schema: str | None
    shard_id: str
    status: str
    app_ids: list[str]
    table_ids: list[str]
    workflow_ids: list[str]


async def _load_org(control: asyncpg.Connection, ref: str) -> OrgPlacement:
    row = await control.fetchrow(
        "SELECT id, slug, name, db_schema, shard_id, data_plane_status "
        "FROM orgs WHERE id = $1 OR slug = $1",
        ref,
    )
    if row is None:
        raise SystemExit(f"No org with id or slug {ref!r} in the control database.")
    app_ids = [r["id"] for r in await control.fetch(
        "SELECT id FROM apps WHERE org_id = $1", row["id"]
    )]
    table_ids = [r["id"] for r in await control.fetch(
        "SELECT id FROM tables WHERE org_id = $1", row["id"]
    )]
    # Through `apps`, because `workflows` has no org_id of its own -- its
    # `app_id` is NOT NULL and that is the whole of its tenancy.
    workflow_ids = [r["id"] for r in await control.fetch(
        "SELECT w.id FROM workflows w JOIN apps a ON a.id = w.app_id "
        "WHERE a.org_id = $1",
        row["id"],
    )]
    return OrgPlacement(
        id=row["id"],
        slug=row["slug"],
        name=row["name"],
        db_schema=row["db_schema"],
        shard_id=row["shard_id"] or settings.DEFAULT_SHARD_ID,
        status=row["data_plane_status"] or "active",
        app_ids=app_ids,
        table_ids=table_ids,
        workflow_ids=workflow_ids,
    )


def _scope_arg(org: OrgPlacement, tbl: RowTable) -> str | list[str]:
    """The single value `tbl.scope`'s `$1` binds to."""
    return {
        "org": org.id,
        "apps": org.app_ids,
        "tables": org.table_ids,
        "workflows": org.workflow_ids,
    }[tbl.param]


# ── Fingerprints ──────────────────────────────────────────────────────────────

async def _fingerprint(
    conn: asyncpg.Connection, select_sql: str, *args: Any
) -> tuple[int, str]:
    """`(row_count, checksum)` for an arbitrary SELECT.

    The checksum is `md5` over the per-row `md5`s, aggregated in checksum order
    rather than by any key. That makes it independent of physical row order,
    which a COPY does not preserve, without requiring the table to have a
    sortable natural key -- physical record tables are user-shaped and may not.
    """
    row = await conn.fetchrow(
        f"SELECT count(*)::bigint AS n, "
        f"       coalesce(md5(string_agg(h, '' ORDER BY h)), '') AS ck "
        f"FROM (SELECT md5(x.*::text) AS h FROM ({select_sql}) x) s",
        *args,
    )
    return int(row["n"]), row["ck"]


async def _row_table_fingerprints(
    conn: asyncpg.Connection, org: OrgPlacement
) -> dict[str, tuple[int, str]]:
    out: dict[str, tuple[int, str]] = {}
    for tbl in ROW_TABLES:
        cols = ", ".join(tbl.columns)
        sql = f"SELECT {cols} FROM {tbl.name} WHERE {tbl.scope}"
        out[tbl.name] = await _fingerprint(conn, sql, _scope_arg(org, tbl))
    return out


async def _schema_fingerprints(
    conn: asyncpg.Connection, schema: str
) -> dict[str, tuple[int, str]]:
    """Fingerprint every physical table in the org's schema.

    `SELECT *`, deliberately: these tables are provisioned at runtime and their
    column set is exactly what has to survive the move. Listing columns here
    would only compare the ones this script happened to know about.
    """
    names = [r["table_name"] for r in await conn.fetch(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = $1 AND table_type = 'BASE TABLE' ORDER BY table_name",
        schema,
    )]
    out: dict[str, tuple[int, str]] = {}
    for name in names:
        out[name] = await _fingerprint(conn, f'SELECT * FROM "{schema}"."{name}"')
    return out


async def _sequence_values(conn: asyncpg.Connection, schema: str) -> dict[str, int]:
    """Current value of every sequence in the schema.

    Autonumber fields hand out ids from these (`seq_field_*`). A sequence that
    arrives reset would re-issue numbers that existing records already carry, so
    this is compared as strictly as row data.
    """
    names = [r["sequence_name"] for r in await conn.fetch(
        "SELECT sequence_name FROM information_schema.sequences "
        "WHERE sequence_schema = $1 ORDER BY sequence_name",
        schema,
    )]
    out: dict[str, int] = {}
    for name in names:
        out[name] = int(await conn.fetchval(
            f'SELECT last_value FROM "{schema}"."{name}"'
        ))
    return out


def _diff(label: str, source: dict, target: dict) -> list[str]:
    problems: list[str] = []
    for key in sorted(set(source) | set(target)):
        a, b = source.get(key), target.get(key)
        if a == b:
            log(f"    ok    {label} {key}: {a}")
        elif key not in target:
            problems.append(f"{label} {key} missing on target (source: {a})")
        elif key not in source:
            # Extra rows on the target are as disqualifying as missing ones --
            # it means the target was not empty and this move would merge two
            # orgs' data together.
            problems.append(f"{label} {key} present on target but not source ({b})")
        else:
            problems.append(f"{label} {key} MISMATCH source={a} target={b}")
    return problems


# ── pg_dump / pg_restore ──────────────────────────────────────────────────────

def _tool(name: str) -> str:
    """Resolve `name` on PATH, or explain what to install.

    The resolved path is what gets executed, not the bare name. `shutil.which`
    honours PATHEXT while `CreateProcess` does not, so on Windows a bare name
    can pass this check and then fail at the call as a bare `WinError 2` — the
    one failure mode where "not found" is least obvious.
    """
    found = shutil.which(name)
    if found is None:
        raise SystemExit(
            f"{name} not found on PATH. The org schema is copied with "
            f"pg_dump/pg_restore; install the Postgres client tools "
            f"(matching or newer than the server) and retry."
        )
    return found


def _require_tools() -> None:
    for tool in ("pg_dump", "pg_restore"):
        _tool(tool)


def _split_password(dsn: str) -> tuple[str, str | None]:
    """`(dsn without the password, password)`.

    A DSN on a command line is readable by every user on the box for as long as
    the dump runs — `ps` shows the full argv. libpq reads `PGPASSWORD` from the
    environment instead, which is not in argv.
    """
    url = make_url(dsn)
    # Rebuilt rather than `url.set(password=None)`: `set()` treats None as
    # "leave unchanged", so that call silently keeps the password in argv.
    stripped = URL.create(
        drivername=url.drivername,
        username=url.username,
        host=url.host,
        port=url.port,
        database=url.database,
        query=url.query,
    )
    return stripped.render_as_string(hide_password=False), url.password


def _run(cmd: list[str], *, what: str, password: str | None = None) -> None:
    log(f"  $ {' '.join(cmd[:2])} ... ({what})")
    env = {**os.environ, "PGPASSWORD": password} if password else None
    result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if result.returncode != 0:
        sys.stderr.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise RuntimeError(f"{what} failed with exit code {result.returncode}")
    # pg_restore reports non-fatal issues on stderr with a zero exit status;
    # surface them rather than letting a half-restored schema look clean.
    if result.stderr.strip():
        log(f"    {what} stderr: {result.stderr.strip()[:2000]}")


def _dump_schema(source_dsn: str, schema: str, out_file: Path) -> None:
    dsn, password = _split_password(source_dsn)
    _run(
        [
            _tool("pg_dump"), "--format=custom", "--no-owner", "--no-privileges",
            f"--schema={schema}", f"--file={out_file}", dsn,
        ],
        what=f"pg_dump of schema {schema}",
        password=password,
    )


def _restore_schema(target_dsn: str, dump_file: Path) -> None:
    dsn, password = _split_password(target_dsn)
    _run(
        [
            _tool("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error",
            f"--dbname={dsn}", str(dump_file),
        ],
        what="pg_restore",
        password=password,
    )


# ── Row-table copy ────────────────────────────────────────────────────────────

async def _assert_columns_match(
    source: asyncpg.Connection, target: asyncpg.Connection
) -> None:
    """Refuse to binary-COPY into a table whose shape differs from the source.

    Binary COPY is positional and untyped at the protocol level, so a column
    order or type difference does not raise -- it writes garbage. Checking first
    turns "two shards on different data-plane revisions" from silent corruption
    into a refusal to start.
    """
    query = (
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = $1 ORDER BY ordinal_position"
    )
    for tbl in ROW_TABLES:
        src = [(r["column_name"], r["data_type"]) for r in await source.fetch(query, tbl.name)]
        tgt = [(r["column_name"], r["data_type"]) for r in await target.fetch(query, tbl.name)]
        if not src:
            raise SystemExit(f"Source shard has no `{tbl.name}` table.")
        if not tgt:
            raise SystemExit(
                f"Target shard has no `{tbl.name}` table. Run the data-plane "
                f"migrations against it first (they run at boot; see "
                f"_run_data_plane_migrations in app/main.py)."
            )
        if src != tgt:
            raise SystemExit(
                f"`{tbl.name}` differs between shards:\n"
                f"  source: {src}\n  target: {tgt}\n"
                f"Bring both to the same alembic_data revision before moving."
            )
        declared = set(tbl.columns)
        actual = {c for c, _ in src}
        if declared != actual:
            raise SystemExit(
                f"`{tbl.name}` columns in this script are stale: "
                f"missing {sorted(actual - declared)}, unknown {sorted(declared - actual)}. "
                f"Update ROW_TABLES to match the data-plane baseline."
            )


async def _copy_row_tables(
    source: asyncpg.Connection,
    target: asyncpg.Connection,
    org: OrgPlacement,
    work_dir: Path,
) -> None:
    for tbl in ROW_TABLES:
        cols = ", ".join(tbl.columns)
        path = work_dir / f"{tbl.name}.bin"
        await source.copy_from_query(
            f"SELECT {cols} FROM {tbl.name} WHERE {tbl.scope}",
            _scope_arg(org, tbl),
            output=str(path),
            format="binary",
        )
        # Via a file rather than streaming shard-to-shard: the intermediate is
        # what makes a failed step re-runnable and inspectable, and an org small
        # enough to move in a maintenance window is small enough to land on disk.
        await target.copy_to_table(
            tbl.name, source=str(path), columns=list(tbl.columns), format="binary"
        )
        size = path.stat().st_size
        log(f"    copied {tbl.name} ({size:,} bytes)")


# ── Quiesce ───────────────────────────────────────────────────────────────────

async def _set_status(control: asyncpg.Connection, org_id: str, status: str) -> None:
    await control.execute(
        "UPDATE orgs SET data_plane_status = $2, updated_at = now() WHERE id = $1",
        org_id, status,
    )


async def _drain(seconds: int) -> None:
    """Wait for every replica to see the quiesce and for in-flight work to end.

    Two separate things, both covered by one wait. Replicas cache org->shard
    (and the quiesce flag with it) for `SHARD_MAP_TTL_SECONDS`, so that is the
    floor. On top of it, a request that resolved the org BEFORE the flag was set
    keeps its pinned shard for the rest of the request by design -- so the wait
    must also outlast the slowest request, not merely the cache.
    """
    log(f"  draining for {seconds}s (TTL {settings.SHARD_MAP_TTL_SECONDS}s + in-flight requests)")
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        await asyncio.sleep(min(5, max(0.1, deadline - time.monotonic())))
        log(f"    {max(0, int(deadline - time.monotonic()))}s left")


# ── Commands ──────────────────────────────────────────────────────────────────

async def cmd_status(args: argparse.Namespace) -> int:
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
        log(f"org          {org.name} ({org.slug})")
        log(f"id           {org.id}")
        log(f"schema       {org.db_schema or '<not provisioned>'}")
        log(f"shard        {org.shard_id}")
        log(f"data plane   {org.status}")
        log(f"scope        {len(org.app_ids)} apps, {len(org.table_ids)} tables, "
            f"{len(org.workflow_ids)} workflows")
        log(f"configured   {sorted(settings.shard_dsns)}")
    finally:
        await control.close()
    return 0


async def cmd_quiesce(args: argparse.Namespace) -> int:
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
        await _set_status(control, org.id, "moving")
        log(f"{org.slug}: data plane quiesced. Reads and writes now return 503.")
        log(f"Replicas converge within {settings.SHARD_MAP_TTL_SECONDS}s.")
    finally:
        await control.close()
    return 0


async def cmd_resume(args: argparse.Namespace) -> int:
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
        await _set_status(control, org.id, "active")
        log(f"{org.slug}: data plane active on shard {org.shard_id}.")
    finally:
        await control.close()
    return 0


async def _verify(
    org: OrgPlacement, source_dsn: str, target_dsn: str
) -> list[str]:
    source = await asyncpg.connect(source_dsn)
    target = await asyncpg.connect(target_dsn)
    try:
        problems: list[str] = []
        log("  row tables:")
        problems += _diff(
            "rows",
            await _row_table_fingerprints(source, org),
            await _row_table_fingerprints(target, org),
        )
        if org.db_schema:
            log("  physical tables:")
            problems += _diff(
                "table",
                await _schema_fingerprints(source, org.db_schema),
                await _schema_fingerprints(target, org.db_schema),
            )
            log("  sequences:")
            problems += _diff(
                "sequence",
                await _sequence_values(source, org.db_schema),
                await _sequence_values(target, org.db_schema),
            )
        return problems
    finally:
        await source.close()
        await target.close()


async def cmd_verify(args: argparse.Namespace) -> int:
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
    finally:
        await control.close()
    log(f"Comparing {org.slug} on {org.shard_id} against {args.against}:")
    problems = await _verify(org, _shard_dsn(org.shard_id), _shard_dsn(args.against))
    if problems:
        log("\nMISMATCH:")
        for p in problems:
            log(f"  - {p}")
        return 1
    log("\nIdentical.")
    return 0


async def cmd_move(args: argparse.Namespace) -> int:
    _require_tools()
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    quiesced = False
    try:
        org = await _load_org(control, args.org)
        target_id = args.to

        if target_id == org.shard_id:
            raise SystemExit(f"{org.slug} is already on {target_id}.")
        if not org.db_schema:
            raise SystemExit(
                f"{org.slug} has no db_schema, so it has no physical tables to "
                f"move. Provision it first (OrgService.ensure_org_schema)."
            )
        if not await control.fetchval("SELECT 1 FROM shards WHERE id = $1", target_id):
            raise SystemExit(
                f"No `shards` row for {target_id!r}. orgs.shard_id has an FK to "
                f"it, so the flip would fail after the copy. Insert the row first."
            )
        source_dsn, target_dsn = _shard_dsn(org.shard_id), _shard_dsn(target_id)

        log(f"Moving {org.name} ({org.slug})")
        log(f"  {org.shard_id} -> {target_id}")
        log(f"  schema {org.db_schema}, {len(org.app_ids)} apps, "
            f"{len(org.table_ids)} tables, {len(org.workflow_ids)} workflows")
        if not args.yes:
            if input("\nProceed? This quiesces the org. [y/N] ").strip().lower() != "y":
                return 1

        source = await asyncpg.connect(source_dsn)
        target = await asyncpg.connect(target_dsn)
        try:
            if await target.fetchval(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = $1",
                org.db_schema,
            ):
                raise SystemExit(
                    f"Schema {org.db_schema} already exists on {target_id}. "
                    f"Restoring into it would merge two copies. Drop it there "
                    f"first if it is debris from a failed run."
                )
            await _assert_columns_match(source, target)
        finally:
            await source.close()
            await target.close()

        # ── Quiesce, then drain ────────────────────────────────────────────
        await _set_status(control, org.id, "moving")
        quiesced = True
        log("\nQuiesced.")
        await _drain(args.drain or settings.SHARD_MAP_TTL_SECONDS * 2)

        work_dir = Path(args.work_dir) if args.work_dir else Path(
            tempfile.mkdtemp(prefix=f"move_{org.slug}_")
        )
        work_dir.mkdir(parents=True, exist_ok=True)
        log(f"\nWorking in {work_dir}")

        # ── Copy ───────────────────────────────────────────────────────────
        dump_file = work_dir / f"{org.db_schema}.dump"
        log("\nSchema:")
        _dump_schema(source_dsn, org.db_schema, dump_file)
        _restore_schema(target_dsn, dump_file)

        log("\nRow tables:")
        source = await asyncpg.connect(source_dsn)
        target = await asyncpg.connect(target_dsn)
        try:
            await _copy_row_tables(source, target, org, work_dir)
        finally:
            await source.close()
            await target.close()

        # ── Verify BEFORE flipping ─────────────────────────────────────────
        log("\nVerifying:")
        problems = await _verify(org, source_dsn, target_dsn)
        if problems:
            log("\nVERIFICATION FAILED -- not flipping:")
            for p in problems:
                log(f"  - {p}")
            log(
                f"\nThe org will be resumed on {org.shard_id}, where its data is "
                f"untouched. Drop the partial copy on {target_id} before retrying:"
            )
            log(f'  DROP SCHEMA "{org.db_schema}" CASCADE;')
            return 1
        log("  all fingerprints match")

        # ── Flip ───────────────────────────────────────────────────────────
        await control.execute(
            "UPDATE orgs SET shard_id = $2, data_plane_status = 'active', "
            "updated_at = now() WHERE id = $1",
            org.id, target_id,
        )
        quiesced = False
        log(f"\n{org.slug} is live on {target_id}.")
        log(f"Replicas pick it up within {settings.SHARD_MAP_TTL_SECONDS}s.")
        log("\nThe source copy is intact and untouched. Soak, then:")
        log(f"  rollback:  python scripts/move_org.py rollback --org {org.slug} --to {org.shard_id}")
        log(f"  purge:     python scripts/move_org.py purge-source --org {org.slug} --from {org.shard_id}")
        return 0
    finally:
        if quiesced:
            # Reached only on an abort before the flip, so the source is still
            # whole and authoritative. Resuming there is strictly better than
            # leaving the org dark while an operator reads the traceback.
            try:
                org_id = (await control.fetchval(
                    "SELECT id FROM orgs WHERE id = $1 OR slug = $1", args.org
                ))
                if org_id:
                    await _set_status(control, org_id, "active")
                    log("\nAborted before the flip -- org resumed on its original shard.")
            except Exception as exc:  # noqa: BLE001
                log(f"\nCOULD NOT RESUME THE ORG: {exc}")
                log("Run: python scripts/move_org.py resume --org " + args.org)
        await control.close()


async def cmd_rollback(args: argparse.Namespace) -> int:
    """Point the org back at a shard that still holds its data.

    Only valid while the source has not been purged -- which is the entire point
    of leaving it in place for a soak. Anything written since the flip lives on
    the shard being rolled back FROM and does not come with; that is the cost of
    a rollback and the reason the soak is short.
    """
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
        if args.to == org.shard_id:
            raise SystemExit(f"{org.slug} is already on {args.to}.")
        target_dsn = _shard_dsn(args.to)
        conn = await asyncpg.connect(target_dsn)
        try:
            if org.db_schema and not await conn.fetchval(
                "SELECT 1 FROM information_schema.schemata WHERE schema_name = $1",
                org.db_schema,
            ):
                raise SystemExit(
                    f"Shard {args.to} does not have schema {org.db_schema} -- it "
                    f"does not hold this org's data. Refusing to point at it."
                )
        finally:
            await conn.close()
        log(f"Rolling {org.slug} back: {org.shard_id} -> {args.to}")
        log("Anything written on the current shard since the move stays there.")
        if not args.yes:
            if input("Proceed? [y/N] ").strip().lower() != "y":
                return 1
        await control.execute(
            "UPDATE orgs SET shard_id = $2, data_plane_status = 'active', "
            "updated_at = now() WHERE id = $1",
            org.id, args.to,
        )
        log(f"{org.slug} is live on {args.to}.")
    finally:
        await control.close()
    return 0


async def cmd_purge_source(args: argparse.Namespace) -> int:
    """Delete the org's data from a shard it no longer lives on. Irreversible."""
    control = await asyncpg.connect(_libpq_dsn(settings.DATABASE_URL))
    try:
        org = await _load_org(control, args.org)
        if args.source == org.shard_id:
            raise SystemExit(
                f"{args.source} is where {org.slug} currently LIVES. Purging it "
                f"would delete the org's data."
            )
        log(f"About to permanently delete {org.slug}'s data from {args.source}:")
        log(f"  DROP SCHEMA {org.db_schema} CASCADE")
        for tbl in reversed(ROW_TABLES):
            log(f"  DELETE FROM {tbl.name} WHERE {tbl.scope}")
        log("\nThis ends the ability to roll back.")
        if not args.yes:
            if input(f"Type the org slug to confirm [{org.slug}]: ").strip() != org.slug:
                return 1
        conn = await asyncpg.connect(_shard_dsn(args.source))
        try:
            async with conn.transaction():
                # Reversed: children first. Deleting `workflow_runs` ahead of
                # `workflow_step_runs` would cascade the step runs away and then
                # report "DELETE 0" for them, which reads as "there were none".
                for tbl in reversed(ROW_TABLES):
                    deleted = await conn.execute(
                        f"DELETE FROM {tbl.name} WHERE {tbl.scope}", _scope_arg(org, tbl)
                    )
                    log(f"  {tbl.name}: {deleted}")
                if org.db_schema:
                    await conn.execute(f'DROP SCHEMA IF EXISTS "{org.db_schema}" CASCADE')
                    log(f"  dropped schema {org.db_schema}")
        finally:
            await conn.close()
        log(f"\n{org.slug} purged from {args.source}.")
    finally:
        await control.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Move one org's data plane between shards.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def org_arg(p: argparse.ArgumentParser) -> None:
        p.add_argument("--org", required=True, help="org id or slug")

    p = sub.add_parser("status", help="show an org's placement")
    org_arg(p)

    p = sub.add_parser("move", help="quiesce, copy, verify and flip")
    org_arg(p)
    p.add_argument("--to", required=True, help="target shard id")
    p.add_argument("--work-dir", help="where to write the dump and COPY files")
    p.add_argument(
        "--drain", type=int,
        help="seconds to wait after quiescing (default: 2x SHARD_MAP_TTL_SECONDS)",
    )
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")

    p = sub.add_parser("verify", help="compare an org's data across two shards")
    org_arg(p)
    p.add_argument("--against", required=True, help="shard id to compare with")

    p = sub.add_parser("quiesce", help="return 503 for this org's data plane")
    org_arg(p)

    p = sub.add_parser("resume", help="undo quiesce")
    org_arg(p)

    p = sub.add_parser("rollback", help="point the org back at its previous shard")
    org_arg(p)
    p.add_argument("--to", required=True, help="shard id that still holds the data")
    p.add_argument("--yes", action="store_true")

    p = sub.add_parser("purge-source", help="delete the org's data from an old shard")
    org_arg(p)
    p.add_argument("--from", dest="source", required=True, help="shard id to purge")
    p.add_argument("--yes", action="store_true")

    args = parser.parse_args()
    handlers = {
        "status": cmd_status,
        "move": cmd_move,
        "verify": cmd_verify,
        "quiesce": cmd_quiesce,
        "resume": cmd_resume,
        "rollback": cmd_rollback,
        "purge-source": cmd_purge_source,
    }
    if os.name == "nt":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(handlers[args.command](args))


if __name__ == "__main__":
    raise SystemExit(main())
