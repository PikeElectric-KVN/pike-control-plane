"""Python action — executes user-supplied code with full Python access.

Available in user code:
  record       – dict with current record fields
  context      – shared dict between steps (read/write)
  query_table  – function: list records from any table in this app
  get_record   – function: fetch one record by id
  FPDF         – fpdf2 FPDF class for PDF generation
  cv2, np, io, dataclasses, base64, re, json, datetime, math, random, string,
  collections, itertools, functools, zlib, struct – pre-bound for convenience.
  Any other importable module is also available via `import …`.

Trust model: workflow steps are authored by platform admins, not end users.
The sandbox of allowed builtins / restricted imports / wrapped open() was
removed — step code now runs with full builtins, unrestricted imports, and
real open(). Treat this surface as service-user privileged.
"""
from __future__ import annotations

import asyncio
import base64
import builtins
import collections
import dataclasses
import functools
import io
import itertools
import json
import math
import random
import re
import string
import struct
import sys
import time
import types
import uuid
import zlib

import cv2
import numpy as np
from fpdf import FPDF

from app.workflow.loop_state import snapshot_context
from app.core.logger import get_logger
from app.core.sandbox_datetime import datetime

logger = get_logger(__name__)


async def _query_table_async(
    table_name_or_id: str,
    app_id: str,
    *,
    filter_col: str | None,
    filter_val: str | None,
    limit: int,
    offset: int,
    sort_col: str | None,
    sort_dir: str,
) -> list[dict]:
    """Resolve a table by id-or-name within this workflow's app, then list records.

    Runs on its own fresh session so it never contends with the workflow
    engine's session. Bypasses row-level security — workflows always run as the
    system, not as the triggering user.

    `control_session`, not `AsyncSessionLocal`: `list_records` reads the physical
    table on the org's shard through a data session hung off this one. The read
    commits nothing, but a bare session would leave that shard connection open
    for good — one leaked per `query_table()` call in user code.
    """
    from sqlalchemy import select, or_
    import uuid as _uuid
    from app.db.routing import control_session
    from app.models.app import App
    from app.models.table import Table
    from app.services.record_service import RecordService

    async with control_session() as q_db:
        try:
            _uuid.UUID(table_name_or_id)
            table_id = table_name_or_id
        except (ValueError, AttributeError, TypeError):
            # Resolve across the org: tables are org-wide, so a workflow may
            # legitimately query a table another app built. `name` is unique per
            # org (see TableService.create_table) but `display_name` is not, so
            # order an exact name match first to keep the pick deterministic.
            row = (await q_db.execute(
                select(Table.id).where(
                    Table.org_id == select(App.org_id).where(App.id == app_id).scalar_subquery(),
                    or_(
                        Table.name.ilike(table_name_or_id),
                        Table.display_name.ilike(table_name_or_id),
                    ),
                ).order_by(
                    ~Table.name.ilike(table_name_or_id), Table.name, Table.id
                )
            )).first()
            if not row:
                raise ValueError(f"Table {table_name_or_id!r} not found in this organization")
            table_id = row[0]

        rows, _total = await RecordService(q_db, acting_app_id=app_id).list_records(
            table_id=table_id, offset=offset, limit=limit,
            filter_col=filter_col, filter_val=filter_val,
            sort_col=sort_col, sort_dir=sort_dir,
        )
        return rows


