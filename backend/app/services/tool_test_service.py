from __future__ import annotations
import asyncio
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.db.session import AsyncSessionLocal
from app.models.tool_test_job import ToolTestJob
from app.services.tool_service import _fetch_app_secrets, run_tool_code

logger = get_logger(__name__)


class ToolTestService:
    """Queues tool-exec jobs and persists their results.

    A runtime claims pending rows assigned to it (FOR UPDATE SKIP LOCKED) via
    GET /runtime/tool-tests — the claim payload carries the code and the app's
    pre-decrypted secrets so the runtime executes the code in its OWN process,
    then POSTs the outcome to /runtime/tool-tests/{id}/result.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def enqueue(
        self,
        app_id: str,
        tool_id: str,
        runtime_id: str | None,
        code: str,
        input_data: dict[str, Any],
        requested_by: str | None,
        *,
        purpose: str = "test",
        exec_mode: str = "tool",
        run_id: str | None = None,
        step_id: str | None = None,
        workflow_id: str | None = None,
        result_key: str | None = None,
        resume_step_id: str | None = None,
        context_snapshot: dict | None = None,
        record_snapshot: dict | None = None,
    ) -> ToolTestJob:
        job = ToolTestJob(
            app_id=app_id,
            tool_id=tool_id,
            runtime_id=runtime_id,
            purpose=purpose,
            exec_mode=exec_mode,
            code=code,
            input=input_data,
            requested_by=requested_by,
            status="pending",
            run_id=run_id,
            step_id=step_id,
            workflow_id=workflow_id,
            result_key=result_key,
            resume_step_id=resume_step_id,
            context_snapshot=context_snapshot,
            record_snapshot=record_snapshot,
        )
        self.db.add(job)
        await self.db.flush()
        await self.db.refresh(job)
        return job

    async def get(self, job_id: str) -> ToolTestJob | None:
        return (
            await self.db.execute(select(ToolTestJob).where(ToolTestJob.id == job_id))
        ).scalar_one_or_none()

    async def claim_jobs(self, runtime_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Atomically claim pending jobs for this runtime and return the payload
        it needs to execute locally.

        For `exec_mode='tool'`: code, input, and the app's DECRYPTED secrets
        (decrypted here since the backend holds SECRET_KEY, sent over TLS, never
        persisted on the row). For `exec_mode='python'`: code plus the `record`
        and `context` to inject (secrets are already substituted into the code by
        the engine, so no secrets bag is sent).
        """
        result = await self.db.execute(
            text("""
                WITH claimed AS (
                    SELECT id FROM tool_test_jobs
                     WHERE status = 'pending'
                       AND runtime_id = :rid
                     ORDER BY created_at
                     LIMIT :lim
                     FOR UPDATE SKIP LOCKED
                )
                UPDATE tool_test_jobs q
                   SET status     = 'running',
                       started_at = NOW(),
                       attempt    = attempt + 1
                  FROM claimed
                 WHERE q.id = claimed.id
             RETURNING q.id, q.tool_id, q.app_id, q.purpose, q.exec_mode, q.code,
                       q.input, q.attempt, q.record_snapshot, q.context_snapshot
            """),
            {"rid": runtime_id, "lim": limit},
        )
        rows = [dict(r._mapping) for r in result.fetchall()]
        await self.db.commit()

        secrets_by_app: dict[str, dict[str, str]] = {}
        out: list[dict[str, Any]] = []
        for row in rows:
            if row.get("exec_mode") == "python":
                # Python step: inject record/context; secrets are baked into code.
                row["record"] = row.pop("record_snapshot", None) or {}
                # The loop-position bookkeeping stays server-side; user code
                # gets the context it would have had inline.
                from app.workflow.loop_state import without_loop_state
                row["context"] = without_loop_state(row.pop("context_snapshot", None))
                row["secrets"] = {}
            else:
                row.pop("record_snapshot", None)
                row.pop("context_snapshot", None)
                app_id = row["app_id"]
                if app_id not in secrets_by_app:
                    values, _failed = await _fetch_app_secrets(app_id)
                    secrets_by_app[app_id] = values
                row["secrets"] = secrets_by_app[app_id]
            out.append(row)
        return out

    async def submit_result(
        self,
        job_id: str,
        *,
        runtime_id: str,
        status: str,
        result: Any = None,
        logs: str = "",
        error: str | None = None,
        duration_ms: int = 0,
    ) -> dict[str, Any]:
        """Persist a result posted back by a runtime that executed locally.

        Scoped to the submitting runtime: only the runtime the job was assigned
        to may post its result (a NULL-runtime job never matches), so a foreign
        runtime can't forge outcomes or resume another tenant's workflow run.
        It also makes a repeated POST harmless: once the result is recorded the
        job is no longer 'running', so a runtime retrying after a dropped
        connection gets "not_found" back and stops.

        For a workflow job the run carries on in the background
        (`resume_workflow_job`). Resuming inside this request held the runtime
        on the line through every step up to the next offload — a minute of
        agent calls per invoice — so most results timed out on its side.
        """
        job = (
            await self.db.execute(
                select(ToolTestJob).where(
                    ToolTestJob.id == job_id,
                    ToolTestJob.status == "running",
                    ToolTestJob.runtime_id == runtime_id,
                )
                # A retry racing the first POST waits here, then sees the
                # job no longer 'running'.
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not job:
            return {"status": "not_found"}

        # Committed on its own, before anything else can go wrong: once this
        # lands the result can't be lost — if the resume below never runs, the
        # recovery sweep finds it.
        is_workflow = job.purpose == "workflow"
        job.status = status
        job.result = {"value": result}
        job.logs = logs
        job.error = error
        job.duration_ms = duration_ms
        job.finished_at = datetime.utcnow()
        await self.db.commit()

        if is_workflow:
            _resume_in_background(job_id)
        return {"status": status}

    async def await_result(self, job_id: str, timeout: float = 120.0) -> ToolTestJob | None:
        """Block until a job reaches a terminal status (or timeout), polling a
        fresh session each tick so we see writes committed by the runtime path.

        Used by the agent loop, which must run a tool's result inline before the
        next LLM turn — there is no durable suspend point in a live chat loop.
        """
        deadline = time.monotonic() + timeout
        while True:
            async with AsyncSessionLocal() as poll_db:
                job = (
                    await poll_db.execute(select(ToolTestJob).where(ToolTestJob.id == job_id))
                ).scalar_one_or_none()
            if job is None:
                return None
            if job.status not in ("pending", "running"):
                return job
            if time.monotonic() >= deadline:
                return job
            await asyncio.sleep(0.5)

    async def finish_offloaded_step(
        self, job_id: str, context: dict[str, Any], timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Wait out a workflow step that its handler offloaded to a runtime, for
        callers that test ONE step and need its real outcome.

        A Python / Tool step pinned to a runtime doesn't run in-process: the
        handler enqueues a job and returns `__pause__: wait_for_tool`. A real run
        resumes when the runtime posts the result back; a step test has nothing
        to resume, so without this it reported "success" the moment the job was
        queued — before the code had run at all.

        Publishes the job (same commit order as the agent loop's runtime calls,
        so the runtime's session can claim it), waits, and returns:
          {"state": "done" | "failed" | "timeout", "output": {key: value},
           "logs", "error", "duration_ms"}
        `output` is what the step added or changed in the workflow context: a
        Python step's context keys, or a Tool step's `result_key`.
        """
        from app.db.routing import commit_data_sessions

        await commit_data_sessions(self.db)
        await self.db.commit()

        finished = await self.await_result(job_id, timeout=timeout)
        if finished is None or finished.status in ("pending", "running"):
            return {
                "state": "timeout", "output": {}, "logs": None, "duration_ms": None,
                "error": None,
            }
        if finished.status != "done":
            return {
                "state": "failed", "output": {}, "logs": finished.logs,
                "error": finished.error or "The step failed on the runtime.",
                "duration_ms": finished.duration_ms,
            }

        value = finished.result.get("value") if isinstance(finished.result, dict) else finished.result
        if finished.exec_mode == "python":
            after = (value or {}).get("context") if isinstance(value, dict) else None
            output = {
                k: v for k, v in (after or {}).items()
                if not k.startswith("_") and (k not in context or context[k] != v)
            }
        else:
            output = {finished.result_key or "tool_result": value}
        return {
            "state": "done", "output": output, "logs": finished.logs,
            "error": None, "duration_ms": finished.duration_ms,
        }

    async def execute_claimed(self, job_id: str, runtime_id: str) -> dict[str, Any]:
        """Run the claimed tool test, persist result, return outcome. Scoped to
        the runtime that claimed the job (same rationale as submit_result)."""
        import json
        from sqlalchemy import select

        job = (
            await self.db.execute(
                select(ToolTestJob).where(
                    ToolTestJob.id == job_id,
                    ToolTestJob.status == "running",
                    ToolTestJob.runtime_id == runtime_id,
                )
            )
        ).scalar_one_or_none()
        if not job:
            return {"status": "not_found"}

        input_data = job.input if isinstance(job.input, dict) else (json.loads(job.input) if job.input else {})

        started = time.perf_counter()
        try:
            outcome = await run_tool_code(job.code or "", input_data, app_id=job.app_id)
            job.status = "done"
            job.result = {"value": outcome["result"]}
            job.logs = outcome["logs"]
            job.duration_ms = int((time.perf_counter() - started) * 1000)
            job.finished_at = datetime.utcnow()
            await self.db.commit()
            return {"status": "done"}
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.duration_ms = int((time.perf_counter() - started) * 1000)
            job.finished_at = datetime.utcnow()
            await self.db.commit()
            logger.exception("execute_claimed failed", job_id=job_id)
            return {"status": "failed", "error": "Tool execution failed"}


# ── Carrying a workflow run on from a runtime's result ──────────────────────
#
# `submit_result` records a workflow job's result; the run carries on in the
# background from there. Each job's result is resumed at most once — whoever
# sets `resume_lease_at` first does it — and the lease is renewed while the
# resume runs, so `recover_workflow_jobs` can tell a resume that's still going
# (a long loop of agent calls can take hours) from one whose server died.

# How often a running resume renews its lease, and how stale a lease must be
# before the resume is taken to have died with its server.
RESUME_LEASE_RENEW = timedelta(minutes=1)
RESUME_LEASE_EXPIRES = timedelta(minutes=5)
# A recorded result whose resume hasn't started after this long was dropped —
# the server restarted between recording it and starting the resume.
RESUME_START_GRACE = timedelta(minutes=1)
# A job a runtime claimed and never answered: it stopped, or it couldn't get
# the result through (it keeps trying for about this long — runtime/main.py).
RESULT_TIMEOUT = timedelta(minutes=60)

_background: set[asyncio.Task] = set()


def _resume_in_background(job_id: str) -> None:
    task = asyncio.create_task(resume_workflow_job(job_id))
    _background.add(task)  # held, or the loop may drop the task mid-run
    task.add_done_callback(_background.discard)


async def _claim_resume(job_id: str) -> bool:
    from app.db.routing import control_session

    async with control_session() as db:
        claimed = (await db.execute(
            update(ToolTestJob)
            .where(
                ToolTestJob.id == job_id,
                ToolTestJob.status.notin_(("pending", "running")),
                ToolTestJob.resume_lease_at.is_(None),
            )
            .values(resume_lease_at=datetime.utcnow())
            .returning(ToolTestJob.id)
        )).first()
    return claimed is not None


async def _keep_lease(job_id: str) -> None:
    from app.db.routing import control_session

    while True:
        await asyncio.sleep(RESUME_LEASE_RENEW.total_seconds())
        try:
            async with control_session() as db:
                await db.execute(
                    update(ToolTestJob)
                    .where(ToolTestJob.id == job_id)
                    .values(resume_lease_at=datetime.utcnow())
                )
        except Exception:  # one missed renewal is harmless; the next may land
            logger.warning("resume lease renewal failed", job_id=job_id, exc_info=True)


async def _give_up(job_id: str, message: str) -> None:
    """Fail the run a job belongs to, if it is still waiting, and mark the
    job's resume done so nothing tries it again."""
    from app.db.routing import control_session, data_db_for_workflow
    from app.models.workflow import WorkflowRun

    try:
        async with control_session() as db:
            job = await db.get(ToolTestJob, job_id)
            if job is None:
                return
            job.resumed_at = datetime.utcnow()
            if job.workflow_id and job.run_id:
                data = await data_db_for_workflow(db, job.workflow_id)
                run = await data.get(WorkflowRun, job.run_id)
                if run and run.status in ("wait_for_tool", "running"):
                    run.status = "failed"
                    run.error = (run.error or message)[:2000]
    except Exception:
        logger.exception("could not fail the run of a workflow job", job_id=job_id)


async def resume_workflow_job(job_id: str) -> str:
    """Carry a workflow run on from its job's recorded result.

    Returns "resumed"; "claimed" when another resume already has this job
    (nothing done); or "failed" when the resume raised — the run is then
    marked failed rather than left at 'wait_for_tool'.
    """
    from app.db.routing import control_session

    try:
        if not await _claim_resume(job_id):
            return "claimed"
    except Exception:  # unclaimed, so the recovery sweep will try again
        logger.warning("resume_workflow_job: could not claim", job_id=job_id, exc_info=True)
        return "failed"
    lease = asyncio.create_task(_keep_lease(job_id))
    try:
        # The job is control-plane; everything the resume writes is on the
        # org's shard. `control_session` commits both, shard first.
        async with control_session() as db:
            job = await db.get(ToolTestJob, job_id)
            value = job.result.get("value") if isinstance(job.result, dict) else job.result
            from app.workflow.engine import resume_after_tool
            await resume_after_tool(
                db, job=job, status=job.status, result=value, logs=job.logs, error=job.error,
            )
            # In the same commit as the run's next job, if it paused on one.
            job.resumed_at = datetime.utcnow()
        return "resumed"
    except Exception as exc:
        logger.exception("resume_workflow_job: resume failed", job_id=job_id)
        await _give_up(job_id, f"Resume after tool failed: {exc}")
        return "failed"
    finally:
        lease.cancel()


async def recover_workflow_jobs() -> dict[str, int]:
    """Pick up what a lost result or a dead server left behind; run every few
    minutes by the scheduler's leader. Without it a run whose result never
    arrived — or whose resume died with a server restart — sat at
    'wait_for_tool' for good, with nothing on screen to say why.

      - a job a runtime claimed and never answered within RESULT_TIMEOUT is
        timed out, and its run fails saying so;
      - a recorded result whose resume never started is resumed;
      - a resume whose lease went stale died with its server. Its run is
        failed, not resumed again: the steps it was part-way through may
        already have done some of their work, and repeating them could do it
        twice (insert the same rows again).
    """
    from app.db.routing import control_session

    now = datetime.utcnow()
    async with control_session() as db:
        timed_out = (await db.execute(
            update(ToolTestJob)
            .where(
                ToolTestJob.purpose == "workflow",
                ToolTestJob.status == "running",
                ToolTestJob.started_at < now - RESULT_TIMEOUT,
            )
            .values(
                status="timeout", finished_at=now,
                error=(
                    f"No result came back from the runtime within "
                    f"{int(RESULT_TIMEOUT.total_seconds() // 60)} minutes of it picking up "
                    "this step. It may have stopped or lost its connection to Pike. The "
                    "step may still have run there — check its output before rerunning."
                ),
            )
            .returning(ToolTestJob.id)
        )).scalars().all()
        unresumed = (await db.execute(
            select(ToolTestJob.id).where(
                ToolTestJob.purpose == "workflow",
                ToolTestJob.status.notin_(("pending", "running")),
                ToolTestJob.resume_lease_at.is_(None),
                ToolTestJob.finished_at < now - RESUME_START_GRACE,
            )
        )).scalars().all()
        dead = (await db.execute(
            select(ToolTestJob.id).where(
                ToolTestJob.purpose == "workflow",
                ToolTestJob.resumed_at.is_(None),
                ToolTestJob.resume_lease_at < now - RESUME_LEASE_EXPIRES,
            )
        )).scalars().all()

    for job_id in (*timed_out, *unresumed):
        _resume_in_background(job_id)
    for job_id in dead:
        await _give_up(
            job_id,
            "The server running this workflow restarted while it was carrying on after a "
            "runtime step. Steps after that one may have run partly — check their "
            "results, then run the workflow again.",
        )
    if timed_out or unresumed or dead:
        logger.warning(
            "recovered workflow jobs",
            timed_out=len(timed_out), resumed=len(unresumed), abandoned=len(dead),
        )
    return {"timed_out": len(timed_out), "resumed": len(unresumed), "abandoned": len(dead)}
