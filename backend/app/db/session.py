import sys
from collections.abc import AsyncGenerator

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session

from app.core.config import settings


def _register_pgvector_on(target: AsyncEngine) -> None:
    """Register the pgvector asyncpg codec on each new connection of `target`.

    Makes the `vector` type bind/return as native Python lists for ORM access.
    Best-effort: on a brand-new database (before migration 138 runs
    `CREATE EXTENSION vector`) the type doesn't exist yet, so we swallow the
    error — the KB query/insert paths also cast through `::vector` text so they
    work regardless of codec registration.
    """
    @event.listens_for(target.sync_engine, "connect")
    def _on_connect(dbapi_connection, _record) -> None:  # noqa: ANN001
        async def _reg(raw_conn) -> None:
            try:
                from pgvector.asyncpg import register_vector
                await register_vector(raw_conn)
            except Exception:
                pass  # extension not installed yet, or already registered
        try:
            dbapi_connection.run_async(_reg)
        except Exception:
            pass


def make_engine(
    database_url: str,
    *,
    pool_size: int,
    max_overflow: int,
    pool_timeout: int | None = None,
    poolclass: type | None = None,
    server_settings: dict[str, str] | None = None,
) -> AsyncEngine:
    """Build an engine configured for DDL-at-runtime tables.

    Every engine in the process — the control database and every shard — MUST
    come from here. The settings below are not tuning knobs; they are what
    makes a table whose columns change mid-request safe to query, and a shard
    is exactly where such tables live.

    For asyncpg we disable SQLAlchemy's *own* prepared-statement cache (the
    dialect-level `prepared_statement_cache_size`, default 100) in addition to
    asyncpg's client cache. That dialect cache keys prepared statements by SQL
    text, so a `SELECT *` on a dynamic table keeps a stale row description
    after ALTER TABLE ADD COLUMN — producing "the number of columns in the
    result row (N+1) is different from what was described (N)" when a record is
    added to a grid right after a column was added. Both caches must be off.

    `server_settings` merges extra asyncpg session parameters on top of the
    mandatory ones — used by the read-replica engines, which add
    `default_transaction_read_only=on`. It cannot override `plan_cache_mode`:
    that one is part of what makes a dynamic table safe to query, not a
    preference. Ignored on non-asyncpg drivers, like the rest of connect_args.
    """
    url = make_url(database_url)
    is_asyncpg = url.get_backend_name() == "postgresql" and url.get_driver_name() == "asyncpg"

    # asyncpg-only connect_args; other drivers (e.g. sqlite in tests) reject them.
    connect_args: dict = {}
    if is_asyncpg:
        url = url.set(query={**url.query, "prepared_statement_cache_size": "0"})
        connect_args = {
            # Disable asyncpg's client-side prepared-statement cache so DDL
            # changes (ALTER TABLE ADD COLUMN during CSV import, field add in
            # builder, etc.) never invalidate cached row descriptions mid-request.
            "statement_cache_size": 0,
            # Force Postgres to re-plan every query instead of holding a cached
            # generic plan on the backend session. Without this, a backend
            # process can keep a plan with N columns even after ALTER TABLE ADD
            # COLUMN creates an N+1 layout — producing "result row (N+1) is
            # different from what was described (N)" until that connection is
            # recycled.
            "server_settings": {
                **(server_settings or {}),
                # Last, so a caller's server_settings cannot displace it.
                "plan_cache_mode": "force_custom_plan",
            },
        }

    # `poolclass` exists for the test harness, which needs NullPool: pytest gives
    # each test its own event loop, and a connection pooled by one test then
    # fails in the next as "attached to a different loop". A pool's sizing
    # arguments are invalid without a pool, so they are dropped together — and
    # everything below them, which is what actually makes a shard safe to query,
    # is not.
    pool_args: dict = (
        {"poolclass": poolclass}
        if poolclass is not None
        else {
            # Sized explicitly rather than left on SQLAlchemy's 5 + 10 default,
            # because the ceiling is per SERVER while the pool is per REPLICA:
            # (pool_size + max_overflow) x maxReplicas must stay under the Azure
            # Flexible Server max-user-connections for the tier (B1ms 35, D2s_v3
            # 844), or scale-out under load produces "FATAL: sorry, too many
            # clients already". With shards the multiplier is (shards + 1) — see
            # `app.db.routing.assert_connection_budget`.
            "pool_size": pool_size,
            "max_overflow": max_overflow,
            "pool_timeout": (
                pool_timeout if pool_timeout is not None else settings.DB_POOL_TIMEOUT
            ),
        }
    )

    new_engine = create_async_engine(
        url,
        echo=False,
        future=True,
        # Validate each pooled connection before handing it to a request — drops
        # stale connections whose server-side caches went out of sync with DDL.
        # This costs a round-trip per checkout, but correctness here is not
        # negotiable: see the DDL-at-runtime note above.
        pool_pre_ping=True,
        connect_args=connect_args,
        **pool_args,
    )
    _register_pgvector_on(new_engine)

    if is_asyncpg and sys.platform == "win32":
        # On Windows under the selector event loop — which `uvicorn --reload`
        # forces — asyncpg's batched bind_execute_many can silently lose the
        # TAIL of a large parameter batch: the flush "succeeds" but the last
        # row(s) never reach the server. Observed 2026-10-12 as an imported app
        # arriving without its final dashboards; reproduced at ~20-50% per
        # import with WindowsSelectorEventLoopPolicy and never under the
        # proactor loop (forensics: docs/wip/import-page-drop-2026-10-12/).
        # Executing the sets one at a time uses the ordinary single-statement
        # path, which is unaffected. Dev-only cost: deployed containers are
        # Linux, so this never registers there.
        @event.listens_for(new_engine.sync_engine, "do_executemany", retval=True)
        def _executemany_one_by_one(cursor, statement, parameters, context):  # noqa: ANN001
            for param_set in parameters:
                cursor.execute(statement, param_set)
            return True

    return new_engine


