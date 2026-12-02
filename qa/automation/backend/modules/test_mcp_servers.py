"""Module: `app/api/routes/mcp_servers.py` — per-app remote MCP server configs.

An MCP server is a URL that Anthropic's connector calls server-side on an
agent's behalf, so the row is a small but sharp piece of configuration: it
names an outbound endpoint and, by reference, the credential sent to it.

The tests concentrate on the two things that follow from that:

* **the token is a reference, never a value** — `secret_name` points at a
  per-app `WorkflowSecret`. No route here may accept or return a bearer token,
  because a leak would hand over a third-party credential;
* **the name is a slug** — it is surfaced to Claude as part of a tool id, so
  the validator rejects anything that is not `[A-Za-z0-9_-]{1,64}`.

Permissions ride on the `tool` resource and app configuration access, since an
MCP server is a tool by another name.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def servers_url(app) -> str:
    return f"/apps/{app['id']}/mcp-servers"


@pytest.fixture
async def secret(admin: Api, app) -> dict:
    return await admin.ok(
        "POST", f"/apps/{app['id']}/workflow-secrets", 201,
        json={"name": unique("MCP_TOKEN"), "value": "bearer-abc-123"},
    )


@pytest.fixture
async def server(admin: Api, servers_url, secret) -> dict:
    return await admin.ok("POST", servers_url, 201, json={
        "name": unique("docs").replace("_", "-"),
        "url": "https://mcp.example.com/sse",
        "description": "docs search",
        "secret_name": secret["name"],
        "allowed_tools": ["search", "fetch"],
    })


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── Create ────────────────────────────────────────────────────────────────────


async def test_create_mcp_server(admin: Api, server, app, secret):
    assert server["app_id"] == app["id"]
    assert server["url"] == "https://mcp.example.com/sse"
    assert server["description"] == "docs search"
    assert server["secret_name"] == secret["name"]
    assert server["allowed_tools"] == ["search", "fetch"]


async def test_the_credential_is_referenced_and_never_returned(admin: Api, servers_url, server):
    """`secret_name` is a pointer; the token itself lives encrypted elsewhere."""
    for blob in (server, await admin.ok("GET", servers_url)):
        text = repr(blob)
        assert "bearer-abc-123" not in text, f"the bearer token leaked: {text[:400]}"
        assert "encrypted_value" not in text, f"ciphertext leaked: {text[:400]}"


async def test_a_server_may_have_no_credential(admin: Api, servers_url):
    """Public MCP servers need no auth, and the row must say so explicitly."""
    body = await admin.ok("POST", servers_url, 201, json={
        "name": unique("public").replace("_", "-"), "url": "https://open.example.com/mcp",
    })
    assert body["secret_name"] is None
    assert body["allowed_tools"] is None
    assert body["description"] is None


@pytest.mark.parametrize("name", ["has space", "has.dot", "has/slash", "", "a" * 65, "emoji✨"])
async def test_the_name_must_be_a_slug(admin: Api, servers_url, name):
    """It becomes part of a tool id shown to the model."""
    r = await admin.post(servers_url, json={"name": name, "url": "https://x.example.com"})
    assert r.status_code == 422, f"{name!r} was accepted: {r.text[:300]}"


@pytest.mark.parametrize("name", ["docs", "docs-search", "docs_search", "DocsSearch2"])
async def test_valid_slugs_are_accepted(admin: Api, servers_url, name):
    body = await admin.ok(
        "POST", servers_url, 201, json={"name": f"{name}-{uuid.uuid4().hex[:6]}",
                                        "url": "https://x.example.com"},
    )
    assert body["id"]


async def test_a_url_is_required(admin: Api, servers_url):
    r = await admin.post(servers_url, json={"name": "docs"})
    assert r.status_code == 422, r.text


async def test_surrounding_whitespace_is_trimmed(admin: Api, servers_url):
    body = await admin.ok("POST", servers_url, 201, json={
        "name": unique("trim").replace("_", "-"), "url": "  https://x.example.com/mcp  ",
    })
    assert body["url"] == "https://x.example.com/mcp"


# ── Read ──────────────────────────────────────────────────────────────────────


async def test_list_mcp_servers(admin: Api, servers_url, server):
    assert_contains(await admin.ok("GET", servers_url), server["id"], "mcp server")


async def test_listing_is_scoped_to_the_app(admin: Api, org, server):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{other['id']}/mcp-servers"), server["id"], "mcp server"
    )


async def test_listing_is_oldest_first(admin: Api, servers_url):
    created = [
        await admin.ok("POST", servers_url, 201, json={
            "name": f"ord-{i}-{uuid.uuid4().hex[:6]}", "url": "https://x.example.com"})
        for i in range(3)
    ]
    listed = [s["id"] for s in await admin.ok("GET", servers_url)]
    positions = [listed.index(c["id"]) for c in created]
    assert positions == sorted(positions), f"creation order was not preserved: {listed}"


# ── Update ────────────────────────────────────────────────────────────────────


async def test_update_mcp_server(admin: Api, servers_url, server):
    body = await admin.ok("PATCH", f"{servers_url}/{server['id']}", json={
        "url": "https://mcp.example.com/v2", "description": "moved",
    })
    assert body["url"] == "https://mcp.example.com/v2"
    assert body["description"] == "moved"
    assert body["name"] == server["name"], "an unrelated field changed"


async def test_a_nullable_field_can_be_cleared(admin: Api, servers_url, server):
    """Detaching the credential is how a server is made public again."""
    body = await admin.ok("PATCH", f"{servers_url}/{server['id']}", json={
        "secret_name": None, "allowed_tools": None, "description": None,
    })
    assert body["secret_name"] is None
    assert body["allowed_tools"] is None
    assert body["description"] is None


async def test_a_required_field_cannot_be_blanked(admin: Api, servers_url, server):
    """`name` and `url` are not nullable, so an empty value is ignored rather
    than written — a server with no URL could never be called."""
    body = await admin.ok("PATCH", f"{servers_url}/{server['id']}", json={"url": ""})
    assert body["url"] == server["url"]


async def test_an_update_cannot_set_an_invalid_name(admin: Api, servers_url, server):
    r = await admin.patch(f"{servers_url}/{server['id']}", json={"name": "not a slug"})
    assert r.status_code == 422, r.text


async def test_the_allowed_tool_list_can_be_narrowed(admin: Api, servers_url, server):
    body = await admin.ok(
        "PATCH", f"{servers_url}/{server['id']}", json={"allowed_tools": ["search"]}
    )
    assert body["allowed_tools"] == ["search"]


async def test_update_of_an_unknown_server_is_not_found(admin: Api, servers_url):
    r = await admin.patch(f"{servers_url}/{uuid.uuid4()}", json={"description": "x"})
    assert r.status_code == 404, r.text


async def test_a_server_cannot_be_reached_through_another_app(admin: Api, org, server):
    """The id is real; the app in the path does not own it."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    for method in ("PATCH", "DELETE"):
        r = await admin.request(
            method, f"/apps/{other['id']}/mcp-servers/{server['id']}", json={"description": "x"}
        )
        assert r.status_code == 404, f"{method} -> {r.status_code}: {r.text[:300]}"


