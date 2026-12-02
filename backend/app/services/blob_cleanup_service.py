"""Durable Azure blob deletion — outbox enqueue + background sweeper.

Blob deletes must not run inline: they'd execute inside a still-uncommitted DB
transaction (get_db commits after the handler), so a rollback restores
attachment rows whose bytes are already gone, and an Azure failure silently
orphans the blob. Instead, every path that removes an attachments row enqueues
a blob_deletion_queue row in the SAME transaction; the sweeper deletes the
blob after commit and retries with backoff.

Storage config is snapshotted at enqueue time (ciphertext verbatim — never
decrypted into the queue) because the per-app azure_blob integration row dies
with the app on app delete: resolving lazily would fall back to the platform
container and "successfully" delete nothing. Platform-configured blobs resolve
from settings at sweep time so platform credential rotation keeps working.

This module imports no other services (attachment/record/table/app services
all import it), only models + core helpers.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.encryption import decrypt_secret
from app.core.logger import get_logger
from app.models.app_integration import AZURE_BLOB, AppIntegration
from app.models.attachment import Attachment
from app.models.blob_deletion import BlobDeletionJob
from app.services.storage.azure_blob import AzureBlobBackend
from app.services.storage.base import StorageBackend

logger = get_logger(__name__)

POLL_INTERVAL = 15          # blob GC is not latency-critical
BATCH_SIZE = 20
MAX_ATTEMPTS = 8
BACKOFF = (60, 300, 1800, 7200, 43200)  # 1m, 5m, 30m, 2h, 12h; last repeats
# A claim bumps next_attempt_at by this lease; a crash mid-delete simply lets
# the row come due again — no 'running' state or startup recovery needed.
CLAIM_LEASE_SECONDS = 600

_sweeper_task: asyncio.Task | None = None


@dataclass
class StorageSnapshot:
    source: str  # 'integration' | 'platform'
    encrypted_connection_string: str | None = None
    container: str | None = None


async def snapshot_storage_config(db: AsyncSession, app_id: str) -> StorageSnapshot:
    """Freeze how this app's blobs must be deleted, mirroring the resolution
    order of get_storage_backend: usable per-app integration first (row exists,
    container set, ciphertext decrypts), else the platform fallback."""
    row = (await db.execute(
        select(AppIntegration).where(
            AppIntegration.app_id == app_id,
            AppIntegration.integration_type == AZURE_BLOB,
        )
    )).scalar_one_or_none()
    if row:
        container = (row.metadata_json or {}).get("container")
        if container:
            try:
                decrypt_secret(row.encrypted_value)  # validate only; store ciphertext
            except ValueError:
                logger.warning("blob_cleanup: undecryptable azure_blob key, using platform", app_id=app_id)
            else:
                return StorageSnapshot(
                    source="integration",
                    encrypted_connection_string=row.encrypted_value,
                    container=container,
                )
    return StorageSnapshot(source="platform")


async def enqueue_blob_deletion(
    db: AsyncSession,
    *,
    app_id: str,
    blob_key: str,
    snapshot: StorageSnapshot | None = None,
    control_db: AsyncSession | None = None,
) -> None:
    """Queue a blob for deletion, atomically with the caller's transaction.
    Always enqueues — even if no backend is configured right now (one may exist
    at sweep time; unresolvable rows dead-letter visibly instead of orphaning).

    `db` is where `blob_deletion_queue` lives (the app's shard); `control_db`
    supplies `app_integrations` when a snapshot has to be taken here. Defaults
    to `db`, which is correct in a single-database deployment."""
    if snapshot is None:
        snapshot = await snapshot_storage_config(control_db or db, app_id)
    db.add(BlobDeletionJob(
        app_id=app_id,
        blob_key=blob_key,
        backend_source=snapshot.source,
        encrypted_connection_string=snapshot.encrypted_connection_string,
        container=snapshot.container,
    ))
    await db.flush()


async def _delete_attachment_rows(
    db: AsyncSession, rows: list[Attachment], *, control_db: AsyncSession | None = None
) -> int:
    # Blobs live in the STORING app's container (shared tables: row.app_id can
    # differ from the caller's app), so snapshot per storing app.
    #
    # `db` holds `attachments` + `blob_deletion_queue` (data plane);
    # `control_db` holds `app_integrations`, which the snapshot reads. They are
    # the same session in a single-database deployment, which is why
    # `control_db` defaults to `db` and no caller is forced to care.
    control_db = control_db or db
    snapshots: dict[str, StorageSnapshot] = {}
    for row in rows:
        snap = snapshots.get(row.app_id)
        if snap is None:
            snap = snapshots[row.app_id] = await snapshot_storage_config(control_db, row.app_id)
        await enqueue_blob_deletion(db, app_id=row.app_id, blob_key=row.blob_key, snapshot=snap)
        await db.delete(row)
    await db.flush()
    return len(rows)


async def delete_record_attachments(
    db: AsyncSession, table_id: str, record_id: str, *, control_db: AsyncSession | None = None
) -> int:
    """Remove attachment rows stamped to a record and enqueue their blobs.
    Call before/with the physical-row DELETE so everything commits together —
    which means `db` must be the session holding that physical table."""
    rows = list((await db.execute(
        select(Attachment).where(
            Attachment.table_id == table_id, Attachment.record_id == record_id
        )
    )).scalars().all())
    return await _delete_attachment_rows(db, rows, control_db=control_db)


async def delete_table_attachments(
    db: AsyncSession, table_id: str, *, control_db: AsyncSession | None = None
) -> int:
    """Remove all attachment rows stamped to a table (record_id is only ever
    stamped together with table_id, so this covers record-linked rows too)."""
    rows = list((await db.execute(
        select(Attachment).where(Attachment.table_id == table_id)
    )).scalars().all())
    return await _delete_attachment_rows(db, rows, control_db=control_db)


async def enqueue_app_blob_deletions(
    db: AsyncSession, app_id: str, *, control_db: AsyncSession | None = None
) -> int:
    """Queue every blob stored under an app. Call BEFORE deleting the app row:
    the snapshot needs the app's integration row (also cascade-deleted), while
    the attachment rows themselves are removed by the DataPlaneSweeper.

    `db` is the app's shard (`attachments` + `blob_deletion_queue` live there);
    `control_db` supplies `app_integrations` for the snapshot."""
    snap = await snapshot_storage_config(control_db or db, app_id)
    result = await db.execute(
        text(
            "INSERT INTO blob_deletion_queue "
            "  (id, app_id, blob_key, backend_source, encrypted_connection_string, "
            "   container, status, attempts, next_attempt_at, created_at) "
            "SELECT gen_random_uuid()::text, a.app_id, a.blob_key, :src, :conn, "
            "       :cont, 'pending', 0, NOW(), NOW() "
            "FROM attachments a WHERE a.app_id = :app_id"
        ),
        {
            "src": snap.source,
            "conn": snap.encrypted_connection_string,
            "cont": snap.container,
            "app_id": app_id,
        },
    )
    return result.rowcount or 0


def build_backend(
    source: str, encrypted_connection_string: str | None, container: str | None
) -> StorageBackend | None:
    """Construct the backend a queue row should be deleted through. The single
    seam tests patch to point sweeps at a fake store."""
    if source == "integration" and encrypted_connection_string and container:
        return AzureBlobBackend(decrypt_secret(encrypted_connection_string), container)
    if settings.PLATFORM_AZURE_STORAGE_CONNECTION_STRING and settings.PLATFORM_AZURE_STORAGE_CONTAINER:
        return AzureBlobBackend(
            settings.PLATFORM_AZURE_STORAGE_CONNECTION_STRING,
            settings.PLATFORM_AZURE_STORAGE_CONTAINER,
        )
    return None


async def sweep_blob_deletions(db: AsyncSession, *, limit: int = BATCH_SIZE) -> int:
    """One sweep pass: claim due rows, delete their blobs, reschedule failures.
    Commits internally (the claim lease must be durable). Returns the number of
    blobs successfully deleted. Tests call this directly instead of the loop."""
    claimed = (await db.execute(
        text(
            "WITH claimed AS ("
            "    SELECT id FROM blob_deletion_queue"
            "     WHERE status = 'pending' AND next_attempt_at <= NOW()"
            "     ORDER BY next_attempt_at"
            "     LIMIT :lim"
            "     FOR UPDATE SKIP LOCKED"
            ") "
            "UPDATE blob_deletion_queue q"
            "   SET attempts = q.attempts + 1,"
            "       next_attempt_at = NOW() + (:lease * INTERVAL '1 second')"
            "  FROM claimed WHERE q.id = claimed.id "
            "RETURNING q.id, q.app_id, q.blob_key, q.backend_source,"
            "          q.encrypted_connection_string, q.container, q.attempts"
        ),
        {"lim": limit, "lease": CLAIM_LEASE_SECONDS},
    )).fetchall()
    await db.commit()

    deleted = 0
    for row in claimed:
        try:
            backend = build_backend(row.backend_source, row.encrypted_connection_string, row.container)
            if backend is None:
                raise RuntimeError("no storage backend resolvable for this row")
            await backend.delete(row.blob_key)  # idempotent on already-missing blobs
        except Exception as exc:  # noqa: BLE001 — any failure just reschedules the row
            terminal = row.attempts >= MAX_ATTEMPTS
            if terminal:
                logger.error(
                    "blob_cleanup: giving up (dead-letter)",
                    id=row.id, app_id=row.app_id, blob_key=row.blob_key,
                    attempts=row.attempts, error=str(exc),
                )
            delay = BACKOFF[min(row.attempts - 1, len(BACKOFF) - 1)]
            await db.execute(
                text(
                    "UPDATE blob_deletion_queue"
                    "   SET status = :status, last_error = :err,"
                    "       next_attempt_at = :next_at"
                    " WHERE id = :id"
                ),
                {
                    "status": "failed" if terminal else "pending",
                    "err": str(exc)[:2000],
                    "next_at": datetime.utcnow() + timedelta(seconds=delay),
                    "id": row.id,
                },
            )
        else:
            await db.execute(
                text("DELETE FROM blob_deletion_queue WHERE id = :id"), {"id": row.id}
            )
            deleted += 1
    await db.commit()
    if claimed:
        logger.info("blob_cleanup: sweep", claimed=len(claimed), deleted=deleted)
    return deleted


async def _poll_loop() -> None:
    """Sweep every shard's outbox, one shard per pass.

    `blob_deletion_queue` is data-plane, so there is one queue per shard and no
    single session can see them all. Shard count is small and bounded by
    configuration, so a serial loop is sufficient — and a shard that is down
    must not stop the others, hence the per-shard try.
    """
    from app.core.config import settings
    from app.db.routing import sessionmaker_for_shard

    logger.info("blob_cleanup: sweeper started")
    while True:
        for shard_id in sorted(settings.shard_dsns):
            try:
                async with sessionmaker_for_shard(shard_id)() as db:
                    await sweep_blob_deletions(db)
            except asyncio.CancelledError:
                logger.info("blob_cleanup: sweeper stopped")
                return
            except Exception as exc:  # noqa: BLE001 — keep the loop alive
                logger.error("blob_cleanup: sweep error", shard=shard_id, error=str(exc))
        try:
            await asyncio.sleep(POLL_INTERVAL)
        except asyncio.CancelledError:
            break
    logger.info("blob_cleanup: sweeper stopped")


async def start() -> None:
    global _sweeper_task
    _sweeper_task = asyncio.create_task(_poll_loop())


async def stop() -> None:
    global _sweeper_task
    if _sweeper_task and not _sweeper_task.done():
        _sweeper_task.cancel()
        try:
            await _sweeper_task
        except asyncio.CancelledError:
            # Expected after cancel(); suppress to allow graceful shutdown.
            pass
        _sweeper_task = None
