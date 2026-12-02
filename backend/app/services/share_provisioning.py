"""Database objects behind shared tables — triggers and the change log.

All of it lives in the ORG schemas, provisioned at runtime like the tables
themselves (and so carried by `pg_dump --schema` when an org moves shard):

* `{schema}._pike_share_changes` — the provider org's change log. A BIGSERIAL
  `seq` orders changes reliably, which `updated_at` (transaction-start time,
  copied verbatim by imports) cannot.
* `_pike_share_capture` triggers on a shared provider table — every INSERT,
  UPDATE, DELETE and TRUNCATE is logged, whichever code path made it (record
  service, imports, workflow deletes, AI-chat SQL, psql).
* `_pike_replica_guard` triggers on a replica — every write is refused unless
  the session set `pike.share_sync = on` for the transaction, which only the
  sync engine does.

Identifiers are interpolated (DDL cannot bind them), so every one is checked
against the provisioning allowlists first; the table id baked into the
capture trigger is checked as a UUID.
"""
from __future__ import annotations

import re

import structlog
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.services.provisioning_service import _validate_ident, _validate_managed_schema

logger = structlog.get_logger()

CHANGE_LOG = "_pike_share_changes"
SYNC_SETTING = "pike.share_sync"
_UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")


def _split(physical: str) -> tuple[str, str]:
    _validate_ident(physical, allow_qualified=True, label="table name")
    if "." not in physical:
        raise ValueError(f"Shared tables need a schema-qualified table, got {physical!r}")
    schema, base = physical.split(".", 1)
    _validate_managed_schema(schema)
    return schema, base


def change_log(schema: str) -> str:
    _validate_managed_schema(schema)
    return f"{schema}.{CHANGE_LOG}"


async def _run(engine: AsyncEngine, statements: list[str]) -> None:
    """DDL on its own connection, committed together."""
    async with engine.begin() as conn:
        for sql in statements:
            await conn.exec_driver_sql(sql)


def _log_ddl(schema: str) -> list[str]:
    log = change_log(schema)
    return [
        f"CREATE TABLE IF NOT EXISTS {log} ("
        "seq BIGSERIAL PRIMARY KEY, "
        "table_id VARCHAR(36) NOT NULL, "
        "record_id VARCHAR(36), "
        "op CHAR(1) NOT NULL, "
        "at TIMESTAMP NOT NULL DEFAULT clock_timestamp())",
        f"CREATE INDEX IF NOT EXISTS {CHANGE_LOG}_table_seq ON {log} (table_id, seq)",
        f"""CREATE OR REPLACE FUNCTION {schema}._pike_share_capture() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
  IF TG_OP = 'TRUNCATE' THEN
    INSERT INTO {log} (table_id, record_id, op) VALUES (TG_ARGV[0], NULL, 't');
    RETURN NULL;
  ELSIF TG_OP = 'DELETE' THEN
    INSERT INTO {log} (table_id, record_id, op) VALUES (TG_ARGV[0], OLD.id, 'd');
    RETURN OLD;
  END IF;
  IF TG_OP = 'UPDATE' AND NEW.id IS DISTINCT FROM OLD.id THEN
    INSERT INTO {log} (table_id, record_id, op) VALUES (TG_ARGV[0], OLD.id, 'd');
  END IF;
  INSERT INTO {log} (table_id, record_id, op)
    VALUES (TG_ARGV[0], NEW.id, CASE TG_OP WHEN 'INSERT' THEN 'i' ELSE 'u' END);
  RETURN NEW;
END
$fn$""",
    ]


async def ensure_capture(engine: AsyncEngine, physical: str, table_id: str) -> None:
    """Start logging every change to a provider table. Idempotent.

    Creating the trigger takes a brief exclusive lock on the table, which waits
    for in-flight writes — so every write that commits after this returns is
    in the log."""
    schema, _ = _split(physical)
    if not _UUID_RE.fullmatch(table_id or ""):
        raise ValueError(f"Invalid table id {table_id!r}")
    await _run(engine, _log_ddl(schema) + [
        f"DROP TRIGGER IF EXISTS _pike_share_capture ON {physical}",
        f"CREATE TRIGGER _pike_share_capture AFTER INSERT OR UPDATE OR DELETE ON {physical} "
        f"FOR EACH ROW EXECUTE FUNCTION {schema}._pike_share_capture('{table_id}')",
        f"DROP TRIGGER IF EXISTS _pike_share_capture_trunc ON {physical}",
        f"CREATE TRIGGER _pike_share_capture_trunc AFTER TRUNCATE ON {physical} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION {schema}._pike_share_capture('{table_id}')",
    ])
    logger.info("share_capture_installed", table=physical)


async def drop_capture(engine: AsyncEngine, physical: str, table_id: str) -> None:
    """Stop logging a provider table and forget its pending log entries."""
    schema, _ = _split(physical)
    if not _UUID_RE.fullmatch(table_id or ""):
        raise ValueError(f"Invalid table id {table_id!r}")
    log = change_log(schema)
    async with engine.begin() as conn:
        await conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS _pike_share_capture ON {physical}")
        await conn.exec_driver_sql(f"DROP TRIGGER IF EXISTS _pike_share_capture_trunc ON {physical}")
        exists = (await conn.exec_driver_sql(
            "SELECT to_regclass($1) IS NOT NULL", (log,),
        )).scalar()
        if exists:
            await conn.exec_driver_sql(f"DELETE FROM {log} WHERE table_id = $1", (table_id,))
    logger.info("share_capture_dropped", table=physical)


async def ensure_replica_guard(engine: AsyncEngine, physical: str) -> None:
    """Make a replica refuse every write but the sync engine's. Idempotent."""
    schema, _ = _split(physical)
    await _run(engine, [
        f"""CREATE OR REPLACE FUNCTION {schema}._pike_replica_guard() RETURNS trigger
LANGUAGE plpgsql AS $fn$
BEGIN
  IF coalesce(current_setting('{SYNC_SETTING}', true), '') <> 'on' THEN
    RAISE EXCEPTION 'This table is a read-only copy of a table shared by another organization. Change the data there.'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF TG_LEVEL = 'STATEMENT' THEN
    RETURN NULL;
  ELSIF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$fn$""",
        f"DROP TRIGGER IF EXISTS _pike_replica_guard ON {physical}",
        f"CREATE TRIGGER _pike_replica_guard BEFORE INSERT OR UPDATE OR DELETE ON {physical} "
        f"FOR EACH ROW EXECUTE FUNCTION {schema}._pike_replica_guard()",
        f"DROP TRIGGER IF EXISTS _pike_replica_guard_trunc ON {physical}",
        f"CREATE TRIGGER _pike_replica_guard_trunc BEFORE TRUNCATE ON {physical} "
        f"FOR EACH STATEMENT EXECUTE FUNCTION {schema}._pike_replica_guard()",
    ])
    logger.info("share_replica_guard_installed", table=physical)


async def drop_replica_guard(engine: AsyncEngine, physical: str) -> None:
    _split(physical)
    await _run(engine, [
        f"DROP TRIGGER IF EXISTS _pike_replica_guard ON {physical}",
        f"DROP TRIGGER IF EXISTS _pike_replica_guard_trunc ON {physical}",
    ])


async def allow_sync_writes(session: AsyncSession | AsyncConnection) -> None:
    """Open the replica guard for the CURRENT transaction only."""
    from sqlalchemy import text
    await session.execute(text("SELECT set_config(:k, 'on', true)"), {"k": SYNC_SETTING})
