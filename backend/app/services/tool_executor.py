"""Pure, DB-free executor for user-supplied tool code.

This module is the single source of truth for *how* a tool's Python is run. It
has **no** `app.*`, database, or encryption imports, so it can be vendored into
the standalone runtime image (see `runtime/Dockerfile`) and imported there as a
top-level module, while the backend imports it as `app.services.tool_executor`.

The caller is responsible for resolving secrets (the backend decrypts the app's
`WorkflowSecret`s; the runtime receives them pre-decrypted in the job payload)
and passing them in as a plain `{name: plaintext}` dict.

Trust model: tools are authored by platform admins (or AI-generated under admin
supervision), not by end users. There is no allow-list sandbox — tool code can
call `requests` / `httpx`, read files, etc. Treat it as service-user privileged.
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
import uuid as _uuid
import zlib
from typing import Any

from app.core.sandbox_datetime import datetime


class _SecretsBag:
    """Read-only dict-like wrapper over the app's decrypted secrets.

    Exposed to user-tool code as the `secrets` global. Supports both
    `secrets.get("NAME", default)` and `secrets["NAME"]`. `repr()` masks
    values so an accidental `print(secrets)` never leaks plaintext into
    logs — only the names are shown.
    """
    __slots__ = ("_values",)

    def __init__(self, values: dict[str, str]) -> None:
        object.__setattr__(self, "_values", values)

    def get(self, name: str, default: Any = None) -> Any:
        return self._values.get(name, default)

    def __getitem__(self, name: str) -> str:
        return self._values[name]

    def __contains__(self, name: str) -> bool:
        return name in self._values

    def __iter__(self):
        return iter(self._values)

    def keys(self):
        return self._values.keys()

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        names = ", ".join(repr(k) for k in self._values)
        return f"Secrets({names})"

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("secrets is read-only")


async def run(
    code: str,
    input_data: dict[str, Any],
    secrets: dict[str, str] | None = None,
    *,
    failed_secret_names: list[str] | None = None,
) -> dict[str, Any]:
    """Execute user-supplied tool code with full Python access.

    The user's code receives an `input` dict and is expected to assign its
    return value to a variable named `result`. `print()` output is captured.
    Secrets are exposed as the `secrets` global (a read-only `_SecretsBag`).

    Returns `{"result", "logs"}` on success and RAISES on failure, with the
    captured logs attached to the exception as `.logs`.
    """
    buf = io.StringIO()

    def _captured_print(*args, **kwargs) -> None:  # noqa: ANN001
        kwargs.setdefault("file", buf)
        print(*args, **kwargs)  # noqa: T201

    secrets_bag = _SecretsBag(secrets or {})
    # Surface decrypt failures into the user's captured log buffer so a
    # silently-missing secret doesn't manifest as a confusing `None` deep
    # inside their tool code (often shows up as a 401 from an HTTP call).
    for failed_name in failed_secret_names or []:
        print(  # noqa: T201
            f"[secrets] WARNING: failed to decrypt secret '{failed_name}'. "
            "Rotate it from App Settings → Secrets to fix.",
            file=buf,
        )

    # Synthetic per-execution module so user-defined classes (especially
    # @dataclass) have a real `cls.__module__` entry in sys.modules. Without
    # this, dataclasses' field-resolution machinery raises on lookups against
    # sys.modules[cls.__module__]. Each call gets a unique module name and
    # the entry is removed after exec so sys.modules doesn't accumulate.
    module_name = f"user_tool_{_uuid.uuid4().hex}"
    tool_module = types.ModuleType(module_name)
    namespace: dict[str, Any] = tool_module.__dict__
    namespace.update({
        "__builtins__": {**vars(builtins), "print": _captured_print},
        "__name__": module_name,
        "input": input_data,
        "result": None,
        "secrets": secrets_bag,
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
    })

    sys.modules[module_name] = tool_module
    try:
        compiled = compile(code, "<tool>", "exec")
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, exec, compiled, namespace)  # noqa: S102
    except Exception as exc:
        try:
            exc.logs = buf.getvalue()  # type: ignore[attr-defined]
        except Exception:
            pass
        raise
    finally:
        sys.modules.pop(module_name, None)

    return {"result": namespace.get("result"), "logs": buf.getvalue()}


async def run_python(
    code: str,
    record: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
    secrets: dict[str, str] | None = None,
    helpers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a workflow Python step's code in this process and return the
    (possibly mutated) `record` and `context`.

    Mirrors the backend's `python_action` namespace, including the pre-bound
    `cv2`/`numpy`/`np`/`FPDF` convenience globals (the runtime image installs the
    same libraries as the backend, so any module the backend can import is
    importable here too).

    `helpers` are extra callables merged into the namespace. The runtime passes
    HTTP-backed `query_table`/`get_record` here (they call the backend's runtime
    API rather than a direct DB connection), so workflow Python steps behave
    identically whether they run in-process or on a remote runtime.

    `{{secret:…}}` tokens are already substituted into `code` by the engine
    before it reaches here.

    Returns `{"record", "context", "logs"}`; RAISES on failure with `.logs`.
    """
    record = record if isinstance(record, dict) else {}
    context = context if isinstance(context, dict) else {}

    buf = io.StringIO()

    def _captured_print(*args, **kwargs) -> None:  # noqa: ANN001
        kwargs.setdefault("file", buf)
        print(*args, **kwargs)  # noqa: T201

    module_name = f"workflow_python_step_{_uuid.uuid4().hex}"
    step_module = types.ModuleType(module_name)
    namespace: dict[str, Any] = step_module.__dict__
    namespace.update({
        "__builtins__": {**vars(builtins), "print": _captured_print},
        "__name__": module_name,
        "record": record,
        "context": context,
        "secrets": _SecretsBag(secrets or {}),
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
    })
    # Convenience globals matching python_action. Bound when installed (the
    # runtime image installs the backend's deps); user code can also `import`
    # any other available module. Optional so the executor still imports in a
    # minimal env — not a capability limit.
    try:
        import cv2  # noqa: PLC0415
        namespace["cv2"] = cv2
    except Exception:
        pass
    try:
        import numpy as _np  # noqa: PLC0415
        namespace["numpy"] = _np
        namespace["np"] = _np
    except Exception:
        pass
    try:
        from fpdf import FPDF  # noqa: PLC0415
        namespace["FPDF"] = FPDF
    except Exception:
        pass

    # Caller-supplied helpers (e.g. the runtime's HTTP-backed query_table /
    # get_record). Last so they always win.
    if helpers:
        namespace.update(helpers)

    sys.modules[module_name] = step_module
    try:
        compiled = compile(code, "<workflow_python_step>", "exec")
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, exec, compiled, namespace)  # noqa: S102
    except Exception as exc:
        try:
            exc.logs = buf.getvalue()  # type: ignore[attr-defined]
        except Exception:
            pass
        raise
    finally:
        sys.modules.pop(module_name, None)

    return {"record": record, "context": context, "logs": buf.getvalue()}