# The control-plane engine: identity, tenancy, RBAC and all configuration.
engine = make_engine(
    settings.DATABASE_URL,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


# ── Permission-memo invalidation ──────────────────────────────────────────────
#
# PermissionService memoizes metadata lookups on `Session.info` for the life of
# one request (see app/services/permission_service.py). Anything that writes an
# RBAC row inside that same request must drop the memo, or the rest of the
# request answers from a pre-write snapshot — e.g. a route that revokes a
# membership and then re-reads effective permissions to build its response.
#
# Matched by table name rather than by importing the model classes: this runs on
# every flush, and app/db/session.py is imported by nearly everything, so a
# module-level model import would risk a cycle for no benefit.
_RBAC_TABLES = frozenset({
    "users",               # is_super_admin
    "apps",                # org_id, created_by
    "org_memberships",
    "app_memberships",
    "roles",
    "permission_grants",
    "field_permissions",
    "row_security_filters",
})


def _touches_rbac(session) -> bool:
    for obj in (*session.new, *session.dirty, *session.deleted):
        table = getattr(type(obj), "__tablename__", None)
        if table in _RBAC_TABLES:
            return True
    return False


@event.listens_for(Session, "after_flush")
def _invalidate_perm_memo_on_flush(session, _flush_context) -> None:
    if _touches_rbac(session):
        session.info.pop("_perm_memo", None)


@event.listens_for(Session, "after_soft_rollback")
def _invalidate_perm_memo_on_rollback(session, _previous_transaction) -> None:
    # A rollback expires the instances the memo holds (AppMembership/Role come
    # back as ORM objects), and undoes writes it may have been invalidated for.
    # Cheapest correct answer is to drop the whole memo.
    session.info.pop("_perm_memo", None)
    session.info.pop("_catalog_memo", None)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    from app.db.routing import (
        close_data_sessions,
        commit_data_sessions,
        rollback_data_sessions,
    )

    async with AsyncSessionLocal() as session:
        try:
            yield session
            # Data plane first, control plane second. A failure between them
            # leaves a physical object or row that no metadata points at —
            # invisible and reclaimable. The reverse order would leave metadata
            # pointing at something that does not exist, which breaks the app.
            await commit_data_sessions(session)
            await session.commit()
            # After the commit, never before: a data-plane sweep that fails
            # here leaks rows on a shard, which is recoverable. Running it
            # first and then failing the commit would delete the data of an
            # app that still exists, which is not. See data_plane_sweeper.
            from app.services.data_plane_sweeper import run_pending_sweeps
            await run_pending_sweeps(session)
        except Exception:
            await rollback_data_sessions(session)
            await session.rollback()
            raise
        finally:
            await close_data_sessions(session)
            await session.close()
