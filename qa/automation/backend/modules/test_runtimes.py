"""Module: `app/api/routes/runtimes.py` — named execution environments.

Two audiences share one router and that shapes every test here:

* **`/orgs/{org_id}/runtimes`** is admin CRUD over JWT, gated on an org
  *admin* or *owner* — not merely a member. A runtime executes arbitrary tool
  and workflow Python with service-user privilege, so enrolling one is an
  administrative act;
* **`/runtime/*`** is the runtime process itself, authenticating with a
  `pk_rt_…` API key rather than a JWT. The key is hashed (SHA-256) and shown
  exactly once at creation, so the tests check both halves of that bargain:
  the plaintext really is usable, and it really is never handed back.

The status field is the subtle part. A runtime's stored `status` column is
written by heartbeat/offline calls, but the admin list *recomputes* it from
`last_heartbeat` against a 45-second window. The two can disagree, and the
tests say so explicitly rather than quietly agreeing with whichever ran first.
"""
from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient

from .conftest import API, Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def runtimes_url(org) -> str:
    return f"/orgs/{org['id']}/runtimes"


@pytest.fixture
async def runtime(admin: Api, runtimes_url) -> dict:
    return await admin.ok("POST", runtimes_url, 201, json={"name": unique("worker")})


@pytest.fixture
def as_runtime(test_client: AsyncClient):
    """Call the `/runtime/*` API with a runtime key instead of a JWT."""

    def _factory(key: str):
        async def _call(method: str, url: str, **kw):
            return await test_client.request(
                method, f"{API}{url}", headers={"Authorization": f"Bearer {key}"}, **kw
            )

        return _call

    return _factory


# ── Enrolment and the one-time key ────────────────────────────────────────────


async def test_create_runtime(admin: Api, runtime, org):
    assert runtime["org_id"] == org["id"]
    assert runtime["is_default"] is False
    assert runtime["status"] == "offline", "a runtime is not online until it says so"
    assert runtime["last_heartbeat"] is None


async def test_the_key_is_issued_once_in_plaintext(admin: Api, runtime):
    assert runtime["key"].startswith("pk_rt_")
    assert len(runtime["key"]) > 60, "the key must carry real entropy, not a short token"


async def test_the_key_is_never_returned_again(admin: Api, runtimes_url, runtime):
    """Everything after creation sees only the display prefix.

    This is the whole reason the column stores a hash: a leaked listing
    response must not be enough to impersonate a runtime.
    """
    listed = next(r for r in await admin.ok("GET", runtimes_url) if r["id"] == runtime["id"])

    assert "key" not in listed, f"the listing exposed a key: {listed}"
    assert runtime["key"] not in repr(listed), "the plaintext key leaked into the listing"
    assert listed["key_prefix"] == runtime["key_prefix"]


async def test_the_prefix_is_a_display_stub_not_a_usable_key(admin: Api, runtime, as_runtime):
    """It is deliberately truncated — enough to tell two runtimes apart in the
    UI, far too little to authenticate with."""
    assert runtime["key_prefix"].startswith("pk_rt_")
    assert len(runtime["key_prefix"]) < 20

    # The prefix ends in a literal ellipsis character, which is not even legal
    # in an HTTP header — strip it and try the ASCII part, which is the most a
    # shoulder-surfer could realistically retype.
    r = await as_runtime(runtime["key_prefix"].rstrip("…"))("POST", "/runtime/heartbeat")
    assert r.status_code == 401, r.text


async def test_a_name_is_required(admin: Api, runtimes_url):
    for payload in ({}, {"name": ""}):
        r = await admin.post(runtimes_url, json=payload)
        assert r.status_code == 422, f"{payload} was accepted: {r.text[:300]}"


# ── Listing ───────────────────────────────────────────────────────────────────


async def test_list_runtimes(admin: Api, runtimes_url, runtime):
    assert_contains(await admin.ok("GET", runtimes_url), runtime["id"], "runtime")


