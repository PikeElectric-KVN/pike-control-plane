"""blob_cleanup_service internals: the enqueue-time storage snapshot, the
sweep-time backend construction, and the sweeper's backoff → dead-letter arc.

The snapshot/sweep pair is what makes app deletion safe: the per-app
azure_blob integration row is cascade-deleted with the app, so the queue row
must carry everything the sweeper needs (ciphertext + container) up front.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.encryption import encrypt_secret
from app.models.app import App
from app.models.app_integration import AZURE_BLOB, AppIntegration
from app.models.blob_deletion import BlobDeletionJob
from app.models.org import Org
from app.services import blob_cleanup_service as bcs
from app.services.storage.azure_blob import AzureBlobBackend

from ..planes import data_for_app

CONN = "DefaultEndpointsProtocol=https;AccountName=acc;AccountKey=a2V5;EndpointSuffix=core.windows.net"


async def _make_app(db: AsyncSession) -> str:
    org = Org(id=str(uuid.uuid4()), name="BlobCleanup Org", slug=f"blob-org-{uuid.uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    app_row = App(id=str(uuid.uuid4()), org_id=org.id, name="BlobCleanup App", status="draft")
    db.add(app_row)
    await db.flush()
    return app_row.id


def _integration_row(app_id: str, *, encrypted_value: str, container: str | None) -> AppIntegration:
    return AppIntegration(
        id=str(uuid.uuid4()), app_id=app_id, integration_type=AZURE_BLOB,
        encrypted_value=encrypted_value,
        metadata_json={"container": container} if container else {},
    )


def _job(app_id: str, *, attempts: int = 0) -> BlobDeletionJob:
    return BlobDeletionJob(
        app_id=app_id, blob_key=f"apps/{app_id}/{uuid.uuid4().hex}/f.txt",
        backend_source="platform", attempts=attempts,
        # explicitly in the past — Python utcnow vs DB NOW() may skew by a hair
        next_attempt_at=datetime.utcnow() - timedelta(seconds=60),
    )


@pytest.mark.asyncio
class TestSnapshotStorageConfig:
    async def test_no_integration_row_is_platform(self, db_session):
        app_id = await _make_app(db_session)
        snap = await bcs.snapshot_storage_config(db_session, app_id)
        assert snap.source == "platform"
        assert snap.encrypted_connection_string is None and snap.container is None

    async def test_usable_integration_snapshots_ciphertext_verbatim(self, db_session):
        app_id = await _make_app(db_session)
        ciphertext = encrypt_secret(CONN)
        db_session.add(_integration_row(app_id, encrypted_value=ciphertext, container="c1"))
        await db_session.flush()

        snap = await bcs.snapshot_storage_config(db_session, app_id)
        assert snap.source == "integration"
        assert snap.encrypted_connection_string == ciphertext  # never decrypt-and-re-encrypt
        assert snap.container == "c1"

    async def test_missing_container_falls_through_to_platform(self, db_session):
        app_id = await _make_app(db_session)
        db_session.add(_integration_row(app_id, encrypted_value=encrypt_secret(CONN), container=None))
        await db_session.flush()
        assert (await bcs.snapshot_storage_config(db_session, app_id)).source == "platform"

    async def test_undecryptable_key_falls_through_to_platform(self, db_session):
        # Mirrors get_storage_backend: a key that no longer decrypts (rotated
        # SECRET_KEY) must not be snapshotted — it would dead-letter every row.
        app_id = await _make_app(db_session)
        db_session.add(_integration_row(app_id, encrypted_value="not-fernet", container="c1"))
        await db_session.flush()
        assert (await bcs.snapshot_storage_config(db_session, app_id)).source == "platform"


class TestBuildBackend:
    def test_integration_snapshot_decrypts_and_builds(self):
        backend = bcs.build_backend("integration", encrypt_secret(CONN), "c1")
        assert isinstance(backend, AzureBlobBackend)
        assert backend._conn == CONN
        assert backend._container == "c1"

    def test_platform_source_resolves_settings_at_sweep_time(self):
        with patch.object(settings, "PLATFORM_AZURE_STORAGE_CONNECTION_STRING", CONN), \
             patch.object(settings, "PLATFORM_AZURE_STORAGE_CONTAINER", "platform-c"):
            backend = bcs.build_backend("platform", None, None)
        assert isinstance(backend, AzureBlobBackend)
        assert backend._container == "platform-c"

    def test_nothing_configured_is_none(self):
        with patch.object(settings, "PLATFORM_AZURE_STORAGE_CONNECTION_STRING", ""), \
             patch.object(settings, "PLATFORM_AZURE_STORAGE_CONTAINER", ""):
            assert bcs.build_backend("platform", None, None) is None


@pytest.mark.asyncio
class TestSweep:
    async def _queue(self, db, app_id):
        """The session holding this app's outbox.

        `blob_deletion_queue` is Tier A, and `sweep_blob_deletions` runs raw
        `text()` on whatever session it is handed — it does not self-route, the
        way `_poll_loop` gives it one shard session per pass. So the job is
        seeded, swept and read back through the same shard session here.
        """
        return await data_for_app(db, app_id)

    async def _fetch(self, db, app_id, job_id):
        return (await (await self._queue(db, app_id)).execute(
            text("SELECT * FROM blob_deletion_queue WHERE id = :i"), {"i": job_id}
        )).one_or_none()

    async def _clean_queue(self):
        # The sweeper claims ANY due row — earlier integration tests in the
        # shared pike_test DB leave unswept rows behind, so start from zero.
        # One pass per shard, because there is one outbox per shard and no
        # session sees more than its own.
        from app.db.routing import sessionmaker_for_shard

        for shard_id in sorted(settings.shard_dsns):
            async with sessionmaker_for_shard(shard_id)() as session:
                await session.execute(text("DELETE FROM blob_deletion_queue"))
                await session.commit()

    async def test_success_deletes_blob_and_row(self, db_session):
        await self._clean_queue()
        app_id = await _make_app(db_session)
        job = _job(app_id)
        queue = await self._queue(db_session, app_id)
        queue.add(job)
        await queue.flush()
        deleted_keys = []

        class Fake:
            async def delete(self, key):
                deleted_keys.append(key)

        with patch.object(bcs, "build_backend", lambda *a, **k: Fake()):
            assert await bcs.sweep_blob_deletions(queue) == 1
        assert deleted_keys == [job.blob_key]
        assert await self._fetch(db_session, app_id, job.id) is None

    async def test_failure_backs_off_and_records_error(self, db_session):
        await self._clean_queue()
        app_id = await _make_app(db_session)
        job = _job(app_id)
        queue = await self._queue(db_session, app_id)
        queue.add(job)
        await queue.flush()

        with patch.object(bcs, "build_backend", lambda *a, **k: None):
            assert await bcs.sweep_blob_deletions(queue) == 0

        row = await self._fetch(db_session, app_id, job.id)
        assert row.status == "pending"
        assert row.attempts == 1
        assert "no storage backend" in row.last_error
        # first retry follows BACKOFF[0] = 60s
        eta = row.next_attempt_at - datetime.utcnow()
        assert timedelta(seconds=30) < eta < timedelta(seconds=120)

    async def test_max_attempts_dead_letters_and_stays_unclaimed(self, db_session):
        await self._clean_queue()
        app_id = await _make_app(db_session)
        job = _job(app_id, attempts=bcs.MAX_ATTEMPTS - 1)
        queue = await self._queue(db_session, app_id)
        queue.add(job)
        await queue.flush()

        with patch.object(bcs, "build_backend", lambda *a, **k: None):
            assert await bcs.sweep_blob_deletions(queue) == 0
        row = await self._fetch(db_session, app_id, job.id)
        assert row.status == "failed"  # kept as the only pointer to the orphan
        assert row.attempts == bcs.MAX_ATTEMPTS

        def boom(*a, **k):
            raise AssertionError("failed rows must never be claimed again")

        with patch.object(bcs, "build_backend", boom):
            assert await bcs.sweep_blob_deletions(queue) == 0
        assert (await self._fetch(db_session, app_id, job.id)).attempts == bcs.MAX_ATTEMPTS
