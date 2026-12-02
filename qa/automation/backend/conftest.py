"""Backend-test fixtures for qa/automation/backend.

Carries forward the fixtures from the now-retired backend/tests/conftest.py:
  • test_engine + TestSessionLocal — Postgres async engine
  • create_tables — once-per-session schema bootstrap (using Base.metadata)
  • db_session — per-test rollback-only session for unit tests
  • test_client — AsyncClient bound to the FastAPI ASGI app
  • test_user — registered + logged-in regular user with auth headers
  • super_admin_client — SUPER_ADMIN_EMAILS-matched user with auth headers
"""
from __future__ import annotations


import pytest
import pytest_asyncio
from unittest.mock import patch, AsyncMock
from httpx import AsyncClient, ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

settings.SUPER_ADMIN_EMAILS = "superadmin@test.com"
settings.AZURE_KEYVAULT_URL = ""

from app.db.base import Base
from app.api.deps import get_db
from app.main import app


# The create_tables teardown below runs DROP SCHEMA public CASCADE against this
# URL. The pike_test redirect in qa/pyproject.toml only applies when pytest is
# invoked with that config and DATABASE_URL isn't already set in the shell —
# otherwise settings falls back to backend/.env and the DEV database gets wiped.
_db_name = settings.DATABASE_URL.rsplit("/", 1)[-1]
if not _db_name.endswith("_test"):
    raise RuntimeError(
        f"Refusing to run backend QA tests against database '{_db_name}': the "
        "session teardown drops the entire public schema. Run via qa/run.ps1 or "
        "from qa/ so DATABASE_URL points at pike_test."
    )

test_engine = create_async_engine(settings.DATABASE_URL, echo=False, poolclass=NullPool)
TestSessionLocal = async_sessionmaker(
    bind=test_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


# Point the app's *global* session factory at the NullPool test engine. Some
# code paths open their own session via `from app.db.session import
# AsyncSessionLocal` at call time — notably workflow Tool/Python steps
# (`run_tool_code` → `_fetch_app_secrets`, `query_table`). The app's default
# engine is a *pooled* engine with `pool_pre_ping=True`; under pytest-asyncio
# each test gets its own event loop, so a connection pooled by one test and
# pre-pinged on checkout by the next crashes with
# `RuntimeError: Event loop is closed` (asyncpg on Windows). Rebinding to the
# NullPool test engine means every checkout is a fresh connection bound to the
# current loop, eliminating cross-test event-loop reuse.
import app.db.session as _app_session  # noqa: E402

_app_session.engine = test_engine
_app_session.AsyncSessionLocal = TestSessionLocal

# `app.db.routing` aliases the control engine at import time
# (`from app.db.session import engine as control_engine`), so rebinding
# `_app_session.engine` above does not reach it. Left alone, `engine_for_shard`
# hands the *pooled* engine back for the control shard — which is what the DDL
# statics run on — and it then fails across event loops exactly as described
# above. It is also the identity `sessionmaker_for_shard` and `dispose_engines`
# compare against, so it has to be the same object they see everywhere else.
import app.db.routing as _routing  # noqa: E402

_routing.control_engine = test_engine


async def override_get_db():
    """Mirror `app.api.deps.get_db`, including the data-plane half.

    The only difference from the real dependency is the session factory. The
    commit/rollback/close of the data sessions hung off `Session.info` is NOT a
    detail to skip: without it a test whose org lives on a real shard has its
    record writes silently rolled back, and leaks the shard connection —
    `idle in transaction`, holding locks on the org schema until the process
    exits.
    """
    from app.db.routing import (
        close_data_sessions,
        commit_data_sessions,
        rollback_data_sessions,
    )

    async with TestSessionLocal() as session:
        try:
            yield session
            await commit_data_sessions(session)
            await session.commit()
            from app.services.data_plane_sweeper import run_pending_sweeps
            await run_pending_sweeps(session)
        except Exception:
            await rollback_data_sessions(session)
            await session.rollback()
            raise
        finally:
            await close_data_sessions(session)
            await session.close()


def _assert_disposable_database() -> None:
    """Refuse to run anywhere the wipe below would be a disaster.

    This tier does not roll back — it commits real DDL and then destroys every
    schema in the database, on both sides of the run. That is only ever
    acceptable against a database kept for exactly this purpose, so the name is
    checked rather than assumed. `qa/pyproject.toml` points DATABASE_URL at
    `pike_test`; anything else has to opt in by name through
    QA_DISPOSABLE_DATABASES, which makes pointing this suite at a dev or shared
    database a deliberate act instead of a forgotten environment variable.
    """
    import os

    from sqlalchemy.engine import make_url

    name = make_url(settings.DATABASE_URL).database or "<none>"
    allowed = {"pike_test"} | {
        n.strip() for n in os.getenv("QA_DISPOSABLE_DATABASES", "").split(",") if n.strip()
    }
    if name not in allowed:
        pytest.exit(
            f"Refusing to run: DATABASE_URL points at {name!r}, and this suite "
            f"drops every schema in the database it runs against. Expected one "
            f"of {sorted(allowed)}; set QA_DISPOSABLE_DATABASES to add one.",
            returncode=4,
        )


async def _drop_all_schemas() -> None:
    """Return the database to "nothing but an empty public schema".

    `DROP SCHEMA public CASCADE` is not enough. Every app this suite creates
    gets its own Postgres schema (`org_<slug>_<id>`), and those live *beside*
    public — so dropping public alone leaks one schema per app, forever. Across
    a few full runs that reached 5000+ schemas in `pike_test`, which slows every
    DDL statement in the suite down and is nobody's idea of a clean checkout.

    Done in batches with a transaction each: a single statement list covering
    thousands of schemas holds thousands of locks at once, and if it fails
    halfway nothing at all is reclaimed.
    """
    async with test_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT nspname FROM pg_namespace "
                "WHERE nspname <> 'information_schema' AND nspname NOT LIKE 'pg\\_%'"
            )
        )
        names = [r[0] for r in rows]

    for i in range(0, len(names), 100):
        async with test_engine.begin() as conn:
            for name in names[i : i + 100]:
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{name}" CASCADE'))

    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS public"))