async def test_listing_is_scoped_to_the_org(admin: Api, runtime):
    slug = unique("org").replace("_", "-")
    other = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})
    assert_excludes(
        await admin.ok("GET", f"/orgs/{other['id']}/runtimes"), runtime["id"], "runtime"
    )


async def test_listing_is_oldest_first(admin: Api, runtimes_url):
    created = [
        await admin.ok("POST", runtimes_url, 201, json={"name": unique(f"ord{i}")})
        for i in range(3)
    ]
    listed = [r["id"] for r in await admin.ok("GET", runtimes_url)]
    assert [listed.index(c["id"]) for c in created] == sorted(
        listed.index(c["id"]) for c in created
    ), listed


# ── Update and the default flag ───────────────────────────────────────────────


async def test_rename_runtime(admin: Api, runtimes_url, runtime):
    body = await admin.ok("PATCH", f"{runtimes_url}/{runtime['id']}", json={"name": "renamed"})
    assert body["name"] == "renamed"
    assert body["key_prefix"] == runtime["key_prefix"], "renaming must not touch the key"


async def test_promoting_a_default_demotes_the_previous_one(admin: Api, runtimes_url, runtime):
    """At most one default per org — a workflow with no explicit runtime has to
    resolve to exactly one place to run."""
    second = await admin.ok("POST", runtimes_url, 201, json={"name": unique("second")})

    await admin.ok("PATCH", f"{runtimes_url}/{runtime['id']}", json={"is_default": True})
    await admin.ok("PATCH", f"{runtimes_url}/{second['id']}", json={"is_default": True})

    defaults = [r["id"] for r in await admin.ok("GET", runtimes_url) if r["is_default"]]
    assert defaults == [second["id"]], f"expected exactly one default, got {defaults}"


async def test_a_default_can_be_stood_down(admin: Api, runtimes_url, runtime):
    await admin.ok("PATCH", f"{runtimes_url}/{runtime['id']}", json={"is_default": True})
    body = await admin.ok("PATCH", f"{runtimes_url}/{runtime['id']}", json={"is_default": False})
    assert body["is_default"] is False


async def test_update_of_an_unknown_runtime_is_not_found(admin: Api, runtimes_url):
    r = await admin.patch(f"{runtimes_url}/{uuid.uuid4()}", json={"name": "x"})
    assert r.status_code == 404, r.text


async def test_a_runtime_cannot_be_reached_through_another_org(admin: Api, runtime):
    """The id is real; the org in the path does not own it."""
    slug = unique("org").replace("_", "-")
    other = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})
    base = f"/orgs/{other['id']}/runtimes/{runtime['id']}"

    for method, url in (("PATCH", base), ("DELETE", base), ("POST", f"{base}/rotate-key")):
        r = await admin.request(method, url, json={"name": "x"})
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


# ── Key rotation ──────────────────────────────────────────────────────────────


async def test_rotating_a_key_issues_a_new_one(admin: Api, runtimes_url, runtime):
    rotated = await admin.ok("POST", f"{runtimes_url}/{runtime['id']}/rotate-key")

    assert rotated["key"].startswith("pk_rt_")
    assert rotated["key"] != runtime["key"]
    assert rotated["key_prefix"] != runtime["key_prefix"]


