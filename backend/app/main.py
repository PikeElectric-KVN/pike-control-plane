import os
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager

from app.core.config import settings
from app.core.errors import PikeException, pike_exception_handler, unhandled_exception_handler
from app.api.router import api_router
from app.audit.middleware import AuditContextMiddleware
from app.api.middleware.logging import CatchUnhandledMiddleware, LoggingMiddleware
from app.db.session import engine

# Import all models so Base.metadata knows about every table
import app.db.all_models  # noqa: F401


# ASCII "KBMIGRAT" — see _run_alembic_migrations.
_MIGRATION_LOCK_KEY = 0x4B424D4947524154


async def _run_alembic_migrations() -> None:
    """Run all pending Alembic migrations using the existing async engine."""
    from alembic.config import Config
    from alembic import command
    from sqlalchemy import text

    backend_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(backend_root, "alembic.ini"))
    # `script_location` in the ini is relative, so Alembic resolves it against
    # the process CWD. Anchor it to the backend root instead: the ini path is
    # already absolute, and leaving the two disagreeing means migrations run
    # only when the process happens to have been started from `backend/`.
    cfg.set_main_option("script_location", os.path.join(backend_root, "alembic"))

    def _do_migrate(sync_conn) -> None:
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

    async with engine.begin() as conn:
        # Every replica runs this on boot, so at prod's 2-10 replicas they would
        # otherwise all attempt the same upgrade at once. A transaction-scoped
        # advisory lock serialises them: the first replica migrates, the rest
        # block here and then find the version table already at head and fall
        # through in milliseconds. Released automatically on commit/rollback.
        await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _MIGRATION_LOCK_KEY})
        await conn.run_sync(_do_migrate)


# ASCII "KBMIGDAT" — base key for the per-shard data-plane migration lock.
_DATA_MIGRATION_LOCK_KEY = 0x4B424D4947444154


async def _run_data_plane_migrations() -> None:
    """Bring every shard's data-plane schema to head (see alembic_data.ini).

    Separate from `_run_alembic_migrations` because it is a different history
    against a different set of databases: the control DB gets `alembic/`, each
    shard gets `alembic_data/`. Running one on the other's database is exactly
    the mistake the two-history split exists to prevent.
    """
    import zlib
    from alembic.config import Config
    from alembic import command
    from sqlalchemy import text
    from app.db.routing import engine_for_shard, is_control_shard

    backend_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg = Config(os.path.join(backend_root, "alembic_data.ini"))
    # Anchored for the same reason as `_run_alembic_migrations` above.
    cfg.set_main_option("script_location", os.path.join(backend_root, "alembic_data"))

    def _do_migrate(sync_conn) -> None:
        cfg.attributes["connection"] = sync_conn
        command.upgrade(cfg, "head")

    for shard_id in sorted(settings.shard_dsns):
        if is_control_shard(shard_id):
            # Single-database deployment. The Tier A tables already exist here
            # and belong to the control history; the baseline would only
            # collide with them. Phase 5 is what hands them over.
            logging.getLogger(__name__).info(
                "data plane: shard %s is the control database — skipping its baseline", shard_id
            )
            continue
        # crc32, not hash(): Python randomises str hashing per process, and
        # every replica must compute the same lock key for the same shard.
        key = _DATA_MIGRATION_LOCK_KEY ^ zlib.crc32(shard_id.encode())
        async with engine_for_shard(shard_id).begin() as conn:
            await conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": key})
            await conn.run_sync(_do_migrate)


async def _ensure_default_shard_registered() -> None:
    """Guarantee `shards` has a row for DEFAULT_SHARD_ID.

    `orgs.shard_id` is a foreign key into `shards`, and
    `pick_shard_for_new_org` falls back to DEFAULT_SHARD_ID whenever the
    registry names nothing this deployment can reach. Without a row for it that
    fallback is not a fallback at all — org creation dies with a foreign key
    violation, which is a confusing way to learn the registry was never seeded.

    Migration 194 inserts this row for a deployment that migrates. This covers
    the ones that do not: a database built from `Base.metadata.create_all`, and
    a brand-new deployment on its first boot. Only the DEFAULT shard is
    auto-registered — adding a DSN for a new shard must not silently start
    placing orgs on it before an operator says so.
    """
    from sqlalchemy import text
    from app.db.session import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        await db.execute(
            text(
                "INSERT INTO shards (id, label, is_accepting_new_orgs, created_at, updated_at) "
                "VALUES (:id, :label, true, now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": settings.DEFAULT_SHARD_ID, "label": "default"},
        )
        await db.commit()


