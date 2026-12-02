"""Cron-based workflow scheduler using APScheduler.

Schedules:
  - Legacy: active workflows with trigger_type='scheduled' (wf_{id} jobs)
  - New:    active WorkflowTrigger rows with trigger_type='scheduled' (trig_{id} jobs)

**Exactly one replica schedules.** APScheduler is process-local, so every
replica running it means every cron fires once per replica. Replicas elect a
single leader with a Postgres advisory lock (see `_leader_loop`); the others
idle and take over automatically if the leader dies.

Because of that, the `sync_*`/`remove_*` calls in request handlers only reach
whichever replica served the request, which may not be the leader. They are a
best-effort fast path; `reconcile()` — re-run by the leader on a timer — is what
guarantees an edit made anywhere actually takes effect.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select, text

from app.core.config import settings
from app.core.logger import get_logger
from app.db.routing import control_session
from app.db.session import AsyncSessionLocal
from app.models.workflow import Workflow, WorkflowTrigger

logger = get_logger(__name__)

_scheduler = AsyncIOScheduler(timezone="UTC")


# ── Legacy job: fires directly from the Workflow row ──────────────────────────

async def _run_scheduled_workflow(workflow_id: str) -> None:
    """Called by APScheduler for legacy workflow-level scheduled jobs."""
    from app.workflow.engine import run_workflow_by_id

    # `control_session`, not `AsyncSessionLocal`: a run writes records on the
    # org's shard through data sessions hung off this session, and those need the
    # same commit ordering a request gets. It commits on clean exit, so there is
    # no `db.commit()` here — and the `try` wraps the `async with` rather than
    # sitting inside it, so a failure still leaves the context manager to roll
    # BOTH planes back before it is logged and swallowed.
    try:
        async with control_session() as db:
            wf = (await db.execute(select(Workflow).where(Workflow.id == workflow_id))).scalar_one_or_none()
            if wf is None or not wf.is_active:
                return
            logger.info("scheduler: firing workflow", workflow_id=workflow_id, name=wf.name)
            run_result = await run_workflow_by_id(db, workflow_id=workflow_id, record={}, trigger_type="scheduled")
        logger.info("scheduler: workflow complete", workflow_id=workflow_id, status=run_result.get("status"))
    except Exception as exc:
        logger.error("scheduler: workflow failed", workflow_id=workflow_id, error=str(exc))


# ── New job: fires from a WorkflowTrigger row ─────────────────────────────────

async def _record_skipped_run(db, workflow_id: str, reason: str, trigger_id: str | None = None) -> None:
    """Write a WorkflowRun row so skips are visible in run history."""
    import uuid as _uuid
    from datetime import datetime
    from app.models.workflow import WorkflowRun
    from app.db.routing import commit_data_sessions, data_db_for_workflow
    run = WorkflowRun(
        id=str(_uuid.uuid4()),
        workflow_id=workflow_id,
        trigger_id=trigger_id,
        triggered_at=datetime.utcnow(),
        trigger_type="scheduled",
        status="skipped",
        steps_total=0,
        steps_succeeded=0,
        error=reason,
        duration_ms=0,
    )
    # The run goes to the org's shard; `db` is the control session this job
    # opened, so it owns the two-phase commit order itself.
    (await data_db_for_workflow(db, workflow_id)).add(run)
    await commit_data_sessions(db)
    await db.commit()


async def _run_scheduled_trigger(trigger_id: str) -> None:
    """Called by APScheduler for WorkflowTrigger-based scheduled jobs."""
    from app.workflow.engine import run_workflow_by_id
    from app.models.workflow import WorkflowRun
    from sqlalchemy import update as sa_update
    from app.db.routing import commit_data_sessions, data_db_for_workflow

    # `control_session` and the outside-in `try` for the same reasons as
    # `_run_scheduled_workflow` above. `trigger` and `workflows` are read from
    # `db`; every `WorkflowRun` statement below is on the shard.
    try:
        async with control_session() as db:
            trigger = (await db.execute(
                select(WorkflowTrigger)
                .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
                .where(
                    WorkflowTrigger.id == trigger_id,
                    WorkflowTrigger.is_active.is_(True),
                    Workflow.is_active.is_(True),
                )
            )).scalar_one_or_none()

            if not trigger:
                return

            wf_id = trigger.workflow_id
            data = await data_db_for_workflow(db, wf_id)

            # Dependency check. Routed by the DEPENDED-ON workflow, not `wf_id`:
            # nothing requires the two to be in the same app, and in a sharded
            # deployment they need not be on the same server.
            if trigger.depends_on_workflow_id:
                dep_data = await data_db_for_workflow(db, trigger.depends_on_workflow_id)
                last_status = (await dep_data.execute(
                    select(WorkflowRun.status)
                    .where(WorkflowRun.workflow_id == trigger.depends_on_workflow_id)
                    .order_by(WorkflowRun.triggered_at.desc())
                    .limit(1)
                )).scalar_one_or_none()
                if last_status != "success":
                    logger.info("scheduler: skipping trigger (dependency not met)", trigger_id=trigger_id)
                    await _record_skipped_run(db, wf_id, f"Dependency not met: waiting for workflow {trigger.depends_on_workflow_id} to succeed", trigger_id=trigger_id)
                    return

            # Concurrency check — scheduled triggers run directly (not via queue),
            # so check WorkflowRun for an active "running" row instead of the queue.
            if trigger.concurrency_policy in ("skip", "replace"):
                active_run = (await data.execute(
                    select(WorkflowRun.id)
                    .where(
                        WorkflowRun.workflow_id == wf_id,
                        WorkflowRun.status == "running",
                    )
                    .limit(1)
                )).scalar_one_or_none()
                if active_run:
                    if trigger.concurrency_policy == "skip":
                        logger.info("scheduler: skipping trigger (already running)", trigger_id=trigger_id)
                        await _record_skipped_run(db, wf_id, "Skipped: another run was already in progress", trigger_id=trigger_id)
                        return
                    else:  # replace — mark the active run as cancelled so it appears stopped
                        await data.execute(
                            sa_update(WorkflowRun)
                            .where(WorkflowRun.workflow_id == wf_id, WorkflowRun.status == "running")
                            .values(status="stopped", error="Cancelled by newer scheduled run")
                        )
                        # Committed mid-block because the cancellation has to
                        # land before the replacement run starts. Data plane
                        # first, then control — the order `control_session`
                        # enforces at teardown, applied early here.
                        await commit_data_sessions(db)
                        await db.commit()

            logger.info("scheduler: firing trigger", trigger_id=trigger_id, workflow_id=wf_id)
            run_result = await run_workflow_by_id(db, workflow_id=wf_id, record={}, trigger_type="scheduled", trigger_id=trigger_id, initial_context=trigger.initial_context or {})
        logger.info("scheduler: trigger complete", trigger_id=trigger_id, status=run_result.get("status"))
    except Exception as exc:
        logger.error("scheduler: trigger failed", trigger_id=trigger_id, error=str(exc))


# ── Public API ─────────────────────────────────────────────────────────────────

def sync_workflow(workflow: Workflow) -> None:
    """Add or update the scheduler job for a legacy workflow-level scheduled trigger."""
    job_id = f"wf_{workflow.id}"
    if _scheduler.get_job(job_id):
        _scheduler.remove_job(job_id)

    if not workflow.is_active or workflow.trigger_type != "scheduled":
        return

    expr = workflow.cron_expression
    if not expr or not expr.strip():
        logger.warning("scheduler: workflow has no cron_expression", workflow_id=workflow.id)
        return

    try:
        trigger = CronTrigger.from_crontab(expr.strip(), timezone="UTC")
        _scheduler.add_job(
            _run_scheduled_workflow,
            trigger=trigger,
            id=job_id,
            name=workflow.name,
            args=[workflow.id],
            replace_existing=True,
            misfire_grace_time=60,
            max_instances=10,
        )
        logger.info("scheduler: job registered", workflow_id=workflow.id, name=workflow.name, cron=expr)
    except Exception as exc:
        logger.error("scheduler: invalid cron expression", workflow_id=workflow.id, cron=expr, error=str(exc))


def remove_workflow(workflow_id: str) -> None:
    """Remove a legacy workflow's scheduled job."""
    job_id = f"wf_{workflow_id}"
    if _scheduler.get_job(job_id):
        _scheduler.remove_job(job_id)
        logger.info("scheduler: job removed", workflow_id=workflow_id)


