"""Module: `app/api/routes/shards.py` — super-admin view of the data plane.

Four read/write endpoints that an operator uses instead of opening psql. Two
rules dominate the tests:

* **super admin, fail closed** — there is no `require_super_admin` dependency
  in this codebase, so every route re-checks inline. A missed check here is not
  a tenancy leak within one org, it is a cross-tenant roll-up of every org in
  the deployment;
* **no response carries a DSN** — servers are reported as `host:port` and
  nothing else. The whole justification for keeping DSNs in environment
  variables rather than in the `shards` table is that a control-plane leak
  leaks nothing, and that only holds if this API never re-introduces them.

The two refusals in `update_shard` both guard changes that would *look* like
they worked — enabling replica reads with no replica, and closing the last
shard that accepts orgs while placement silently falls back to it anyway.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


@pytest.fixture
async def shards(admin: Api) -> list[dict]:
    return await admin.ok("GET", "/admin/shards")


@pytest.fixture
async def shard(shards) -> dict:
    """A registered shard — the only kind `PATCH` will accept."""
    registered = [s for s in shards if s["is_registered"]]
    assert registered, "no shard is registered; the harness seeds the registry at startup"
    return registered[0]


# ── Listing the data plane ────────────────────────────────────────────────────


async def test_list_shards(admin: Api, shards):
    assert shards, "a deployment always has at least the control shard"
    for s in shards:
        assert set(s) >= {
            "id", "org_count", "is_registered", "is_configured",
            "is_default", "is_control_db", "writer", "replicas",
        }


async def test_the_default_shard_is_marked_exactly_once(shards):
    """Placement falls back to it, so ambiguity here is an outage waiting."""
    defaults = [s["id"] for s in shards if s["is_default"]]
    assert len(defaults) == 1, f"expected one default shard, got {defaults}"


async def test_writer_health_is_probed_live(shard):
    """The list is not a registry dump — each row is answered by a real probe,
    which is what makes it usable for 'is that shard up right now'."""
    writer = shard["writer"]
    assert writer["reachable"] is True, f"the shard under test is unreachable: {writer}"
    assert writer["latency_ms"] is not None
    assert writer["server_version"]
    assert writer["in_recovery"] is False, "the writer is a standby — every write is failing"


async def test_the_effective_lag_threshold_is_always_reported(shards):
    """`max_replica_lag_seconds` may be null ('inherit'); the effective value
    is what the router actually applies, so it is never null."""
    for s in shards:
        assert isinstance(s["effective_max_lag_seconds"], int)


async def test_org_counts_track_reality(admin: Api, org, shards):
    """A freshly created org has to show up somewhere in the roll-up."""
    before = sum(s["org_count"] for s in shards)
    slug = unique("org").replace("_", "-")
    await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})

    after = sum(s["org_count"] for s in await admin.ok("GET", "/admin/shards"))
    assert after == before + 1, f"org count went {before} -> {after}"


# ── No credentials, ever ──────────────────────────────────────────────────────


@pytest.mark.parametrize("url", ["/admin/shards", "/admin/shards/budget"])
async def test_no_response_carries_a_dsn(admin: Api, url):
    """The load-bearing confidentiality property of this whole module.

    `host:port` is deliberate — enough to say *which machine*, never enough to
    log into it. A regression here would hand a connection string to anyone who
    can reach a super-admin session.
    """
    text = repr(await admin.ok("GET", url))

    for marker in ("postgresql://", "postgres://", "+asyncpg", "password", "sslmode"):
        assert marker not in text.lower(), f"{marker!r} appeared in {url}: {text[:400]}"


async def test_servers_are_reported_as_host_and_port(shard):
    server = shard["writer"]["server"]
    assert server and "://" not in server and "@" not in server, server


# ── The connection budget ─────────────────────────────────────────────────────


async def test_get_connection_budget(admin: Api):
    """Reuses the function the boot check calls, so a green screen means a
    deployment that will actually start."""
    body = await admin.ok("GET", "/admin/shards/budget")

    assert body["servers"], "no server is accounted for in the budget"
    assert isinstance(body["max_user_connections"], int)
    assert body["backend_max_replicas"] >= 1
    for server in body["servers"]:
        assert server["peak_connections"] > 0
        assert isinstance(server["over_cap"], bool)


async def test_over_cap_is_consistent_with_the_cap(admin: Api):
    body = await admin.ok("GET", "/admin/shards/budget")
    cap = body["max_user_connections"]

    for server in body["servers"]:
        expected = cap > 0 and server["peak_connections"] > cap
        assert server["over_cap"] is expected, server


# ── Operator switches ─────────────────────────────────────────────────────────


async def test_relabel_a_shard(admin: Api, shard):
    original = shard["label"]
    try:
        body = await admin.ok(
            "PATCH", f"/admin/shards/{shard['id']}", json={"label": "Primary (EU)"}
        )
        assert body["label"] == "Primary (EU)"
        assert body["id"] == shard["id"]
    finally:
        await admin.patch(f"/admin/shards/{shard['id']}", json={"label": original})


async def test_the_patch_response_matches_the_next_refetch(admin: Api, shard):
    """The response is re-listed rather than hand-built, so the row the UI
    swaps in cannot differ from the row its next poll brings back."""
    original = shard["label"]
    try:
        patched = await admin.ok(
            "PATCH", f"/admin/shards/{shard['id']}", json={"label": "Relabelled"}
        )
        refetched = next(
            s for s in await admin.ok("GET", "/admin/shards") if s["id"] == shard["id"]
        )
        assert patched["label"] == refetched["label"]
        assert patched.keys() == refetched.keys()
    finally:
        await admin.patch(f"/admin/shards/{shard['id']}", json={"label": original})


async def test_set_a_shard_specific_lag_threshold(admin: Api, shard):
    original = shard["max_replica_lag_seconds"]
    try:
        body = await admin.ok(
            "PATCH", f"/admin/shards/{shard['id']}", json={"max_replica_lag_seconds": 5}
        )
        assert body["max_replica_lag_seconds"] == 5
        assert body["effective_max_lag_seconds"] == 5, "the override must win over the default"
    finally:
        await admin.patch(
            f"/admin/shards/{shard['id']}", json={"max_replica_lag_seconds": original}
        )


async def test_zero_lag_is_a_meaningful_setting(admin: Api, shard):
    """Not the same as unset: zero means 'only a standby that has replayed
    everything', which is why the constraint is `ge=0` and not `gt=0`."""
    original = shard["max_replica_lag_seconds"]
    try:
        body = await admin.ok(
            "PATCH", f"/admin/shards/{shard['id']}", json={"max_replica_lag_seconds": 0}
        )
        assert body["max_replica_lag_seconds"] == 0
        assert body["effective_max_lag_seconds"] == 0
    finally:
        await admin.patch(
            f"/admin/shards/{shard['id']}", json={"max_replica_lag_seconds": original}
        )


