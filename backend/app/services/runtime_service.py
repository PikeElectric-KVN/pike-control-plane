"""Runtime management service.

Runtimes are named execution environments that process workflow queue jobs.
Each runtime authenticates to the API with a hashed key (SHA-256, not bcrypt —
appropriate for high-entropy machine-generated tokens).
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.models.runtime import Runtime

logger = get_logger(__name__)

_OFFLINE_AFTER_SECONDS = 45  # runtime is 'offline' if no heartbeat in 45 s (heartbeat every 30 s)


def _generate_key() -> tuple[str, str, str]:
    """Return (plain_key, key_hash, key_prefix) for a new runtime."""
    plain = f"pk_rt_{secrets.token_hex(32)}"          # 70-char key
    key_hash = hashlib.sha256(plain.encode()).hexdigest()
    key_prefix = plain[:14] + "…"                      # display: pk_rt_xxxxxxxx…
    return plain, key_hash, key_prefix


def _hash_key(plain: str) -> str:
    return hashlib.sha256(plain.encode()).hexdigest()


class RuntimeService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── Admin operations ────────────────────────────────────────────────────

    async def create(self, org_id: str, name: str) -> tuple[Runtime, str]:
        """Create a runtime and return (runtime, plain_key). Key is shown once."""
        plain, key_hash, key_prefix = _generate_key()
        runtime = Runtime(
            id=str(uuid.uuid4()),
            org_id=org_id,
            name=name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            is_default=False,
            status="offline",
        )
        self.db.add(runtime)
        await self.db.flush()
        return runtime, plain

    async def list_for_org(self, org_id: str) -> list[Runtime]:
        result = await self.db.execute(
            select(Runtime).where(Runtime.org_id == org_id).order_by(Runtime.created_at)
        )
        runtimes = list(result.scalars().all())
        # Recompute live status based on heartbeat
        cutoff = datetime.utcnow() - timedelta(seconds=_OFFLINE_AFTER_SECONDS)
        for r in runtimes:
            if r.last_heartbeat and r.last_heartbeat >= cutoff:
                r.status = "online"
            else:
                r.status = "offline"
        return runtimes

    async def get(self, runtime_id: str) -> Runtime | None:
        return (
            await self.db.execute(select(Runtime).where(Runtime.id == runtime_id))
        ).scalar_one_or_none()

    async def update(self, runtime_id: str, name: str | None, is_default: bool | None) -> Runtime | None:
        runtime = await self.get(runtime_id)
        if not runtime:
            return None
        if name is not None:
            runtime.name = name
        if is_default is True:
            # Unset any existing default for this org first
            await self.db.execute(
                update(Runtime)
                .where(Runtime.org_id == runtime.org_id, Runtime.id != runtime_id)
                .values(is_default=False)
            )
            runtime.is_default = True
        elif is_default is False:
            runtime.is_default = False
        await self.db.flush()
        return runtime

    async def delete(self, runtime_id: str) -> None:
        await self.db.execute(delete(Runtime).where(Runtime.id == runtime_id))

    async def rotate_key(self, runtime_id: str) -> str | None:
        """Rotate the API key. Returns the new plain key, or None if not found."""
        runtime = await self.get(runtime_id)
        if not runtime:
            return None
        plain, key_hash, key_prefix = _generate_key()
        runtime.key_hash = key_hash
        runtime.key_prefix = key_prefix
        await self.db.flush()
        return plain

    async def get_default_for_org(self, org_id: str) -> Runtime | None:
        return (
            await self.db.execute(
                select(Runtime).where(Runtime.org_id == org_id, Runtime.is_default.is_(True))
            )
        ).scalar_one_or_none()

    # ── Runtime-process operations (called by the standalone runtime) ───────

    async def authenticate(self, plain_key: str) -> Runtime | None:
        """Verify a plain API key and return the matching runtime, or None."""
        key_hash = _hash_key(plain_key)
        return (
            await self.db.execute(select(Runtime).where(Runtime.key_hash == key_hash))
        ).scalar_one_or_none()

    async def heartbeat(self, runtime_id: str) -> None:
        await self.db.execute(
            update(Runtime)
            .where(Runtime.id == runtime_id)
            .values(status="online", last_heartbeat=datetime.utcnow())
        )

    async def mark_offline(self, runtime_id: str) -> None:
        await self.db.execute(
            update(Runtime)
            .where(Runtime.id == runtime_id)
            .values(status="offline")
        )

    async def claim_jobs(self, runtime_id: str, limit: int = 10) -> list[dict]:
        """Atomically claim pending queue jobs assigned to this runtime."""
        from sqlalchemy import text

        result = await self.db.execute(
            text("""
                WITH claimed AS (
                    SELECT id FROM workflow_queue
                     WHERE status = 'pending'
                       AND runtime_id = :rid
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
             RETURNING q.id, q.table_id, q.trigger_type, q.record,
                       q.before_record, q.attempt
            """),
            {"rid": runtime_id, "lim": limit},
        )
        await self.db.commit()
        return [dict(r._mapping) for r in result.fetchall()]

    async def complete_job(self, job_id: str, runtime_id: str) -> None:
        """Mark a job done — only if it was claimed by this runtime. Jobs with a
        NULL runtime_id belong to the in-process worker and never match, so an
        external runtime can't complete (and thereby suppress) another tenant's
        job by guessing its id."""
        from sqlalchemy import text

        # No `self.db.begin()` here: `get_current_runtime` authenticates with a
        # SELECT on this same session before the route body runs, so the session
        # has already autobegun and opening a second transaction raises
        # SQLAlchemy's InvalidRequestError — not a PikeException, so a 500 on
        # every call. `get_db` commits, as it does for `claim_jobs`.
        await self.db.execute(
            text(
                "UPDATE workflow_queue SET status='done', finished_at=NOW() "
                "WHERE id=:id AND runtime_id=:rid"
            ),
            {"id": job_id, "rid": runtime_id},
        )

    async def execute_job(self, job_id: str, runtime_id: str) -> dict:
        """Load a claimed job, run fire(), and mark it done or failed. Returns status dict.

        Scoped to the authenticated runtime — a runtime may only execute jobs it
        claimed (workflow_queue.runtime_id = its id)."""
        import json
        from sqlalchemy import text
        from app.workflow.engine import fire

        result = await self.db.execute(
            text(
                "SELECT id, table_id, trigger_type, record, before_record, attempt "
                "FROM workflow_queue WHERE id=:id AND status='running' AND runtime_id=:rid"
            ),
            {"id": job_id, "rid": runtime_id},
        )
        row = result.fetchone()
        if not row:
            return {"status": "not_found"}

        job = dict(row._mapping)
        record = job["record"]
        if isinstance(record, str):
            try:
                record = json.loads(record)
            except Exception:
                record = {}
        before_record = job.get("before_record")
        if isinstance(before_record, str):
            before_record = json.loads(before_record) if before_record else None

        try:
            await fire(
                self.db,
                table_id=job["table_id"],
                trigger_type=job["trigger_type"],
                record=record,
                before_record=before_record,
            )
            await self.db.execute(
                text("UPDATE workflow_queue SET status='done', finished_at=NOW() WHERE id=:id"),
                {"id": job_id},
            )
            await self.db.commit()
            return {"status": "done"}
        except Exception as exc:
            await self.db.rollback()
            error = str(exc)[:2000]
            logger.exception("execute_job failed", job_id=job_id)
            await self.fail_job(job_id, error=error, attempt=job["attempt"], runtime_id=runtime_id)
            return {"status": "failed", "error": "Job execution failed"}

    async def fail_job(self, job_id: str, error: str, attempt: int, runtime_id: str) -> None:
        """Record a job failure — only if the job was claimed by this runtime
        (same scoping rationale as complete_job)."""
        from sqlalchemy import text
        from datetime import timedelta

        max_attempts = 3
        retry_delays = (30, 120, 300)

        if attempt >= max_attempts:
            new_status = "failed"
            run_after = None
        else:
            delay = retry_delays[attempt - 1] if (attempt - 1) < len(retry_delays) else retry_delays[-1]
            new_status = "pending"
            run_after = datetime.utcnow() + timedelta(seconds=delay)

        # `new_status`, not a hard-coded 'failed': below `max_attempts` this is a
        # retryable failure that goes back to 'pending' with a backoff in
        # `run_after`, and writing 'failed' buried it permanently. `finished_at`
        # is only stamped on a terminal failure, so a requeued job does not look
        # finished to the queue reader.
        # See `complete_job` for why there is no `self.db.begin()` wrapper.
        await self.db.execute(
            text("""
                UPDATE workflow_queue
                   SET status=:st,
                       finished_at=CASE WHEN :terminal THEN NOW() ELSE NULL END,
                       error=:err,
                       run_after=:ra
                 WHERE id=:id AND runtime_id=:rid
            """),
            {
                "st": new_status,
                # A separate boolean rather than comparing :st again — binding one
                # parameter in both a varchar column and a text comparison makes
                # asyncpg refuse the statement as ambiguously typed.
                "terminal": new_status == "failed",
                "err": error[:2000], "ra": run_after,
                "id": job_id, "rid": runtime_id,
            },
        )