async def _ensure_default_runtime() -> str | None:
    """Create the embedded 'Default Runtime' if no default exists for the system.

    Returns the runtime's id (used by the in-process queue worker) or None if
    WORKFLOW_QUEUE_WORKER_ENABLED is false (i.e. a standalone runtime handles all jobs).
    """
    if not getattr(settings, "WORKFLOW_QUEUE_WORKER_ENABLED", True):
        return None

    import hashlib, secrets, uuid as _uuid
    from sqlalchemy import select, update as _update
    from app.db.session import AsyncSessionLocal
    from app.models.runtime import Runtime

    async with AsyncSessionLocal() as db:
        # Look for an existing system default runtime (org_id IS NULL, is_default=True)
        existing = (await db.execute(
            select(Runtime).where(Runtime.org_id.is_(None), Runtime.is_default.is_(True))
        )).scalar_one_or_none()

        if existing:
            return existing.id

        # Create the embedded default runtime with a stable internal key
        plain = f"pk_rt_{secrets.token_hex(32)}"
        key_hash = hashlib.sha256(plain.encode()).hexdigest()
        runtime = Runtime(
            id=str(_uuid.uuid4()),
            org_id=None,
            name="Default Runtime (embedded)",
            key_hash=key_hash,
            key_prefix=plain[:14] + "…",
            is_default=True,
            status="online",
        )
        db.add(runtime)
        await db.commit()
        logging.getLogger(__name__).info("Created embedded default runtime: %s", runtime.id)
        return runtime.id


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.core.vault import load_secrets
    from app.workflow.scheduler import start as start_scheduler, stop as stop_scheduler
    from app.workflow.queue_worker import start as start_queue_worker, stop as stop_queue_worker
    from app.services.blob_cleanup_service import start as start_blob_sweeper, stop as stop_blob_sweeper
    from app.services.share_sync_service import start as start_share_sync, stop as stop_share_sync
    from app.db.routing import assert_connection_budget, dispose_engines
    await load_secrets(settings)
    # After load_secrets — DSNs can arrive from Key Vault — and before anything
    # opens a connection. A budget that does not fit is a configuration error,
    # and failing the boot is cheaper than finding out as "sorry, too many
    # clients already" during a scale-out under load.
    assert_connection_budget()
    await _run_alembic_migrations()
    await _run_data_plane_migrations()
    # Recycle pooled connections opened before migrations so the pgvector codec
    # (registered on connect in app/db/session.py) binds against the `vector`
    # extension that migration 138 creates — relevant only on a brand-new DB's
    # first boot, where the pre-migration connection skipped registration.
    from app.db.session import engine as _engine
    await _engine.dispose()
    # Same recycle for the shard pools the data-plane migrations just opened.
    # They are rebuilt lazily on first use, so this costs one reconnect per
    # shard at boot and keeps the codec argument above true on every server.
    await dispose_engines()
    await _ensure_default_shard_registered()
    embedded_runtime_id = await _ensure_default_runtime()
    await start_scheduler()
    await start_queue_worker(runtime_id=embedded_runtime_id)
    await start_blob_sweeper()
    await start_share_sync()
    yield
    stop_scheduler()
    await stop_queue_worker()
    await stop_blob_sweeper()
    await stop_share_sync()
    await dispose_engines()


app = FastAPI(title=settings.APP_NAME, version="0.1.0", lifespan=lifespan)

app.add_exception_handler(PikeException, pike_exception_handler)
# Catch-all for genuine bugs so the client sees the real reason, not a bare
# "Internal Server Error". (PikeException above is more specific and still wins.)
app.add_exception_handler(Exception, unhandled_exception_handler)

# Innermost: uncaught exceptions become JSON 500s *inside* CORS, so the browser
# can read them (otherwise a server error looks like "offline" to the app).
app.add_middleware(CatchUnhandledMiddleware)

# CORS — must be added before other middleware so preflight OPTIONS requests
# are handled before auth/logging middleware can reject them.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.FRONTEND_URL],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(LoggingMiddleware)
app.add_middleware(AuditContextMiddleware)

app.include_router(api_router, prefix="/api/v1")


@app.get("/health")
async def health():
    return {"status": "ok"}