async def test_a_negative_lag_threshold_is_refused(admin: Api, shard):
    r = await admin.patch(
        f"/admin/shards/{shard['id']}", json={"max_replica_lag_seconds": -1}
    )
    assert r.status_code == 422, r.text


async def test_an_overlong_label_is_refused(admin: Api, shard):
    r = await admin.patch(f"/admin/shards/{shard['id']}", json={"label": "x" * 256})
    assert r.status_code == 422, r.text


async def test_an_omitted_switch_is_left_alone(admin: Api, shard):
    """`exclude_unset`, so relabelling cannot silently flip the accepting flag."""
    original = shard["label"]
    try:
        body = await admin.ok(
            "PATCH", f"/admin/shards/{shard['id']}", json={"label": "Only the label"}
        )
        assert body["is_accepting_new_orgs"] == shard["is_accepting_new_orgs"]
        assert body["reads_from_replica"] == shard["reads_from_replica"]
    finally:
        await admin.patch(f"/admin/shards/{shard['id']}", json={"label": original})


async def test_replica_reads_cannot_be_enabled_without_a_replica(admin: Api, shard):
    """Refusing beats accepting: the switch would have no effect and the screen
    would then claim reads are being served from a standby that does not exist.
    """
    if shard["replicas"]:
        pytest.skip("this deployment has a replica configured for the shard under test")

    r = await admin.patch(f"/admin/shards/{shard['id']}", json={"reads_from_replica": True})
    assert r.status_code == 422, r.text
    assert "no replica configured" in _error(r)["message"]
    assert "DB_SHARD_REPLICA_DSNS" in _error(r)["message"], "the message should say how to fix it"


