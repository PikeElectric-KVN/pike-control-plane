"""Pike Workflow Runtime — standalone process.

Install on Windows with the one-line command on Org → Runtimes ("Install on
Windows"), which downloads this file as part of the package the backend serves
(see `app/services/runtime_package.py` and `install.ps1` beside this file).

Polls the Pike backend for queued workflow jobs and delegates execution back to
the backend via the runtime API.  No database access is required — the backend
runs the workflow engine and persists all results.

Required environment variables:
  PIKE_API_URL       Base URL of the Pike backend  (e.g. https://api.pike.com/api/v1)
  PIKE_RUNTIME_KEY   Runtime API key               (pk_rt_...)

Optional:
  POLL_INTERVAL      Seconds between queue polls   (default: 2)
  BATCH_SIZE         Jobs claimed per poll cycle   (default: 10)
  HEARTBEAT_INTERVAL Seconds between heartbeats    (default: 30)
  RESULT_RETRY_FOR   Seconds to keep retrying a job result (default: 3300)
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from pathlib import Path

import httpx

# The pure tool executor (DB-free) ships next to main.py in an installed runtime
# (the Docker image, or the package `install.ps1` downloads — both put
# `app/core/sandbox_datetime.py` beside it too). Run straight from a checkout
# (backend/app/runtime_package/main.py), import it from the backend instead.
try:
    import tool_executor
except ImportError:  # pragma: no cover - dev convenience
    _backend = Path(__file__).resolve().parents[2]          # …/backend
    sys.path.insert(0, str(_backend / "app" / "services"))  # tool_executor
    sys.path.insert(0, str(_backend))                       # app.core.sandbox_datetime
    import tool_executor

# Load .env from the runtime directory (dev convenience — no-op in prod where env vars are injected)
_env_file = Path(__file__).resolve().parent / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _, _v = _line.partition("=")
            os.environ.setdefault(_k.strip(), _v.strip())

logger = logging.getLogger("pike.runtime")

PIKE_API_URL: str = os.environ["PIKE_API_URL"].rstrip("/")
PIKE_RUNTIME_KEY: str = os.environ["PIKE_RUNTIME_KEY"]
POLL_INTERVAL: int = int(os.getenv("POLL_INTERVAL", "2"))
BATCH_SIZE: int = int(os.getenv("BATCH_SIZE", "10"))
HEARTBEAT_INTERVAL: int = int(os.getenv("HEARTBEAT_INTERVAL", "30"))
# How long to keep trying to deliver a job's result before giving up.
RESULT_RETRY_FOR: int = int(os.getenv("RESULT_RETRY_FOR", "3300"))

_HEADERS = {"Authorization": f"Bearer {PIKE_RUNTIME_KEY}"}
_last_heartbeat: float = 0.0


async def _heartbeat(client: httpx.AsyncClient) -> None:
    global _last_heartbeat
    now = time.monotonic()
    if now - _last_heartbeat < HEARTBEAT_INTERVAL:
        return
    try:
        r = await client.post(f"{PIKE_API_URL}/runtime/heartbeat", headers=_HEADERS, timeout=5)
        r.raise_for_status()
        _last_heartbeat = now
        logger.info("runtime: heartbeat ok")
    except Exception as exc:
        logger.warning("runtime: heartbeat failed: %s", exc)


async def _claim_jobs(client: httpx.AsyncClient) -> list[dict]:
    try:
        r = await client.get(
            f"{PIKE_API_URL}/runtime/queue",
            headers=_HEADERS,
            params={"limit": BATCH_SIZE},
            timeout=10,
        )
        r.raise_for_status()
        return r.json().get("items", [])
    except Exception as exc:
        logger.error("runtime: claim failed: %s", exc)
        return []


async def _claim_tool_tests(client: httpx.AsyncClient) -> list[dict]:
    try:
        r = await client.get(
            f"{PIKE_API_URL}/runtime/tool-tests",
            headers=_HEADERS,
            params={"limit": BATCH_SIZE},
            timeout=10,
        )
        r.raise_for_status()
        return r.json().get("items", [])
    except Exception as exc:
        logger.error("runtime: claim tool-tests failed: %s", exc)
        return []


async def _run_one(client: httpx.AsyncClient, job: dict) -> None:
    job_id: str = job["id"]
    try:
        r = await client.post(
            f"{PIKE_API_URL}/runtime/jobs/{job_id}/execute",
            headers=_HEADERS,
            timeout=120,
        )
        r.raise_for_status()
        result = r.json()
        if result.get("status") == "failed":
            logger.error("runtime: job failed: %s error=%s", job_id, result.get("error"))
        else:
            logger.info("runtime: job done: %s", job_id)
    except Exception as exc:
        logger.error("runtime: execute request failed: %s %s", job_id, exc)


def _python_step_helpers(app_id: str) -> dict:
    """Build `query_table` / `get_record` for an offloaded Python step.

    They read app data through the backend's runtime API (not a direct DB
    connection), so DB-backed steps work the same on a remote runtime as they do
    in-process. Synchronous on purpose: the user's code runs on a worker thread,
    so a blocking HTTP call here is fine.
    """
    def query_table(
        table: str,
        *,
        filter_col: str | None = None,
        filter_val: str | None = None,
        limit: int = 100,
        offset: int = 0,
        sort_col: str | None = None,
        sort_dir: str = "asc",
    ) -> list[dict]:
        params = {"table": table, "limit": limit, "offset": offset, "sort_dir": sort_dir}
        if filter_col is not None:
            params["filter_col"] = filter_col
        if filter_val is not None:
            params["filter_val"] = filter_val
        if sort_col is not None:
            params["sort_col"] = sort_col
        r = httpx.get(
            f"{PIKE_API_URL}/runtime/apps/{app_id}/query-table",
            headers=_HEADERS, params=params, timeout=30,
        )
        r.raise_for_status()
        return r.json().get("items", [])

    def get_record(table: str, record_id: str) -> dict | None:
        rows = query_table(table, filter_col="id", filter_val=record_id, limit=1)
        return rows[0] if rows else None

    return {"query_table": query_table, "get_record": get_record}


async def _run_tool_test(client: httpx.AsyncClient, job: dict) -> None:
    """Execute a claimed tool-exec job IN THIS PROCESS, then POST the result back.

    This is the whole point of a runtime: the tool's Python (and any HTTP calls
    it makes) run on this worker's network, not the backend's. The claim payload
    carries the code and the app's already-decrypted secrets.
    """
    job_id: str = job["id"]
    started = time.monotonic()
    status, value, logs, error = "done", None, "", None
    try:
        if job.get("exec_mode") == "python":
            # Workflow Python step: inject record/context + API-backed DB helpers,
            # return record/context mutated.
            outcome = await tool_executor.run_python(
                job.get("code") or "",
                job.get("record") or {},
                job.get("context") or {},
                job.get("secrets") or {},
                helpers=_python_step_helpers(job.get("app_id") or ""),
            )
            value = {"record": outcome["record"], "context": outcome["context"]}
            logs = outcome["logs"]
        else:
            outcome = await tool_executor.run(
                job.get("code") or "",
                job.get("input") or {},
                job.get("secrets") or {},
            )
            value, logs = outcome["result"], outcome["logs"]
    except Exception as exc:
        status = "failed"
        error = str(exc)
        logs = getattr(exc, "logs", "") or ""
        logger.error("runtime: tool job failed: %s %s", job_id, exc)

    duration_ms = int((time.monotonic() - started) * 1000)
    _deliver_in_background(client, job_id, {
        "status": status,
        "result": value,
        "logs": logs,
        "error": error,
        "duration_ms": duration_ms,
    })


# Results still being delivered. Kept so the loop doesn't drop the tasks.
_deliveries: set[asyncio.Task] = set()


def _deliver_in_background(client: httpx.AsyncClient, job_id: str, body: dict) -> None:
    task = asyncio.create_task(_deliver_result(client, job_id, body))
    _deliveries.add(task)
    task.add_done_callback(_deliveries.discard)


async def _deliver_result(client: httpx.AsyncClient, job_id: str, body: dict) -> None:
    """POST a job's result until the backend has it.

    The code has already run — a database insert can't be taken back — so a
    result lost to a dropped connection left its workflow run waiting for good.
    Retrying is safe: the backend records a result once and answers a repeat
    with "not_found". Gives up after RESULT_RETRY_FOR, about when the backend
    times the job out (tool_test_service.RESULT_TIMEOUT).
    """
    url = f"{PIKE_API_URL}/runtime/tool-tests/{job_id}/result"
    deadline = time.monotonic() + RESULT_RETRY_FOR
    delay, attempt = 2.0, 0
    while True:
        attempt += 1
        try:
            r = await client.post(url, headers=_HEADERS, json=body, timeout=30)
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status()  # a 4xx won't change on retry
                if attempt > 1 and _answer(r) == "not_found":
                    # An earlier attempt got through after all, or the
                    # backend stopped waiting for this job.
                    logger.info("runtime: tool job %s: result already recorded or no longer expected", job_id)
                else:
                    logger.info("runtime: tool job %s: %s", job_id, body["status"])
                return
            problem = f"HTTP {r.status_code}"
        except httpx.HTTPStatusError as exc:
            logger.error("runtime: tool job result rejected: %s %s", job_id, exc)
            return
        except httpx.TransportError as exc:  # timeout, dropped connection, DNS
            problem = f"{type(exc).__name__}: {exc}"
        if time.monotonic() + delay > deadline:
            logger.error(
                "runtime: tool job result NOT delivered after %d attempts, giving up: %s %s",
                attempt, job_id, problem,
            )
            return
        logger.warning(
            "runtime: tool job result POST failed (attempt %d), retrying in %.0fs: %s %s",
            attempt, delay, job_id, problem,
        )
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60.0)


def _answer(r: httpx.Response) -> str | None:
    try:
        return (r.json() or {}).get("status")
    except ValueError:
        return None


async def _go_offline(client: httpx.AsyncClient) -> None:
    try:
        await client.post(f"{PIKE_API_URL}/runtime/offline", headers=_HEADERS, timeout=5)
        logger.info("runtime: marked offline")
    except Exception as exc:
        logger.warning("runtime: offline signal failed: %s", exc)


async def run() -> None:
    logger.info("pike runtime: starting, api=%s", PIKE_API_URL)
    async with httpx.AsyncClient() as client:
        try:
            while True:
                await _heartbeat(client)

                jobs = await _claim_jobs(client)
                if jobs:
                    logger.info("runtime: executing batch, count=%d", len(jobs))
                    await asyncio.gather(*[_run_one(client, j) for j in jobs], return_exceptions=True)

                tool_tests = await _claim_tool_tests(client)
                if tool_tests:
                    logger.info("runtime: tool-test batch, count=%d", len(tool_tests))
                    await asyncio.gather(*[_run_tool_test(client, j) for j in tool_tests], return_exceptions=True)

                await asyncio.sleep(POLL_INTERVAL)
        finally:
            await _go_offline(client)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
