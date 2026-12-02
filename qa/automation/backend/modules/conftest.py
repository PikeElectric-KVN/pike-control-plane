"""Shared scaffolding for the per-module API suites.

Every file under `modules/` targets exactly one router in
`backend/app/api/routes/` and drives it over HTTP through the ASGI transport.
The fixtures here exist so those files can say what they are testing instead of
re-deriving a tenant on every test.

Isolation model
---------------
These suites commit real DDL (each app gets a Postgres schema, each table a
physical table) into the shared `pike_test` database, so nothing here is
rollback-isolated. Every fixture-built resource is therefore given a
uuid-suffixed name: two tests that both create a "Customers" table must not
collide, and a leaked row from an earlier run must not be mistaken for this
run's. Assertions are written to be insensitive to pre-existing rows — list
endpoints are checked for *containment* of the id under test, never for an
exact total — because a shared database cannot promise an empty table.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text

API = "/api/v1"


def unique(prefix: str) -> str:
    """A name no other test (or earlier run) can collide with."""
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Api:
    """Thin authenticated wrapper over the ASGI client.

    Two things it adds over using `AsyncClient` directly:

    * the auth header is attached once, so a test that forgets it cannot
      accidentally assert a 401 as if it were the behaviour under test;
    * `ok()` asserts the status and returns the decoded body, which keeps the
      happy path to one line and puts the response body in the failure message
      — a bare `assert r.status_code == 201` tells you nothing about *why*
      the server said 422.
    """

    def __init__(self, client: AsyncClient, headers: dict[str, str], user: dict[str, Any]):
        self.client = client
        self.headers = headers
        self.user = user

    @property
    def user_id(self) -> str:
        return self.user["id"]

    async def request(self, method: str, url: str, **kw):
        headers = {**self.headers, **kw.pop("headers", {})}
        return await self.client.request(method, f"{API}{url}", headers=headers, **kw)

    async def get(self, url: str, **kw):
        return await self.request("GET", url, **kw)

    async def post(self, url: str, **kw):
        return await self.request("POST", url, **kw)

    async def patch(self, url: str, **kw):
        return await self.request("PATCH", url, **kw)

    async def put(self, url: str, **kw):
        return await self.request("PUT", url, **kw)

    async def delete(self, url: str, **kw):
        return await self.request("DELETE", url, **kw)

    async def ok(self, method: str, url: str, expect: int | tuple[int, ...] = 200, **kw) -> Any:
        """Call, assert the status, and return the parsed body."""
        r = await self.request(method, url, **kw)
        allowed = (expect,) if isinstance(expect, int) else expect
        assert r.status_code in allowed, (
            f"{method} {url} -> {r.status_code} (expected {allowed}): {r.text[:800]}"
        )
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.content


# ── Identity ──────────────────────────────────────────────────────────────────


async def _register_and_login(client: AsyncClient, email: str, password: str, name: str) -> Api:
    """Register (tolerating an already-registered email) and log in."""
    reg = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": name},
    )
    assert reg.status_code in (201, 400, 409), reg.text

    login = await client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    me = await client.get(f"{API}/users/me", headers=headers)
    assert me.status_code == 200, me.text
    return Api(client, headers, me.json())


@pytest_asyncio.fixture
async def admin(test_client: AsyncClient) -> Api:
    """Super admin — the only identity allowed to create orgs.

    The email has to match `SUPER_ADMIN_EMAILS` from `qa/pyproject.toml`; it is
    the env var, not a DB flag, that elevates this user.
    """
    return await _register_and_login(
        test_client, "superadmin@test.com", "Admin1234!", "Super Admin"
    )


@pytest_asyncio.fixture
async def member(test_client: AsyncClient) -> Api:
    """A second, deliberately unprivileged identity.

    Used for the negative half of every access-control assertion: this user is
    a real, active, authenticated account that simply has no membership in the
    org or app under test, which is the case that must return 403 rather than
    500 or (worse) 200.
    """
    email = f"{unique('member')}@example.com"
    return await _register_and_login(test_client, email, "Member1234!", "Member User")


async def app_user(admin: Api, org: dict[str, Any], app: dict[str, Any], role_name: str) -> Api:
    """Register a fresh user and give them the built-in `role_name` in `app`.

    Most access-control assertions need a caller who is genuinely *inside* the
    tenant but below the admin line — a Contributor who may edit records yet
    must not touch configuration. `member` is outside the org entirely and so
    only ever proves the 403-for-strangers case; this proves the harder one.
    """
    email = f"{unique(role_name.lower())}@example.com"
    user = await _register_and_login(admin.client, email, "Member1234!", role_name)

    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": user.user_id, "role": "member"},
    )
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    role = next(r for r in roles if r["name"] == role_name)
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": user.user_id, "role_id": role["id"]},
    )
    return user


# ── Tenant scaffolding ────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def org(admin: Api) -> dict[str, Any]:
    """A fresh org owned by the super admin."""
    slug = unique("org").replace("_", "-")
    return await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})


@pytest_asyncio.fixture
async def app(admin: Api, org: dict[str, Any]) -> dict[str, Any]:
    """A fresh app inside `org`. Creating it provisions its Postgres schema."""
    return await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201,
        json={"name": unique("App"), "description": "fixture app"},
    )


@pytest_asyncio.fixture
async def table(admin: Api, app: dict[str, Any]) -> dict[str, Any]:
    """An empty table in `app`, with only its system fields."""
    return await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("tbl"), "display_name": "Fixture Table"},
    )


@pytest_asyncio.fixture
async def table_with_fields(admin: Api, table: dict[str, Any]) -> dict[str, Any]:
    """A table carrying one field of each commonly-exercised type.

    Returned shape is the table body plus a `field_names` map from role
    (`text` / `number` / `date` / `bool`) to the physical column name, so a
    test can write a record without hard-coding the generated names.
    """
    names = {}
    for role, field_type in (
        ("text", "text"),
        ("number", "number"),
        ("date", "date"),
        ("bool", "boolean"),
    ):
        name = unique(role)
        await admin.ok(
            "POST", f"/tables/{table['id']}/fields", 201,
            json={"name": name, "label": role.title(), "field_type": field_type},
        )
        names[role] = name
    fresh = await admin.ok("GET", f"/tables/{table['id']}")
    fresh["field_names"] = names
    return fresh


# ── Platform seed data ────────────────────────────────────────────────────────
#
# The harness builds its schema with `Base.metadata.create_all` rather than by
# running Alembic (see `automation/backend/conftest.py`), so every row a
# migration seeds is absent — which would leave the whole system-tool / system-
# agent half of two routers untested. The seeds are committed constants in
# `app.system_tools.builder_tool_seeds`, and the inserts below are the same
# upserts migration 077 performs, so what gets tested is the real platform data
# rather than a convenient stand-in. Session-scoped: the rows are global, and
# re-inserting them per test would be pure overhead.


@pytest_asyncio.fixture(scope="session")
async def seeded_system_tools():
    """Install the platform's committed tool seeds (`tools.is_system = true`)."""
    from app.system_tools.builder_tool_seeds import SYSTEM_TOOLS

    from ..conftest import TestSessionLocal

    async with TestSessionLocal() as session:
        for seed in SYSTEM_TOOLS:
            await session.execute(
                text(
                    "INSERT INTO tools (id, app_id, is_system, name, description, code, "
                    "input_schema, created_at, updated_at) "
                    "VALUES (:id, NULL, TRUE, :name, :description, :code, "
                    "CAST(:input_schema AS json), now(), now()) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {
                    "id": seed["id"], "name": seed["name"],
                    "description": seed["description"], "code": seed["code"],
                    "input_schema": json.dumps(seed["input_schema"]),
                },
            )
        await session.commit()
    return SYSTEM_TOOLS