def sync_trigger(trigger: WorkflowTrigger) -> None:
    """Add or update the scheduler job for a WorkflowTrigger row."""
    job_id = f"trig_{trigger.id}"
    if _scheduler.get_job(job_id):
        _scheduler.remove_job(job_id)

    if not trigger.is_active or trigger.trigger_type != "scheduled":
        return

    expr = trigger.cron_expression
    if not expr or not expr.strip():
        logger.warning("scheduler: trigger has no cron_expression", trigger_id=trigger.id)
        return

    try:
        cron_trigger = CronTrigger.from_crontab(expr.strip(), timezone="UTC")
        _scheduler.add_job(
            _run_scheduled_trigger,
            trigger=cron_trigger,
            id=job_id,
            args=[trigger.id],
            replace_existing=True,
            misfire_grace_time=60,
            max_instances=10,
        )
        logger.info("scheduler: trigger job registered", trigger_id=trigger.id, cron=expr)
    except Exception as exc:
        logger.error("scheduler: invalid cron on trigger", trigger_id=trigger.id, cron=expr, error=str(exc))


async def _cleanup_stuck_runs() -> None:
    """Cancel WorkflowRun rows stuck in 'running' beyond their trigger's timeout.

    Per-trigger timeout_minutes takes priority; falls back to the global
    WORKFLOW_RUN_TIMEOUT_MINUTES setting. Set global to 0 to disable the fallback.

    Runs live on the shards and triggers live in the control database, so what
    was one `WHERE status = 'running'` scan is now one scan per shard plus a
    single control-plane lookup for the timeouts. Iterating shards is what the
    plan allows for the background sweepers — the count is small and bounded —
    and with one shard this is the query it always was.
    """
    from app.models.workflow import WorkflowRun
    from sqlalchemy import func, update as sa_update
    from app.db.routing import commit_data_sessions, data_dbs_all, owns_workflow

    global_timeout = settings.WORKFLOW_RUN_TIMEOUT_MINUTES

    async with control_session() as db:
        # Load all currently-running runs, remembering which shard each is on:
        # the cancelling UPDATE has to go back to the same session.
        #
        # Skipping runs whose org no longer routes to the shard they were found
        # on: during a move's soak the source copy still lists them as running,
        # and cancelling there would write a timeout onto rows nothing reads
        # while the live run carried on — the reverse of what this job is for.
        running: list[tuple[object, object]] = []
        for data in await data_dbs_all(db):
            rows = (await data.execute(
                select(WorkflowRun.id, WorkflowRun.workflow_id, WorkflowRun.triggered_at)
                .where(WorkflowRun.status == "running")
            )).all()
            for row in rows:
                if await owns_workflow(db, data, row.workflow_id):
                    running.append((data, row))

        if not running:
            return

        # For each unique workflow, find the minimum non-null timeout across its
        # active triggers. One control-plane query covering every shard's runs.
        workflow_ids = list({r.workflow_id for _data, r in running})
        trigger_timeouts = (await db.execute(
            select(WorkflowTrigger.workflow_id, func.min(WorkflowTrigger.timeout_minutes))
            .where(
                WorkflowTrigger.workflow_id.in_(workflow_ids),
                WorkflowTrigger.is_active.is_(True),
                WorkflowTrigger.timeout_minutes.is_not(None),
            )
            .group_by(WorkflowTrigger.workflow_id)
        )).all()

        timeout_map: dict[str, int] = {wf_id: t for wf_id, t in trigger_timeouts}

        now = datetime.utcnow()
        to_cancel: list[tuple[object, str, int]] = []
        for data, run in running:
            timeout = timeout_map.get(run.workflow_id, global_timeout)
            if timeout <= 0:
                continue
            if now - run.triggered_at >= timedelta(minutes=timeout):
                to_cancel.append((data, run.id, timeout))

        if not to_cancel:
            return

        for data, run_id, timeout in to_cancel:
            await data.execute(
                sa_update(WorkflowRun)
                .where(WorkflowRun.id == run_id)
                .values(status="failed", error=f"Auto-cancelled: run exceeded {timeout} minute timeout")
            )
        await commit_data_sessions(db)
        await db.commit()
        logger.warning("scheduler: auto-cancelled stuck runs", count=len(to_cancel))