@pytest_asyncio.fixture(scope="session", autouse=True)
async def create_tables():
    _assert_disposable_database()
    # Establish the clean state, don't assume it. The teardown below leaves the
    # database empty, but the suite is not the only thing that writes to
    # `pike_test` — the e2e and performance phases run a real server against it,
    # and they register `superadmin@test.com` with their own password. Starting
    # on top of that, every `admin` fixture gets 409 from register and then 401
    # from login, and the whole tier collapses into thousands of setup errors
    # whose message ("Invalid email or password") says nothing about the cause.
    await _drop_all_schemas()
    async with test_engine.begin() as conn:
        # The KB tables (kb_chunks.embedding VECTOR(1536)) require pgvector, and
        # the reset above drops the public schema (taking the extension with
        # it), so re-create it here before building the schema. Idempotent.
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    await _seed_shard_registry()
    await _bootstrap_non_control_shards()
    await _drop_control_tier_a()
    await _drop_control_tier_b()
    yield
    # Drop the schemas rather than Base.metadata.drop_all — the latter leaves
    # alembic_version behind (it's not an ORM model), which makes subsequent
    # `alembic upgrade head` runs a no-op and leaves later QA phases (E2E,
    # manual uvicorn) hitting an empty schema.
    await _teardown_non_control_shards()
    await _drop_all_schemas()


# ── Shard bootstrap ───────────────────────────────────────────────────────────
#
# `Base.metadata.create_all` builds the control schema but seeds no data, so the
# `shards` registry comes up empty — and `orgs.shard_id` has a foreign key into
# it. Migration 194 is what seeds it in a real deployment; this is its
# equivalent for a create_all database.
#
# To run the suite against a REAL second database rather than resolving every
# org back to the control DB, point both of these at it:
#
#     DB_SHARD_DSNS=shard1=postgresql+asyncpg://…/pike_qa_shard1
#     DEFAULT_SHARD_ID=shard1
#
# DEFAULT_SHARD_ID is the lever that matters. Most tests build `Org(...)`
# directly instead of going through `OrgRepository`, so `shard_id` is NULL and
# placement never runs; `shard_for_org` resolves NULL to DEFAULT_SHARD_ID, so
# that is the only setting that moves every org regardless of how it was made.


def _non_control_shards() -> list[str]:
    from app.db.routing import is_control_shard

    return [s for s in sorted(settings.shard_dsns) if not is_control_shard(s)]