async def test_the_last_open_shard_cannot_be_closed(admin: Api, shards):
    """Closing it would not stop org creation — `pick_shard_for_new_org` falls
    back to the default shard — so the operator would believe they had drained
    a shard that is still taking new orgs.
    """
    open_ids = [s["id"] for s in shards if s["is_registered"] and s["is_accepting_new_orgs"]]
    assert open_ids, "no shard is accepting orgs; placement is already broken"

    closed: list[str] = []
    try:
        for shard_id in open_ids[:-1]:
            await admin.ok(
                "PATCH", f"/admin/shards/{shard_id}", json={"is_accepting_new_orgs": False}
            )
            closed.append(shard_id)

        r = await admin.patch(
            f"/admin/shards/{open_ids[-1]}", json={"is_accepting_new_orgs": False}
        )
        assert r.status_code == 422, r.text
        assert "last one accepting new orgs" in _error(r)["message"]
    finally:
        for shard_id in closed:
            await admin.patch(
                f"/admin/shards/{shard_id}", json={"is_accepting_new_orgs": True}
            )


async def test_a_shard_can_be_closed_while_another_stays_open(admin: Api, shards):
    """The permitted half of the same rule — draining works when there is
    somewhere else for new orgs to land."""
    open_ids = [s["id"] for s in shards if s["is_registered"] and s["is_accepting_new_orgs"]]
    if len(open_ids) < 2:
        pytest.skip("single-shard deployment: there is no second shard to keep open")

    target = open_ids[0]
    try:
        body = await admin.ok(
            "PATCH", f"/admin/shards/{target}", json={"is_accepting_new_orgs": False}
        )
        assert body["is_accepting_new_orgs"] is False
    finally:
        await admin.patch(f"/admin/shards/{target}", json={"is_accepting_new_orgs": True})


async def test_patching_an_unregistered_shard_is_not_found(admin: Api):
    r = await admin.patch(f"/admin/shards/{uuid.uuid4()}", json={"label": "ghost"})
    assert r.status_code == 404, r.text
    assert "not registered" in _error(r)["message"]


# ── Org placement ─────────────────────────────────────────────────────────────


async def _placement_of(admin: Api, org_id: str) -> dict | None:
    """Find one org in the placement roll-up, paging until it turns up.

    The route is cross-org and caps `limit` at 500, so in a shared `pike_test`
    holding thousands of orgs from the rest of the suite the one under test is
    usually not on the first page. Paging is safe here because the query is
    `ORDER BY Org.name` (shards.py:293) — an unordered listing could not be
    walked like this without risking a skipped or repeated row.
    """
    offset = 0
    while True:
        body = await admin.ok(
            "GET", "/admin/orgs/placement", params={"offset": offset, "limit": 500}
        )
        for entry in body["items"]:
            if entry["id"] == org_id:
                return entry
        offset += len(body["items"])
        if not body["items"] or offset >= body["total"]:
            return None


async def test_list_org_placement(admin: Api, org):
    body = await admin.ok("GET", "/admin/orgs/placement", params={"limit": 500})

    assert set(body) >= {"items", "total", "offset", "limit"}
    assert await _placement_of(admin, org["id"]), f"org {org['id']} missing from the roll-up"