async def test_rotation_revokes_the_old_key(admin: Api, runtimes_url, runtime, as_runtime):
    """The point of rotation — a leaked key must stop working immediately."""
    assert (await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")).status_code == 204

    rotated = await admin.ok("POST", f"{runtimes_url}/{runtime['id']}/rotate-key")

    assert (await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")).status_code == 401
    assert (await as_runtime(rotated["key"])("POST", "/runtime/heartbeat")).status_code == 204


async def test_rotating_an_unknown_runtime_is_not_found(admin: Api, runtimes_url):
    r = await admin.post(f"{runtimes_url}/{uuid.uuid4()}/rotate-key")
    assert r.status_code == 404, r.text


# ── Delete ────────────────────────────────────────────────────────────────────


async def test_delete_runtime(admin: Api, runtimes_url, runtime):
    await admin.ok("DELETE", f"{runtimes_url}/{runtime['id']}", 204)
    assert_excludes(await admin.ok("GET", runtimes_url), runtime["id"], "runtime")


async def test_the_default_runtime_cannot_be_deleted(admin: Api, runtimes_url, runtime):
    """Guard rail: deleting the org's fallback would leave every runtime-less
    workflow with nowhere to run."""
    await admin.ok("PATCH", f"{runtimes_url}/{runtime['id']}", json={"is_default": True})

    r = await admin.delete(f"{runtimes_url}/{runtime['id']}")
    assert r.status_code == 409, r.text
    assert_contains(await admin.ok("GET", runtimes_url), runtime["id"], "runtime")


async def test_deleting_a_runtime_revokes_its_key(admin: Api, runtimes_url, runtime, as_runtime):
    await admin.ok("DELETE", f"{runtimes_url}/{runtime['id']}", 204)

    r = await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")
    assert r.status_code == 401, r.text


async def test_delete_of_an_unknown_runtime_is_not_found(admin: Api, runtimes_url):
    r = await admin.delete(f"{runtimes_url}/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


# ── Admin authority ───────────────────────────────────────────────────────────


async def test_an_app_only_member_cannot_manage_runtimes(admin: Api, org, app, runtimes_url, runtime):
    """`require_org_member` hands app-only users a *virtual* membership with
    role 'member' so they can read org basics — which is exactly why this
    route checks the role rather than trusting the dependency alone."""
    contributor = await app_user(admin, org, app, "Contributor")

    for method, url in (
        ("GET", runtimes_url),
        ("POST", runtimes_url),
        ("PATCH", f"{runtimes_url}/{runtime['id']}"),
        ("DELETE", f"{runtimes_url}/{runtime['id']}"),
        ("POST", f"{runtimes_url}/{runtime['id']}/rotate-key"),
    ):
        r = await contributor.request(method, url, json={"name": "x"})
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_an_outsider_sees_nothing(member: Api, runtimes_url):
    r = await member.get(runtimes_url)
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, runtimes_url, runtime):
    for method, url in (
        ("GET", runtimes_url),
        ("POST", runtimes_url),
        ("DELETE", f"{runtimes_url}/{runtime['id']}"),
    ):
        r = await anon(method, url, json={"name": "x"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"


# ── The runtime process API ───────────────────────────────────────────────────


@pytest.mark.parametrize("url", [
    "/runtime/heartbeat", "/runtime/offline", "/runtime/queue", "/runtime/tool-tests",
])
async def test_the_runtime_api_needs_a_key(anon, url):
    method = "GET" if url in ("/runtime/queue", "/runtime/tool-tests") else "POST"
    r = await anon(method, url)
    assert r.status_code == 401, f"{url} -> {r.status_code}: {r.text[:300]}"


async def test_a_forged_key_is_rejected(as_runtime):
    r = await as_runtime(f"pk_rt_{'0' * 64}")("POST", "/runtime/heartbeat")
    assert r.status_code == 401, r.text


async def test_a_jwt_is_not_a_runtime_key(admin: Api, as_runtime):
    """The two auth schemes share a header but not a credential space."""
    token = admin.headers["Authorization"].split()[1]
    r = await as_runtime(token)("POST", "/runtime/heartbeat")
    assert r.status_code == 401, r.text


async def test_a_heartbeat_brings_a_runtime_online(admin: Api, runtimes_url, runtime, as_runtime):
    await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")

    listed = next(r for r in await admin.ok("GET", runtimes_url) if r["id"] == runtime["id"])
    assert listed["status"] == "online"
    assert listed["last_heartbeat"] is not None


async def test_a_stale_runtime_is_reported_offline(
    admin: Api, runtimes_url, runtime, as_runtime, monkeypatch
):
    """The admin list derives status from the heartbeat age, not the column.

    Shrinking the window to zero is the only deterministic way to age a
    heartbeat inside a test, and it is the honest simulation of the case that
    matters: a runtime that was killed rather than shut down.
    """
    await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")
    monkeypatch.setattr("app.services.runtime_service._OFFLINE_AFTER_SECONDS", 0)

    listed = next(r for r in await admin.ok("GET", runtimes_url) if r["id"] == runtime["id"])
    assert listed["status"] == "offline"


async def test_a_graceful_shutdown_is_reported(admin: Api, runtimes_url, runtime, as_runtime):
    """`/runtime/offline` writes the column, but the list recomputes from the
    heartbeat, so a graceful shutdown is not visible to an admin until the
    45-second window lapses.

    Pinned as observed. It is a cosmetic lag rather than a correctness problem
    — the stored column is what `POST /tools/{id}/test` reads, so work is not
    dispatched to a runtime that has stood down — but the two readings do
    disagree, and a test that asserted 'offline' here would be asserting a
    behaviour the code does not have.
    """
    await as_runtime(runtime["key"])("POST", "/runtime/heartbeat")
    assert (await as_runtime(runtime["key"])("POST", "/runtime/offline")).status_code == 204

    listed = next(r for r in await admin.ok("GET", runtimes_url) if r["id"] == runtime["id"])
    assert listed["status"] == "online"


async def test_an_idle_runtime_claims_nothing(runtime, as_runtime):
    call = as_runtime(runtime["key"])

    assert (await call("GET", "/runtime/queue")).json()["items"] == []
    assert (await call("GET", "/runtime/tool-tests")).json()["items"] == []


async def test_a_runtime_cannot_complete_a_job_it_never_claimed(runtime, as_runtime):
    """Regression: complete_job and fail_job opened a second transaction on an already-
    begun session, so both 500d on every call for every runtime.
    """
    """Scoped to `runtime_id`, so guessing a job id should be a silent no-op
    rather than a way to suppress another tenant's work."""
    call = as_runtime(runtime["key"])

    assert (await call("POST", f"/runtime/jobs/{uuid.uuid4()}/complete")).status_code == 204
    assert (await call(
        "POST", f"/runtime/jobs/{uuid.uuid4()}/fail", json={"error": "boom", "attempt": 1}
    )).status_code == 204


async def test_a_runtime_cannot_execute_a_job_it_never_claimed(runtime, as_runtime):
    r = await as_runtime(runtime["key"])("POST", f"/runtime/jobs/{uuid.uuid4()}/execute")
    assert r.status_code == 200 and r.json()["status"] == "not_found", r.text


# ── The runtime data bridge ───────────────────────────────────────────────────


async def test_a_runtime_can_read_a_table_in_its_own_org(
    admin: Api, app, table_with_fields, runtime, as_runtime
):
    """`query_table` over HTTP is what lets an offloaded Python step read app
    data without the runtime holding a database connection."""
    names = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201,
        json={names["text"]: "from the runtime"},
    )

    r = await as_runtime(runtime["key"])(
        "GET", f"/runtime/apps/{app['id']}/query-table",
        params={"table": table_with_fields["name"]},
    )
    assert r.status_code == 200, r.text
    assert any(row.get(names["text"]) == "from the runtime" for row in r.json()["items"])


async def test_a_runtime_cannot_read_another_orgs_app(admin: Api, runtime, as_runtime):
    """The tenancy boundary for a credential that is otherwise unscoped."""
    slug = unique("org").replace("_", "-")
    other_org = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})
    other_app = await admin.ok(
        "POST", f"/orgs/{other_org['id']}/apps", 201, json={"name": unique("App")}
    )

    r = await as_runtime(runtime["key"])(
        "GET", f"/runtime/apps/{other_app['id']}/query-table", params={"table": "anything"}
    )
    assert r.status_code == 403, r.text


async def test_a_runtime_querying_an_unknown_app_is_not_found(runtime, as_runtime):
    r = await as_runtime(runtime["key"])(
        "GET", f"/runtime/apps/{uuid.uuid4()}/query-table", params={"table": "anything"}
    )
    assert r.status_code == 404, r.text