async def _seed_shard_registry() -> None:
    async with test_engine.begin() as conn:
        for shard_id in sorted(settings.shard_dsns):
            await conn.execute(
                text(
                    "INSERT INTO shards (id, label, is_accepting_new_orgs, created_at, updated_at) "
                    "VALUES (:id, :id, true, now(), now()) ON CONFLICT (id) DO NOTHING"
                ),
                {"id": shard_id},
            )


def _bind_nullpool_shard_engines() -> None:
    """Pre-seed the routing engine cache with NullPool engines.

    Same reason the control engine is rebound above: `engine_for_shard` builds a
    *pooled* engine, and a connection it pools during one test's event loop
    blows up in the next as "attached to a different loop". Seeding the cache
    rather than patching the function keeps every other path — including
    `dispose_engines` and the `is_control_shard` branch — exactly as it is in
    production.
    """
    from sqlalchemy.pool import NullPool
    from app.db import routing
    from app.db.session import make_engine

    for shard_id in _non_control_shards():
        routing._engines[shard_id] = make_engine(
            settings.shard_dsns[shard_id], pool_size=0, max_overflow=0, poolclass=NullPool
        )


async def _bootstrap_non_control_shards() -> None:
    """Bring every real (non-control) shard to the data-plane head.

    Calls the app's own `_run_data_plane_migrations` rather than reimplementing
    it: if the two ever disagree about what a shard's schema is, the tests
    should fail on the app's version, not on the copy.
    """
    if not _non_control_shards():
        return
    _bind_nullpool_shard_engines()
    from app.main import _run_data_plane_migrations

    await _run_data_plane_migrations()


async def _drop_control_tier_a() -> None:
    """Reproduce migration 196: no Tier A tables in the CONTROL database.

    `Base.metadata.create_all` builds every ORM table, so without this the
    control database keeps its own `audit_events` / `attachments` / … next to
    the shard's. A statement that SHOULD have gone to the shard then lands on
    the control copy, reads an empty-but-valid table, and returns no rows. It
    raises nothing. The test passes. That is the exact bug the split is meant
    to make impossible, and it is the one shard-mode runs are for.

    Dropped only when a real shard is configured. In single-database mode these
    tables ARE the data plane — see alembic/versions/196_drop_control_tier_a.py,
    which is gated for the same reason.

    That migration is where the drop itself lives, and this calls into it
    rather than repeating the table list: a harness that decided for itself
    what "Tier A" means would stop testing the split the moment the two
    disagreed, and would do it silently.
    """
    if not _non_control_shards():
        return
    drop = _load_migration("196_drop_control_tier_a.py").drop_control_tier_a
    async with test_engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: drop(sync_conn))


async def _drop_control_tier_b() -> None:
    """Reproduce migration 197: no Tier B tables in the CONTROL database.

    Everything in `_drop_control_tier_a`'s docstring applies here, with a
    sharper edge: a control-side `workflow_runs` or `kb_chunks` does not just
    answer "no rows" — it answers "this workflow has never run" and "this
    knowledge base matched nothing", which read as ordinary empty states rather
    than as failures.

    Runs after the Tier A drop, though the order does not matter: the one FK
    between the tiers (`kb_documents.source_attachment_id` -> `attachments.id`)
    is dropped by whichever end goes first.
    """
    if not _non_control_shards():
        return
    drop = _load_migration("197_drop_control_tier_b.py").drop_control_tier_b
    async with test_engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: drop(sync_conn))


def _load_migration(filename: str):
    """Import an Alembic revision file by path.

    Revision files are named for their revision, so the module name starts with
    a digit and is not a legal identifier — `import` cannot reach it, and the
    versions directory is not a package. Alembic itself loads these by path for
    the same reason.
    """
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[3]
        / "backend" / "alembic" / "versions" / filename
    )
    spec = importlib.util.spec_from_file_location(f"_migration_{filename[:3]}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _teardown_non_control_shards() -> None:
    from app.db.routing import engine_for_shard

    for shard_id in _non_control_shards():
        engine = engine_for_shard(shard_id)
        async with engine.begin() as conn:
            # Also takes the org_* schemas the tests provisioned at runtime;
            # they are outside `public`, so drop them by name first.
            rows = (await conn.execute(text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name LIKE 'org\\_%'"
            ))).scalars().all()
            for schema in rows:
                await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))