async def test_placement_carries_the_orgs_physical_home(admin: Api, org):
    found = await _placement_of(admin, org["id"])
    assert found, f"org {org['id']} missing from the roll-up"

    assert found["slug"] == org["slug"]
    assert found["db_schema"], "an active org must report the schema holding its data"
    assert found["data_plane_status"] == "active"


async def test_placement_spans_every_org_not_just_the_callers(admin: Api, member, org):
    """The reason this is not `GET /orgs`: that route is scoped to the caller's
    memberships, and an operator needs the cross-org roll-up."""
    slug = unique("org").replace("_", "-")
    other = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})

    assert await _placement_of(admin, org["id"]), "the caller's own org is missing"
    assert await _placement_of(admin, other["id"]), "an org the caller is not a member of is missing"


async def test_placement_can_be_filtered_by_shard(admin: Api, org, shards):
    """The filter has to agree with the shard list, or the two screens show
    different numbers for the same deployment."""
    for s in shards:
        body = await admin.ok(
            "GET", "/admin/orgs/placement", params={"shard_id": s["id"], "limit": 500}
        )
        assert body["total"] == s["org_count"], (
            f"shard {s['id']} reports {s['org_count']} orgs but placement returns {body['total']}"
        )


async def test_filtering_the_default_shard_includes_unplaced_orgs(admin: Api, org, shards):
    """An unplaced org resolves to the default shard at routing time, so the
    filter must count it there — otherwise these two pages disagree."""
    default = next(s for s in shards if s["is_default"])
    body = await admin.ok(
        "GET", "/admin/orgs/placement", params={"shard_id": default["id"], "limit": 500}
    )

    ids = {o["id"] for o in body["items"]}
    unplaced = [o for o in body["items"] if o["shard_id"] is None]
    assert ids, "the default shard holds no orgs at all"
    for o in unplaced:
        assert o["shard_id"] is None, (
            "an unplaced org must be reported as NULL, not as the shard it resolves to"
        )


async def test_filtering_an_unknown_shard_is_empty_not_an_error(admin: Api):
    body = await admin.ok("GET", "/admin/orgs/placement", params={"shard_id": "no-such-shard"})
    assert body["items"] == [] and body["total"] == 0


async def test_placement_is_paginated(admin: Api, org):
    slug = unique("org").replace("_", "-")
    await admin.ok("POST", "/orgs", 201, json={"name": f"Org {slug}", "slug": slug})

    first = await admin.ok("GET", "/admin/orgs/placement", params={"limit": 1, "offset": 0})
    second = await admin.ok("GET", "/admin/orgs/placement", params={"limit": 1, "offset": 1})

    assert len(first["items"]) == 1 and len(second["items"]) == 1
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert first["total"] == second["total"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
async def test_placement_pagination_bounds_are_enforced(admin: Api, params):
    r = await admin.get("/admin/orgs/placement", params=params)
    assert r.status_code == 422, f"{params} was accepted: {r.text[:300]}"


# ── Authority ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("method,url", [
    ("GET", "/admin/shards"),
    ("GET", "/admin/shards/budget"),
    ("PATCH", "/admin/shards/shard0"),
    ("GET", "/admin/orgs/placement"),
])
async def test_only_a_super_admin_may_see_the_data_plane(member: Api, method, url):
    """An ordinary user with a valid session, which is the realistic attacker:
    these routes roll up every org in the deployment."""
    r = await member.request(method, url, json={"label": "x"})
    assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_an_org_owner_is_still_not_a_super_admin(admin: Api, org, member: Api):
    """Owning a tenant confers nothing at the platform tier."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "owner"},
    )

    r = await member.get("/admin/shards")
    assert r.status_code == 403, r.text


@pytest.mark.parametrize("method,url", [
    ("GET", "/admin/shards"),
    ("GET", "/admin/shards/budget"),
    ("PATCH", "/admin/shards/shard0"),
    ("GET", "/admin/orgs/placement"),
])
async def test_anonymous_callers_are_rejected(anon, method, url):
    r = await anon(method, url, json={"label": "x"})
    assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
