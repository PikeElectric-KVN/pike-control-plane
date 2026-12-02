"""Uncaught exceptions must reach the browser as readable JSON errors.

Starlette turns an uncaught exception into a 500 in its OUTERMOST middleware,
outside CORS — so the response had no CORS headers, the browser hid it, and
the app reported "you're offline" for a server error.
`CatchUnhandledMiddleware` (registered inside CORS) fixes that.
"""
from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.middleware.logging import CatchUnhandledMiddleware

pytestmark = pytest.mark.asyncio


async def test_an_uncaught_error_keeps_cors_headers():
    app = FastAPI()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaboom")

    app.add_middleware(CatchUnhandledMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:3000"], allow_methods=["*"], allow_headers=["*"])

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.get("/boom", headers={"Origin": "http://localhost:3000"})

    assert r.status_code == 500
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
    err = r.json()["error"]
    assert err["code"] == "INTERNAL_ERROR"
    assert err["ref"] and err["ref"] in err["message"]
    assert "kaboom" not in r.text, "exception text must not reach the client"
    assert "RuntimeError" not in r.text