@pytest_asyncio.fixture
async def db_session():
    """Rollback-only control session — and the data sessions hung off it.

    A test that drives the service layer directly still routes its record work
    to the org's shard through `Session.info`. Rolling back only the control
    half leaves those shard connections open and `idle in transaction`, holding
    locks on the org schema that the next test's teardown then blocks on.
    """
    from app.db.routing import close_data_sessions, rollback_data_sessions

    async with TestSessionLocal() as session:
        try:
            yield session
        finally:
            await rollback_data_sessions(session)
            await session.rollback()
            await close_data_sessions(session)
            await session.close()


class FakeStorageBackend:
    """In-memory stand-in for AzureBlobBackend, shared by storage tests."""

    def __init__(self):
        self.blobs: dict[str, tuple[bytes, str]] = {}

    async def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.blobs[key] = (data, content_type)

    async def download(self, key: str) -> bytes:
        return self.blobs[key][0]

    def signed_url(self, key: str, *args, **kwargs):
        return None  # no SAS → the service falls back to the proxy URL

    async def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


@pytest.fixture
def fake_storage():
    """One fake blob store patched over every seam: the upload/serve paths
    resolve it via get_storage_backend (both import sites), and the deletion
    sweeper builds it from outbox rows via blob_cleanup_service.build_backend."""
    fake = FakeStorageBackend()
    with patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=fake)), \
         patch("app.services.attachment_service.get_storage_backend", new=AsyncMock(return_value=fake)), \
         patch("app.services.blob_cleanup_service.build_backend", new=lambda *a, **k: fake):
        yield fake


@pytest.fixture
def sweep_blobs():
    """Run one sweeper pass. Blob deletion is deferred to the
    blob_deletion_queue outbox and swept post-commit — the poll loop never runs
    under ASGITransport (no lifespan), so tests trigger a pass explicitly."""
    from app.services.blob_cleanup_service import sweep_blob_deletions

    async def _sweep() -> int:
        # One pass per SHARD, mirroring `blob_cleanup_service._poll_loop`.
        # `sweep_blob_deletions` runs its `SKIP LOCKED` claim as raw `text()`
        # on whatever session it is handed — it does not self-route — so it
        # must be given a shard session. Handing it a control session used to
        # "work" only because the control database still had its own copy of
        # `blob_deletion_queue`; post-196 it raises `UndefinedTable`, which is
        # the split doing its job.
        from app.db.routing import sessionmaker_for_shard

        total = 0
        for shard_id in sorted(settings.shard_dsns):
            async with sessionmaker_for_shard(shard_id)() as session:
                total += await sweep_blob_deletions(session)
        return total

    return _sweep


@pytest_asyncio.fixture
async def test_client():
    app.dependency_overrides[get_db] = override_get_db
    with patch("app.core.vault.load_secrets", new=AsyncMock(return_value=None)), \
         patch("app.workflow.scheduler.start", new=AsyncMock(return_value=None)), \
         patch("app.workflow.scheduler.stop", return_value=None):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def test_user(test_client: AsyncClient):
    response = await test_client.post(
        "/api/v1/auth/register",
        json={
            "email": "testuser@example.com",
            "password": "testpassword123",
            "full_name": "Test User",
        },
    )
    assert response.status_code in (201, 409)

    login_response = await test_client.post(
        "/api/v1/auth/login",
        json={
            "email": "testuser@example.com",
            "password": "testpassword123",
        },
    )
    assert login_response.status_code == 200
    token = login_response.json()["access_token"]

    return {
        "headers": {"Authorization": f"Bearer {token}"},
        "user": response.json() if response.status_code == 201 else {"email": "testuser@example.com"},
    }


@pytest_asyncio.fixture
async def super_admin_client(test_client: AsyncClient):
    await test_client.post(
        "/api/v1/auth/register",
        json={"email": "superadmin@test.com", "password": "Admin1234!", "full_name": "Super Admin"},
    )
    r = await test_client.post(
        "/api/v1/auth/login",
        json={"email": "superadmin@test.com", "password": "Admin1234!"},
    )
    assert r.status_code == 200
    token = r.json()["access_token"]
    return test_client, {"Authorization": f"Bearer {token}"}
