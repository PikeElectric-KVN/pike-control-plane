"""The runtime keeps a job's result until the backend has it — `runtime/main.py`.

It used to POST a result once and log the failure: the code had already run
(an invoice's lines were in SQL Server) but the workflow run never heard, and
sat at 'wait_for_tool' for good. Its connection to the backend drops about 20
times an hour, so on a long run this was a matter of when.

Loads runtime/main.py from the repo root; in the docker test container, mount
it: `-v "$PWD/runtime:/runtime:ro"`.
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import httpx
import pytest

_MAIN = next(
    (p / "runtime" / "main.py" for p in Path(__file__).resolve().parents
     if (p / "runtime" / "main.py").is_file()),
    None,
)
pytestmark = pytest.mark.skipif(_MAIN is None, reason="runtime/main.py not available here")

URL = "https://pike.test/api/v1"


@pytest.fixture
def rt(monkeypatch):
    monkeypatch.setenv("PIKE_API_URL", URL)
    monkeypatch.setenv("PIKE_RUNTIME_KEY", "pk_rt_test")
    from app.services import tool_executor
    monkeypatch.setitem(sys.modules, "tool_executor", tool_executor)
    spec = importlib.util.spec_from_file_location("pike_runtime_main", _MAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async def no_wait(_seconds):
        return None
    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    return module


def _client(answers: list):
    """Answers each POST with the next item: an exception to raise, or a
    (status, json) response."""
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), calls


BODY = {"status": "done", "result": {"rows": 6}, "logs": "", "error": None, "duration_ms": 900}


async def test_a_dropped_connection_is_retried_until_the_result_lands(rt):
    client, calls = _client([
        httpx.RemoteProtocolError("Server disconnected without sending a response."),
        httpx.ConnectError("[Errno -3] Temporary failure in name resolution"),
        httpx.ReadTimeout(""),
        (200, {"status": "done"}),
    ])
    async with client:
        await rt._deliver_result(client, "job-1", BODY)
    assert len(calls) == 4
    assert all(c.url == f"{URL}/runtime/tool-tests/job-1/result" for c in calls)


async def test_a_server_error_is_retried(rt):
    client, calls = _client([(502, {}), (503, {}), (200, {"status": "done"})])
    async with client:
        await rt._deliver_result(client, "job-1", BODY)
    assert len(calls) == 3


async def test_a_repeat_the_backend_already_has_stops_the_retries(rt, caplog):
    """The first POST got through but its answer was lost — the retry is told
    "not_found" and must stop, not go on retrying."""
    client, calls = _client([httpx.ReadTimeout(""), (200, {"status": "not_found"})])
    with caplog.at_level("INFO", logger="pike.runtime"):
        async with client:
            await rt._deliver_result(client, "job-1", BODY)
    assert len(calls) == 2
    assert "already recorded" in caplog.text


async def test_a_rejected_result_is_not_retried(rt):
    client, calls = _client([(401, {"detail": "bad key"})])
    async with client:
        await rt._deliver_result(client, "job-1", BODY)
    assert len(calls) == 1


async def test_it_gives_up_once_the_backend_has_stopped_waiting(rt, monkeypatch, caplog):
    monkeypatch.setattr(rt, "RESULT_RETRY_FOR", 0)
    client, calls = _client([httpx.ConnectError("down")])
    async with client:
        await rt._deliver_result(client, "job-1", BODY)
    assert len(calls) == 1
    assert "NOT delivered" in caplog.text


async def test_delivery_does_not_hold_up_the_next_job(rt):
    """Retrying runs beside the poll loop, so other jobs keep being picked up."""
    release = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await release.wait()
        return httpx.Response(200, json={"status": "done"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        rt._deliver_in_background(client, "job-1", BODY)
        assert len(rt._deliveries) == 1
        release.set()
        await asyncio.gather(*list(rt._deliveries))
    assert not rt._deliveries