async def _recover_workflow_jobs() -> None:
    from app.services.tool_test_service import recover_workflow_jobs
    await recover_workflow_jobs()


def remove_trigger(trigger_id: str) -> None:
    """Remove a WorkflowTrigger's scheduled job."""
    job_id = f"trig_{trigger_id}"
    if _scheduler.get_job(job_id):
        _scheduler.remove_job(job_id)
        logger.info("scheduler: trigger job removed", trigger_id=trigger_id)


async def _load_scheduled() -> tuple[list[Workflow], list[WorkflowTrigger]]:
    """Read every active scheduled workflow and trigger from the database."""
    async with AsyncSessionLocal() as db:
        # Legacy: workflow-level scheduled triggers
        workflows = (await db.execute(
            select(Workflow).where(
                Workflow.is_active == True,  # noqa: E712
                Workflow.trigger_type == "scheduled",
            )
        )).scalars().all()

        # New: standalone WorkflowTrigger scheduled rows
        triggers = (await db.execute(
            select(WorkflowTrigger)
            .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
            .where(
                WorkflowTrigger.trigger_type == "scheduled",
                WorkflowTrigger.is_active == True,  # noqa: E712
                Workflow.is_active == True,  # noqa: E712
            )
        )).scalars().all()
    return list(workflows), list(triggers)


