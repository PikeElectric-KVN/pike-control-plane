"""Workflow queue worker.

Polls the workflow_queue table and executes jobs in the background.
Uses UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP LOCKED) so multiple
scaled instances never double-process the same job.

When RUNTIME_ID is set in env/settings, the worker claims only jobs whose
runtime_id matches (jobs assigned to the embedded runtime).  When unset it
also claims legacy NULL-runtime_id jobs for backward compatibility.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta

from sqlalchemy import text

from app.core.logger import get_logger
from app.db.session import AsyncSessionLocal

logger = get_logger(__name__)

POLL_INTERVAL = 2           # seconds between polls
BATCH_SIZE = 10             # jobs claimed per cycle
MAX_ATTEMPTS = 3
RETRY_DELAYS = (30, 120, 300)   # seconds before retry 1, 2, 3
CLEANUP_AFTER_DAYS = 7
_CLEANUP_EVERY = 300        # run cleanup every N poll cycles (~10 min)

_worker_task: asyncio.Task | None = None
_poll_count = 0
_runtime_id: str | None = None  # set by start() from the embedded runtime record


async def _claim_batch(db) -> list[dict]:
    """Atomically claim up to BATCH_SIZE pending jobs and mark them 'running'.

    Claims jobs where:
      - runtime_id matches the embedded runtime's ID, OR
      - runtime_id IS NULL (legacy / unassigned jobs)
    """
    if _runtime_id:
        sql = """
            WITH claimed AS (
                SELECT id FROM workflow_queue
                 WHERE status = 'pending'
                   AND (runtime_id = :rid OR runtime_id IS NULL)
                   AND (run_after IS NULL OR run_after <= NOW())
                 ORDER BY created_at
                 LIMIT :lim
                 FOR UPDATE SKIP LOCKED
            )
            UPDATE workflow_queue q
               SET status     = 'running',
                   started_at = NOW(),
                   attempt    = attempt + 1,
                   runtime_id = :rid
              FROM claimed
             WHERE q.id = claimed.id
         RETURNING q.id, q.workflow_id, q.trigger_id, q.table_id, q.trigger_type, q.record, q.before_record, q.attempt
        """
        params = {"lim": BATCH_SIZE, "rid": _runtime_id}
    else:
        sql = """
            WITH claimed AS (
                SELECT id FROM workflow_queue
                 WHERE status = 'pending'
                   AND (run_after IS NULL OR run_after <= NOW())
                 ORDER BY created_at
                 LIMIT :lim
                 FOR UPDATE SKIP LOCKED
            )
            UPDATE workflow_queue q
               SET status     = 'running',
                   started_at = NOW(),
                   attempt    = attempt + 1
              FROM claimed
             WHERE q.id = claimed.id
         RETURNING q.id, q.workflow_id, q.trigger_id, q.table_id, q.trigger_type, q.record, q.before_record, q.attempt
        """
        params = {"lim": BATCH_SIZE}

    result = await db.execute(text(sql), params)
    await db.commit()
    return [dict(r._mapping) for r in result.fetchall()]


async def _run_one(item: dict) -> None:
    """Execute one queue item and update its status to done / pending-retry / failed."""
    from app.workflow.engine import fire  # late import to avoid circular dependency

    item_id: str = item["id"]
    attempt: int = item["attempt"]  # already incremented by _claim_batch

    record = item["record"]
    if isinstance(record, str):
        record = json.loads(record)

    before_record = item["before_record"]
    if isinstance(before_record, str):
        before_record = json.loads(before_record) if before_record else None

    try:
        # `control_session`, not `AsyncSessionLocal`: executing a run writes
        # records on the org's shard through data sessions hung off this
        # session, and those need the same commit ordering a request gets.
        # It commits on clean exit, so there is no `db.commit()` here.
        from app.db.routing import control_session

        async with control_session() as db:
            await fire(
                db,
                table_id=item["table_id"],
                trigger_type=item["trigger_type"],
                record=record,
                before_record=before_record,
                queue_item_id=item_id,
                workflow_id=item.get("workflow_id"),
                trigger_id=item.get("trigger_id"),
            )

        async with AsyncSessionLocal() as db:
            await db.execute(text("""
                UPDATE workflow_queue SET status = 'done', finished_at = NOW() WHERE id = :id
            """), {"id": item_id})
            await db.commit()

    except Exception as exc:  # noqa: BLE001
        logger.error("queue_worker: job failed", id=item_id, attempt=attempt, error=str(exc))

        if attempt >= MAX_ATTEMPTS:
            new_status = "failed"
            run_after = None
        else:
            delay = RETRY_DELAYS[attempt - 1] if (attempt - 1) < len(RETRY_DELAYS) else RETRY_DELAYS[-1]
            new_status = "pending"
            run_after = datetime.utcnow() + timedelta(seconds=delay)

        async with AsyncSessionLocal() as db:
            await db.execute(text("""
                UPDATE workflow_queue
                   SET status      = :status,
                       finished_at = NOW(),
                       error       = :err,
                       run_after   = :run_after
                 WHERE id = :id
            """), {
                "status": new_status,
                "err": str(exc)[:2000],
                "run_after": run_after,
                "id": item_id,
            })
            await db.commit()


async def _cleanup(db) -> None:
    cutoff = datetime.utcnow() - timedelta(days=CLEANUP_AFTER_DAYS)
    await db.execute(text("""
        DELETE FROM workflow_queue
         WHERE status IN ('done', 'failed') AND finished_at < :cutoff
    """), {"cutoff": cutoff})
    await db.commit()


async def _poll_loop() -> None:
    global _poll_count
    logger.info("queue_worker: started", runtime_id=_runtime_id)
    while True:
        try:
            async with AsyncSessionLocal() as db:
                items = await _claim_batch(db)

            if items:
                logger.info("queue_worker: claimed batch", count=len(items))
                await asyncio.gather(*[_run_one(item) for item in items], return_exceptions=True)

            _poll_count += 1
            if _poll_count % _CLEANUP_EVERY == 0:
                async with AsyncSessionLocal() as db:
                    await _cleanup(db)

        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.error("queue_worker: poll error", error=str(exc))

        await asyncio.sleep(POLL_INTERVAL)

    logger.info("queue_worker: stopped")


async def recover_stuck_jobs() -> None:
    """On startup: reset any 'running' rows left over from a crashed process."""
    async with AsyncSessionLocal() as db:
        params: dict = {"max_att": MAX_ATTEMPTS}
        where = "WHERE status = 'running'"
        if _runtime_id:
            where += " AND (runtime_id = :rid OR runtime_id IS NULL)"
            params["rid"] = _runtime_id
        await db.execute(text(f"""
            UPDATE workflow_queue
               SET status    = CASE WHEN attempt >= :max_att THEN 'failed' ELSE 'pending' END,
                   error     = CASE WHEN attempt >= :max_att
                                    THEN 'Abandoned — server restarted during execution'
                                    ELSE error END,
                   run_after = NULL
             {where}
        """), params)
        await db.commit()
    logger.info("queue_worker: stuck job recovery complete")


async def _resolve_embedded_runtime_id() -> str | None:
    """Look up or create the embedded 'Default Runtime' record and return its id."""
    from app.core.config import settings

    # If the operator explicitly set a RUNTIME_ID, use it directly.
    runtime_id_env = getattr(settings, "RUNTIME_ID", None)
    if runtime_id_env:
        return runtime_id_env

    return None


async def start(runtime_id: str | None = None) -> None:
    global _runtime_id
    _runtime_id = runtime_id
    await recover_stuck_jobs()
    global _worker_task
    _worker_task = asyncio.create_task(_poll_loop())


async def stop() -> None:
    global _worker_task
    if _worker_task and not _worker_task.done():
        _worker_task.cancel()
        try:
            await _worker_task
        except asyncio.CancelledError:
            pass
        _worker_task = None