@pytest_asyncio.fixture(scope="session")
async def seeded_system_agent(seeded_system_tools):
    """Install the App Builder system agent, with every system tool attached.

    Returns the committed seed values so a test can assert the API serves the
    real platform agent rather than whatever happened to be inserted.
    """
    from app.core.system_agents import SYSTEM_APP_BUILDER_AGENT_ID
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        SYSTEM_APP_BUILDER_AGENT_MODEL,
        SYSTEM_APP_BUILDER_AGENT_NAME,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
    )

    from ..conftest import TestSessionLocal

    seed = {
        "id": SYSTEM_APP_BUILDER_AGENT_ID,
        "name": SYSTEM_APP_BUILDER_AGENT_NAME,
        "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
        "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
    }
    async with TestSessionLocal() as session:
        await session.execute(
            text(
                "INSERT INTO agents (id, app_id, is_system, name, description, "
                "system_prompt, model, max_tokens, created_at, updated_at) "
                "VALUES (:id, NULL, TRUE, :name, :description, :system_prompt, "
                ":model, :max_tokens, now(), now()) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            seed,
        )
        for order, tool in enumerate(seeded_system_tools):
            await session.execute(
                text(
                    "INSERT INTO agent_tools (agent_id, tool_id, sort_order) "
                    "VALUES (:agent_id, :tool_id, :sort_order) ON CONFLICT DO NOTHING"
                ),
                {"agent_id": seed["id"], "tool_id": tool["id"], "sort_order": order},
            )
        await session.commit()
    return seed


# ── Small assertion helpers ───────────────────────────────────────────────────


def ids_of(payload: Any) -> list[str]:
    """Pull the id list out of either a bare list or a PaginatedResponse."""
    items = payload["items"] if isinstance(payload, dict) and "items" in payload else payload
    return [item["id"] for item in items]


def assert_contains(payload: Any, resource_id: str, what: str = "resource") -> None:
    """Assert a listing contains `resource_id`.

    Containment rather than equality: `pike_test` is shared, so any list
    endpoint may legitimately return rows this test did not create.
    """
    found = ids_of(payload)
    assert resource_id in found, f"{what} {resource_id} missing from listing {found[:20]}"


def assert_excludes(payload: Any, resource_id: str, what: str = "resource") -> None:
    found = ids_of(payload)
    assert resource_id not in found, f"{what} {resource_id} unexpectedly present in listing"


@pytest.fixture
def anon(test_client: AsyncClient):
    """Unauthenticated caller, for the 401 half of the auth matrix."""

    async def _call(method: str, url: str, **kw):
        return await test_client.request(method, f"{API}{url}", **kw)

    return _call