async def reconcile() -> None:
    """Re-derive the whole job set from the database.

    `sync_workflow`/`sync_trigger` are called from request handlers, which only
    reach the replica that served the request — and the scheduler runs on ONE
    replica (see `_leader_loop`). Without this, a cron edited anywhere but the
    leader would never take effect. Those sync_* calls remain a best-effort
    fast path; this is the mechanism that actually guarantees convergence.
    """
    workflows, triggers = await _load_scheduled()

    for wf in workflows:
        sync_workflow(wf)
    for trig in triggers:
        sync_trigger(trig)

    # Drop jobs whose backing row was deleted/deactivated while we weren't
    # looking. Internal `__…__` jobs (reconcile, stuck-run cleanup) are ours.
    wanted = {f"wf_{wf.id}" for wf in workflows} | {f"trig_{t.id}" for t in triggers}
    for job in _scheduler.get_jobs():
        if job.id.startswith("__") or job.id in wanted:
            continue
        _scheduler.remove_job(job.id)
        logger.info("scheduler: job removed by reconcile", job_id=job.id)


# ── Leader election ───────────────────────────────────────────────────────────
#
# Every backend replica used to load every org's scheduled workflows into its
# own APScheduler, so each one fired once PER REPLICA (prod runs 2-10). The
# per-trigger `concurrency_policy == "skip"` check is a read-then-act race
# across replicas, not a guard against that.
#
# Fix: exactly one replica schedules, chosen by a session-level Postgres
# advisory lock. A session lock is released automatically when its connection
# dies, so a crashed leader needs no heartbeat table or lease expiry — the next
# retry simply succeeds. 0x4B42534348454431 is ASCII "KBSCHED1", picked to be
# greppable and to fit in a signed bigint.
_SCHEDULER_LOCK_KEY = 0x4B42534348454431

_leader_conn = None          # held open for as long as we are the leader
_leader_task: asyncio.Task | None = None


def is_leader() -> bool:
    return _leader_conn is not None


