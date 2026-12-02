"""Offloaded workflow step tests — `tool_test_jobs` must accept their run id.

Testing one step from the workflow builder runs it under a `test-<uuid>` run id
(41 chars, `routes/workflows.py`) so it can never be mistaken for a real run.
When that step is a Python / tool step pinned to a runtime, the job is written
to `tool_test_jobs`, whose `run_id` used to be VARCHAR(36): the insert failed
with StringDataRightTruncationError and the test never reached the runtime.
"""
from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import Org
from app.models.user import User
from app.schemas.app import AppCreate
from app.services.app_service import AppService
from app.services.tool_test_service import ToolTestService


async def test_a_step_test_run_id_fits(db_session: AsyncSession):
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Step Test Org {uid}", slug=f"step-test-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"step-test-{uid}@example.com",
                hashed_password="x", full_name="Step Tester")
    db_session.add_all([org, user])
    await db_session.flush()
    app_row = await AppService(db_session).create_app(
        org.id, AppCreate(name=f"Step Test App {uid}"), creator_user_id=user.id
    )

    run_id = f"test-{uuid.uuid4()}"  # what the step-test endpoint builds
    assert len(run_id) == 41

    job = await ToolTestService(db_session).enqueue(
        app_id=app_row.id, tool_id=None, runtime_id=None,
        code="result = {'ok': True}", input_data={}, requested_by=user.id,
        purpose="workflow", exec_mode="python", run_id=run_id,
        workflow_id=str(uuid.uuid4()), result_key="pending",
        context_snapshot={}, record_snapshot={},
    )
    assert job.run_id == run_id


# ── A step test waits for the runtime ────────────────────────────────────────
#
# A step pinned to a runtime only queues a job; the Debug panel used to report
# "success" right there, before the code had run. `finish_offloaded_step` waits
# for the job and reports what the step actually did. These play the runtime by
# finishing the job from another session, as its POST /result would.

import asyncio

import pytest

from app.models.tool_test_job import ToolTestJob


@pytest.fixture
def fresh_sessions(monkeypatch):
    """`await_result` polls through the module's AsyncSessionLocal; point it at
    the test engine, like the rest of the app (see conftest)."""
    import app.db.session as _session
    import app.services.tool_test_service as _svc

    monkeypatch.setattr(_svc, "AsyncSessionLocal", _session.AsyncSessionLocal)
    return _session.AsyncSessionLocal


async def _queued_step_job(db: AsyncSession, *, exec_mode: str, result_key: str | None = None) -> ToolTestJob:
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Offload Org {uid}", slug=f"offload-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"offload-{uid}@example.com",
                hashed_password="x", full_name="Offload Tester")
    db.add_all([org, user])
    await db.flush()
    app_row = await AppService(db).create_app(
        org.id, AppCreate(name=f"Offload App {uid}"), creator_user_id=user.id
    )
    return await ToolTestService(db).enqueue(
        app_id=app_row.id, tool_id=None, runtime_id=None,
        code="context['invoices'] = [1, 2]", input_data={}, requested_by=user.id,
        purpose="workflow", exec_mode=exec_mode, run_id=f"test-{uuid.uuid4()}",
        workflow_id=str(uuid.uuid4()), result_key=result_key,
        context_snapshot={"record_number": 58054}, record_snapshot={},
    )


async def _runtime_finishes(sessionmaker, job_id: str, **values) -> None:
    await asyncio.sleep(0.6)
    async with sessionmaker() as s:
        job = await s.get(ToolTestJob, job_id)
        for k, v in values.items():
            setattr(job, k, v)
        await s.commit()


async def test_a_python_step_test_reports_what_the_runtime_returned(db_session, fresh_sessions):
    job = await _queued_step_job(db_session, exec_mode="python")
    context = {"_app_id": job.app_id, "record_number": 58054}
    runtime = asyncio.create_task(_runtime_finishes(
        fresh_sessions, job.id, status="done", logs="1 row", duration_ms=412,
        result={"value": {"record": {}, "context": {"record_number": 58054, "invoices": [1, 2]}}},
    ))
    finished = await ToolTestService(db_session).finish_offloaded_step(job.id, context, timeout=10)
    await runtime
    assert finished["state"] == "done"
    assert finished["output"] == {"invoices": [1, 2]}, "only what the step added or changed"
    assert finished["logs"] == "1 row"


async def test_a_tool_step_test_reports_its_result_key(db_session, fresh_sessions):
    job = await _queued_step_job(db_session, exec_mode="tool", result_key="pending")
    runtime = asyncio.create_task(_runtime_finishes(
        fresh_sessions, job.id, status="done", result={"value": {"ok": True, "count": 1}},
    ))
    finished = await ToolTestService(db_session).finish_offloaded_step(job.id, {}, timeout=10)
    await runtime
    assert finished["output"] == {"pending": {"ok": True, "count": 1}}


async def test_a_step_that_fails_on_the_runtime_reports_the_error(db_session, fresh_sessions):
    job = await _queued_step_job(db_session, exec_mode="python")
    runtime = asyncio.create_task(_runtime_finishes(
        fresh_sessions, job.id, status="failed", error="Login failed for user 'svc'.", logs="connecting",
    ))
    finished = await ToolTestService(db_session).finish_offloaded_step(job.id, {}, timeout=10)
    await runtime
    assert finished["state"] == "failed"
    assert finished["error"] == "Login failed for user 'svc'."


async def test_a_runtime_that_never_answers_is_reported_as_a_timeout(db_session, fresh_sessions):
    job = await _queued_step_job(db_session, exec_mode="python")
    finished = await ToolTestService(db_session).finish_offloaded_step(job.id, {}, timeout=1)
    assert finished["state"] == "timeout"