async def python_action(action_config: dict, record: dict, context: dict, db) -> dict:
    """Execute user-supplied Python code with access to record and context.

    Returns a dict with:
      logs   – everything printed via print() during execution
      output – any keys set on context during this step (captured by engine)
    """
    code = action_config.get("code", "").strip()
    if not code:
        return {"logs": ""}

    # Per-node runtime: Auto (no runtime_id) runs inline below with full DB
    # helpers; a named runtime executes the code on that worker. We offload by
    # suspending the run (the __pause__ machinery) and enqueuing a python job
    # carrying record + context; the runtime returns them mutated, which resumes
    # the run (resume_after_tool). query_table/get_record/cv2/np/FPDF are NOT
    # available on a runtime — code needing them must stay on Auto.
    runtime_id = (action_config.get("runtime_id") or "").strip()
    if runtime_id:
        from sqlalchemy import select as _select
        from app.models.runtime import Runtime
        from app.services.tool_test_service import ToolTestService

        runtime = (
            await db.execute(_select(Runtime).where(Runtime.id == runtime_id))
        ).scalar_one_or_none()
        if runtime is None:
            raise RuntimeError("Python step: selected runtime no longer exists")
        if runtime.status != "online":
            raise RuntimeError(
                f"Python step: runtime '{runtime.name}' is offline. "
                "Start the runtime worker, or set this node's runtime to Auto."
            )

        job = await ToolTestService(db).enqueue(
            app_id=context.get("_app_id", ""),
            tool_id=None,
            runtime_id=runtime_id,
            code=code,
            input_data={},
            requested_by=None,
            purpose="workflow",
            exec_mode="python",
            run_id=context.get("_run_id"),
            step_id=context.get("_current_step_id"),
            workflow_id=context.get("_workflow_id"),
            resume_step_id=context.get("_next_step_id"),
            context_snapshot=snapshot_context(context),  # incl. loop position — see loop_state.py
            record_snapshot=record,
        )
        logger.info("python_action: offloaded to runtime", runtime=runtime.name, job_id=job.id)
        return {
            "__pause__": "wait_for_tool",
            "tool_job_id": job.id,
            "logs": f"Python step dispatched to runtime '{runtime.name}', awaiting result.",
        }

    # Capture print() output per-execution via a StringIO buffer
    buf = io.StringIO()

    def _captured_print(*args, **kwargs) -> None:
        kwargs.setdefault("file", buf)
        print(*args, **kwargs)  # noqa: T201

    # Bridge: the user's code runs on a worker thread, but RecordService is
    # async. Capture the running event loop now so query_table() can dispatch
    # coroutines back to it from the worker thread.
    main_loop = asyncio.get_running_loop()
    app_id = context.get("_app_id", "")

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
        """Query records from a table in this app.

        `table` is the table's name (case-insensitive) or its UUID. Returns
        a list of record dicts. Bypasses row-level security (workflow context).

        Example:
            poles = query_table("poles", filter_col="status", filter_val="active", limit=500)
            for p in poles:
                print(p["pole_number"])
        """
        coro = _query_table_async(
            table, app_id,
            filter_col=filter_col, filter_val=filter_val,
            limit=limit, offset=offset, sort_col=sort_col, sort_dir=sort_dir,
        )
        return asyncio.run_coroutine_threadsafe(coro, main_loop).result(timeout=30)

    def get_record(table: str, record_id: str) -> dict | None:
        """Fetch a single record by id from a table in this app. Returns the
        record dict or None if not found."""
        rows = query_table(table, filter_col="id", filter_val=record_id, limit=1)
        return rows[0] if rows else None

    # Build a synthetic per-execution module so user-defined classes have a
    # real `cls.__module__` entry in sys.modules. dataclasses (and typing-
    # related machinery) does `sys.modules[cls.__module__].__dict__` lookups
    # to resolve annotations / forward refs, which fails without it. Each
    # call gets a unique module name and the entry is removed after exec so
    # sys.modules doesn't accumulate.
    module_name = f"workflow_python_step_{uuid.uuid4().hex}"
    sandbox_module = types.ModuleType(module_name)
    namespace: dict = sandbox_module.__dict__
    # Full Python builtins, with print() overridden to capture stdout into
    # the per-step log buffer. Imports go through the real __import__ — any
    # module installed in the backend's venv is fair game. open() is the
    # real builtin — unrestricted filesystem access.
    namespace.update({
        "__builtins__": {**vars(builtins), "print": _captured_print},
        "__name__": module_name,
        "record": record,
        "context": context,
        "query_table": query_table,
        "get_record": get_record,
        "base64": base64,
        "re": re,
        "io": io,
        "json": json,
        "datetime": datetime,
        "math": math,
        "random": random,
        "string": string,
        "time": time,
        "collections": collections,
        "dataclasses": dataclasses,
        "itertools": itertools,
        "functools": functools,
        "zlib": zlib,
        "struct": struct,
        "cv2": cv2,
        "numpy": np,
        "np": np,
        "FPDF": FPDF,
    })

    sys.modules[module_name] = sandbox_module
    try:
        compiled = compile(code, "<workflow_python_step>", "exec")
        # Run in a thread pool so blocking user code (time.sleep, loops, etc.)
        # does not freeze the event loop and lets HTTP requests keep processing.
        await main_loop.run_in_executor(None, exec, compiled, namespace)  # noqa: S102
    except Exception as exc:
        # Attach the print output captured up to the failure point so callers
        # (test-step endpoint, workflow engine) can surface partial logs
        # alongside the error — without this, any print() before the failing
        # line is silently dropped and users can't see "the script printed X,
        # then crashed on Y".
        try:
            exc.logs = buf.getvalue()  # type: ignore[attr-defined]
        except Exception:
            pass  # built-in exceptions on locked C types can't accept attrs
        logger.error("python_action: execution error", error=str(exc))
        raise
    finally:
        sys.modules.pop(module_name, None)
        captured = buf.getvalue()

    return {"logs": captured}