async def _acquire_leadership() -> bool:
    """Try to become the scheduling replica. Non-blocking."""
    global _leader_conn
    # The CONTROL engine, deliberately: the lock elects one scheduler for the
    # whole deployment, so it has to be taken somewhere every replica shares.
    # A shard engine would elect one leader per shard.
    from app.db.session import engine

    conn = await engine.connect()
    try:
        got = (await conn.execute(
            text("SELECT pg_try_advisory_lock(:k)"), {"k": _SCHEDULER_LOCK_KEY}
        )).scalar()
    except Exception as exc:
        logger.warning("scheduler: leader election failed", error=str(exc))
        await conn.close()
        return False

    if not got:
        await conn.close()
        return False

    _leader_conn = conn
    return True


async def _release_leadership() -> None:
    global _leader_conn
    conn, _leader_conn = _leader_conn, None
    if conn is None:
        return
    try:
        await conn.close()  # closing the connection releases the advisory lock
    except Exception:
        pass


async def _leader_loop() -> None:
    """Acquire leadership when free; run the scheduler only while we hold it."""
    retry = max(5, settings.SCHEDULER_LEADER_RETRY_SECONDS)
    while True:
        try:
            if not is_leader():
                if await _acquire_leadership():
                    await _start_scheduling()
            else:
                # Confirm the lock connection is still alive. If it dropped, the
                # lock is gone and another replica may already have taken over —
                # stand down so we can't double-fire alongside it.
                try:
                    await _leader_conn.execute(text("SELECT 1"))
                except Exception as exc:
                    logger.warning("scheduler: lost leadership", error=str(exc))
                    _stop_scheduling()
                    await _release_leadership()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never let the loop die
            logger.error("scheduler: leader loop error", error=str(exc))
        await asyncio.sleep(retry)


async def _start_scheduling() -> None:
    await reconcile()

    # Periodic job: auto-cancel runs stuck in "running"
    _scheduler.add_job(
        _cleanup_stuck_runs,
        trigger=IntervalTrigger(minutes=5),
        id="__stuck_run_cleanup__",
        replace_existing=True,
        misfire_grace_time=120,
    )
    # Periodic job: runs waiting on a runtime result that was lost, or on a
    # resume that died with a server restart
    _scheduler.add_job(
        _recover_workflow_jobs,
        trigger=IntervalTrigger(minutes=2),
        id="__workflow_job_recovery__",
        replace_existing=True,
        misfire_grace_time=60,
    )
    # Periodic job: pick up workflow/trigger edits made on other replicas
    _scheduler.add_job(
        reconcile,
        trigger=IntervalTrigger(seconds=max(10, settings.SCHEDULER_RECONCILE_SECONDS)),
        id="__reconcile__",
        replace_existing=True,
        misfire_grace_time=60,
    )

    # Nightly: every shared-table replica gets a full resync, so one that drifted
    # for any reason repairs itself (see share_sync_service).
    from app.services.share_sync_service import mark_all_for_reconcile
    _scheduler.add_job(
        mark_all_for_reconcile,
        trigger=IntervalTrigger(hours=24),
        id="__share_reconcile__",
        replace_existing=True,
        misfire_grace_time=3600,
    )

    if not _scheduler.running:
        _scheduler.start()
    logger.info("scheduler: started as leader", job_count=len(_scheduler.get_jobs()))


def _stop_scheduling() -> None:
    if _scheduler.running:
        _scheduler.shutdown(wait=False)


async def start(app=None) -> None:  # noqa: ARG001
    """Join the leader election. Only the winner actually schedules anything."""
    global _leader_task
    if not settings.SCHEDULER_ENABLED:
        logger.info("scheduler: disabled by SCHEDULER_ENABLED")
        return
    _leader_task = asyncio.create_task(_leader_loop())
    logger.info("scheduler: leader election started")


def stop() -> None:
    """Gracefully shut the scheduler down and give up leadership."""
    global _leader_task
    if _leader_task is not None:
        _leader_task.cancel()
        _leader_task = None
    _stop_scheduling()
    if is_leader():
        # Release promptly so a rolling deploy doesn't leave scheduling paused
        # for a retry interval. Best-effort: the lock dies with the connection
        # anyway when the process exits.
        asyncio.ensure_future(_release_leadership())
    logger.info("scheduler: stopped")