# ── Delete ────────────────────────────────────────────────────────────────────


async def test_delete_mcp_server(admin: Api, servers_url, server):
    await admin.ok("DELETE", f"{servers_url}/{server['id']}", 204)
    assert_excludes(await admin.ok("GET", servers_url), server["id"], "mcp server")


async def test_delete_of_an_unknown_server_is_not_found(admin: Api, servers_url, server):
    await admin.ok("DELETE", f"{servers_url}/{server['id']}", 204)
    r = await admin.delete(f"{servers_url}/{server['id']}")
    assert r.status_code == 404, r.text


async def test_deleting_a_server_leaves_its_secret_alone(admin: Api, app, servers_url, server, secret):
    """The secret is app-level configuration that other servers may share."""
    await admin.ok("DELETE", f"{servers_url}/{server['id']}", 204)
    assert_contains(
        await admin.ok("GET", f"/apps/{app['id']}/workflow-secrets"), secret["id"], "secret"
    )


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_cannot_manage_mcp_servers(admin: Api, org, app, servers_url, server):
    contributor = await app_user(admin, org, app, "Contributor")

    for method, url, payload in (
        ("POST", servers_url, {"name": "sneak", "url": "https://evil.example.com"}),
        ("PATCH", f"{servers_url}/{server['id']}", {"url": "https://evil.example.com"}),
        ("DELETE", f"{servers_url}/{server['id']}", None),
    ):
        r = await contributor.request(method, url, **({"json": payload} if payload else {}))
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_an_outsider_sees_nothing(member: Api, servers_url):
    r = await member.get(servers_url)
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, servers_url, server):
    for method, url in (
        ("GET", servers_url),
        ("POST", servers_url),
        ("PATCH", f"{servers_url}/{server['id']}"),
        ("DELETE", f"{servers_url}/{server['id']}"),
    ):
        r = await anon(method, url, json={"name": "x", "url": "https://x.example.com"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
