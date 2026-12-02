"""The Windows runtime package and installer the backend serves.

Org admins install a runtime on a Windows server with ONE command (Org →
Runtimes → "Install on Windows"):

    irm '<backend>/api/v1/runtime/install.ps1' | iex; Install-PikeRuntime -Key 'pk_rt_…'

`install.ps1` (public — it holds no secret; the key is the caller's) downloads
`package.zip` with the runtime key. The package is built from THIS backend's
own files, so a runtime always runs the executor its backend runs:

    main.py                       the runtime   (app/runtime_package/main.py)
    run.cmd                       keeps it running; started by the scheduled task
    requirements.txt              the runtime's libraries (not the backend's stack)
    tool_executor.py              how tool / workflow-Python code runs (app/services)
    app/core/sandbox_datetime.py  the executor's frozen-clock datetime
"""
from __future__ import annotations

import io
import zipfile
from functools import lru_cache
from pathlib import Path

from app.core.config import settings

_APP = Path(__file__).resolve().parents[1]          # …/app
_PKG = _APP / "runtime_package"
PLACEHOLDER = "__PIKE_API_URL__"

# (path inside the zip, source file, force Windows line endings)
_FILES = (
    ("main.py", _PKG / "main.py", False),
    ("run.cmd", _PKG / "run.cmd", True),
    ("requirements.txt", _PKG / "requirements.txt", False),
    ("tool_executor.py", _APP / "services" / "tool_executor.py", False),
    ("app/core/sandbox_datetime.py", _APP / "core" / "sandbox_datetime.py", False),
)


def public_api_url(scheme: str | None, host: str | None) -> str:
    """This backend's public API base, for the installer to call back.

    `BACKEND_URL` is set to the backend's own public address in every deployed
    environment (infra/main.bicep). Locally it is the localhost default, so fall
    back to the address the request came in on."""
    base = (settings.BACKEND_URL or "").rstrip("/")
    if (not base or "localhost" in base or "127.0.0.1" in base) and host:
        base = f"{scheme or 'https'}://{host}"
    return f"{base}/api/v1"


def install_script(api_url: str) -> str:
    text = (_PKG / "install.ps1").read_text(encoding="utf-8")
    # The URL lands inside a single-quoted PowerShell string; a quote in it
    # would end the string, so refuse rather than escape.
    if "'" in api_url:
        raise ValueError("API URL contains a quote")
    return text.replace(PLACEHOLDER, api_url)


def _crlf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


@lru_cache(maxsize=1)
def package_zip() -> bytes:
    """The runtime package. Built once per process — its sources only change
    with a deploy."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for arcname, src, crlf in _FILES:
            data = src.read_bytes()
            zf.writestr(arcname, _crlf(data) if crlf else data)
    return buf.getvalue()
