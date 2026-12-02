"""Module: installing a runtime on Windows with one command.

Org → Runtimes shows `irm '<backend>/api/v1/runtime/install.ps1' | iex;
Install-PikeRuntime -Key 'pk_rt_…'`. The script is public and carries this
backend's address; the package it downloads needs the runtime key and must be
laid out so `main.py` runs as-is — the layout people got wrong by hand.
"""
from __future__ import annotations

import io
import re
import subprocess
import sys
import zipfile

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def runtime_key(admin: Api, org) -> str:
    created = await admin.ok("POST", f"/orgs/{org['id']}/runtimes", 201, json={"name": unique("win")})
    return created["key"]


async def test_the_installer_is_public_and_names_this_backend(test_client):
    r = await test_client.get("/api/v1/runtime/install.ps1")
    assert r.status_code == 200, r.text
    script = r.text
    assert "function Install-PikeRuntime" in script and "function Uninstall-PikeRuntime" in script
    assert "__PIKE_API_URL__" not in script
    assert "$script:PikeDefaultApiUrl = 'http://test/api/v1'" in script  # local: the request's own address
    assert not re.search(r"pk_rt_[0-9a-f]{16,}", script)  # carries no real key


async def test_the_package_needs_a_runtime_key(test_client):
    assert (await test_client.get("/api/v1/runtime/package.zip")).status_code == 401
    r = await test_client.get("/api/v1/runtime/package.zip", headers={"Authorization": "Bearer pk_rt_nope"})
    assert r.status_code == 401


async def test_the_package_runs_as_shipped(test_client, runtime_key, tmp_path):
    r = await test_client.get("/api/v1/runtime/package.zip", headers={"Authorization": f"Bearer {runtime_key}"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip", r.text
    zf = zipfile.ZipFile(io.BytesIO(r.content))
    assert set(zf.namelist()) == {
        "main.py", "run.cmd", "requirements.txt", "tool_executor.py", "app/core/sandbox_datetime.py",
    }
    assert b"\r\n" in zf.read("run.cmd") and b"\n" not in zf.read("run.cmd").replace(b"\r\n", b"")
    pkgs = {
        re.split(r"[<>=\[ ]", line.strip(), maxsplit=1)[0].lower()
        for line in zf.read("requirements.txt").decode().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert "httpx" in pkgs and not pkgs & {"fastapi", "sqlalchemy", "asyncpg", "alembic", "uvicorn"}

    # Extracted exactly as install.ps1 does, the executor imports from the package
    # alone — no backend checkout on the path.
    zf.extractall(tmp_path)
    probe = subprocess.run(
        [sys.executable, "-I", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); import tool_executor; "
         "from app.core.sandbox_datetime import datetime; print('ok')", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path, timeout=60,
    )
    assert probe.returncode == 0 and probe.stdout.strip() == "ok", probe.stderr
