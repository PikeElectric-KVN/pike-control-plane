"""Module: `app/api/routes/dashboards.py` — dashboard pages, reorder, publish.

Dashboards come in two kinds: `standard` (a `layout` of widgets) and `custom`
(AI-generated `custom_content`). Custom content runs through a size-capping
validator, so oversized payloads must be refused rather than stored.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def dashboard(admin: Api, app):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/dashboards", 201,
        json={"name": unique("Overview"), "description": "fixture"},
    )


# ── POST /apps/{app_id}/dashboards ────────────────────────────────────────────


async def test_create_dashboard(admin: Api, app):
    name = unique("KPIs")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/dashboards", 201,
        json={"name": name, "layout": {"widgets": [{"type": "metric"}]}},
    )
    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["layout"]["widgets"][0]["type"] == "metric"
    assert body["page_kind"] == "standard", "page_kind must default to standard"


async def test_create_dashboard_honours_display_order(admin: Api, app):
    """Regression: `create_dashboard` used to accept `display_order` in the
    schema and drop it before the repository, so every new dashboard landed at 0
    while PATCH honoured the same field."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/dashboards", 201,
        json={"name": unique("Positioned"), "display_order": 2},
    )
    assert body["display_order"] == 2


async def test_create_custom_page(admin: Api, app):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/dashboards", 201,
        json={
            "name": unique("Custom"),
            "page_kind": "custom",
            "custom_content": {"code": "export default () => null"},
        },
    )
    assert body["page_kind"] == "custom"
    assert body["custom_content"]["code"] == "export default () => null"


async def test_create_dashboard_requires_name(admin: Api, app):
    assert (await admin.post(f"/apps/{app['id']}/dashboards", json={})).status_code == 422


async def test_oversized_custom_content_is_rejected(admin: Api, app):
    """`html`+`css`+`js` are capped at 256 KB combined — prove the cap fires."""
    r = await admin.post(
        f"/apps/{app['id']}/dashboards",
        json={
            "name": unique("Huge"),
            "page_kind": "custom",
            "custom_content": {"html": "x" * (256 * 1024 + 1)},
        },
    )
    assert r.status_code in (400, 413, 422), (
        f"an over-cap custom page was accepted with {r.status_code}"
    )


async def test_the_cap_is_on_the_combined_size(admin: Api, app):
    """Three sub-cap parts that sum past the cap must still be refused."""
    chunk = "x" * (100 * 1024)
    r = await admin.post(
        f"/apps/{app['id']}/dashboards",
        json={
            "name": unique("Split"),
            "page_kind": "custom",
            "custom_content": {"html": chunk, "css": chunk, "js": chunk},
        },
    )
    assert r.status_code in (400, 413, 422), (
        "the 256 KB cap is per-key, not combined — three 100 KB parts got through"
    )


async def test_non_string_custom_content_part_is_rejected(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/dashboards",
        json={"name": unique("Typed"), "page_kind": "custom", "custom_content": {"html": {"a": 1}}},
    )
    assert r.status_code in (400, 422)


async def test_chat_history_is_trimmed_rather_than_rejected(admin: Api, app):
    """Long AI conversations are trimmed to a bounded tail, not refused."""
    history = [{"role": "user", "content": f"message {i}"} for i in range(200)]
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/dashboards", 201,
        json={
            "name": unique("Chatty"),
            "page_kind": "custom",
            "custom_content": {"html": "<p/>", "chat_history": history},
        },
    )
    kept = body["custom_content"]["chat_history"]
    assert len(kept) < len(history), "an unbounded chat history was stored verbatim"
    assert kept[-1] == history[-1], "trimming must drop the oldest turns, not the newest"


async def test_create_dashboard_forbidden_for_non_member(member: Api, app):
    r = await member.post(f"/apps/{app['id']}/dashboards", json={"name": "Trespass"})
    assert r.status_code == 403


# ── GET /apps/{app_id}/dashboards ─────────────────────────────────────────────


async def test_list_dashboards(admin: Api, app, dashboard):
    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards")
    items = body["items"] if isinstance(body, dict) else body
    assert dashboard["id"] in [d["id"] for d in items]


async def test_list_dashboards_is_ordered_by_display_order(admin: Api, app):
    """Create in one order, position in the reverse, and expect the listing to follow
    `display_order` rather than insertion order."""
    names = [unique("ord") for _ in range(3)]
    created = [
        await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": n})
        for n in names
    ]
    # Position must be set by PATCH — create ignores display_order (see the xfail above).
    for position, d in enumerate(reversed(created)):
        await admin.ok(
            "PATCH", f"/apps/{app['id']}/dashboards/{d['id']}",
            json={"display_order": position},
        )

    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards")
    items = body["items"] if isinstance(body, dict) else body
    listed = [d["name"] for d in items if d["name"] in names]
    assert listed == list(reversed(names)), f"listing ignored display_order: {listed}"


async def test_list_dashboards_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/dashboards")).status_code == 403


# ── GET/PATCH/DELETE a single dashboard ───────────────────────────────────────


async def test_get_dashboard(admin: Api, app, dashboard):
    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert body["id"] == dashboard["id"]


async def test_get_unknown_dashboard_is_404(admin: Api, app):
    r = await admin.get(f"/apps/{app['id']}/dashboards/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_update_dashboard(admin: Api, app, dashboard):
    body = await admin.ok(
        "PATCH", f"/apps/{app['id']}/dashboards/{dashboard['id']}",
        json={"name": "Renamed", "description": "d", "layout": {"widgets": ["a"]}},
    )
    assert body["name"] == "Renamed"
    assert body["layout"]["widgets"] == ["a"]


async def test_update_dashboard_layout_survives_a_refetch(admin: Api, app, dashboard):
    layout = {"grid": [{"i": "w1", "x": 0, "y": 0, "w": 6, "h": 4}]}
    await admin.ok(
        "PATCH", f"/apps/{app['id']}/dashboards/{dashboard['id']}", json={"layout": layout}
    )
    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert body["layout"] == layout


async def test_delete_dashboard(admin: Api, app, dashboard):
    await admin.ok("DELETE", f"/apps/{app['id']}/dashboards/{dashboard['id']}", 204)
    r = await admin.get(f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert r.status_code == 404


async def test_delete_dashboard_forbidden_for_non_member(member: Api, app, dashboard):
    r = await member.delete(f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert r.status_code in (403, 404)


# ── PUT /apps/{app_id}/dashboards/reorder ─────────────────────────────────────


async def test_reorder_dashboards(admin: Api, app):
    created = [
        await admin.ok(
            "POST", f"/apps/{app['id']}/dashboards", 201,
            json={"name": unique("re"), "display_order": i},
        )
        for i in range(3)
    ]
    reversed_ids = [d["id"] for d in reversed(created)]

    await admin.ok(
        "PUT", f"/apps/{app['id']}/dashboards/reorder", 204,
        json={"ordered_ids": reversed_ids},
    )

    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards")
    items = body["items"] if isinstance(body, dict) else body
    by_id = {d["id"]: d["display_order"] for d in items}
    actual = [by_id[i] for i in reversed_ids]
    assert actual == sorted(actual), f"reorder did not take effect: {actual}"


async def test_reorder_reaches_the_published_app_without_a_republish(admin: Api, app):
    """The portal lists pages from the publish snapshot, frozen at publish, so
    a reorder never reached it. The order is now also kept in `app.config`,
    which the portal reads live; unknown ids are dropped."""
    created = [
        await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": unique("po")})
        for _ in range(3)
    ]
    wanted = [created[2]["id"], created[0]["id"], created[1]["id"]]
    await admin.ok("PUT", f"/apps/{app['id']}/dashboards/reorder", 204,
                   json={"ordered_ids": [*wanted, "00000000-0000-0000-0000-000000000000"]})

    live = await admin.ok("GET", f"/apps/{app['id']}")
    assert live["config"]["page_order"] == wanted


async def test_reorder_requires_ordered_ids(admin: Api, app):
    r = await admin.put(f"/apps/{app['id']}/dashboards/reorder", json={})
    assert r.status_code == 422


async def test_reorder_forbidden_for_non_member(member: Api, app, dashboard):
    r = await member.put(
        f"/apps/{app['id']}/dashboards/reorder", json={"ordered_ids": [dashboard["id"]]}
    )
    assert r.status_code == 403


# ── POST .../publish ──────────────────────────────────────────────────────────


async def test_publish_snapshots_the_layout(admin: Api, app, dashboard):
    await admin.ok(
        "PATCH", f"/apps/{app['id']}/dashboards/{dashboard['id']}",
        json={"layout": {"v": 1}},
    )
    published = await admin.ok("POST", f"/apps/{app['id']}/dashboards/{dashboard['id']}/publish")
    assert published["published_layout"] == {"v": 1}

    await admin.ok(
        "PATCH", f"/apps/{app['id']}/dashboards/{dashboard['id']}", json={"layout": {"v": 2}}
    )
    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert body["layout"] == {"v": 2}
    assert body["published_layout"] == {"v": 1}, (
        "a draft edit must not reach the published layout"
    )


async def test_publish_forbidden_for_non_member(member: Api, app, dashboard):
    r = await member.post(f"/apps/{app['id']}/dashboards/{dashboard['id']}/publish")
    assert r.status_code in (403, 404)


# ── The app in the path has to be the dashboard's own app ─────────────────────
#
# Every item route is `/apps/{app_id}/dashboards/{id}` — two identifiers for
# one row. The permission check hangs off `app_id`, but the row is loaded by
# `id`, so a caller with rights to ANY app could once reach a dashboard in a
# different one just by swapping the prefix. These two tests hold the pairing
# together: the mismatch is refused, and the matching path still works, so a
# fix can't be "refuse everything".


@pytest.fixture
async def sibling_app(admin: Api, org) -> dict:
    """A second app in the same org, so the caller is a legitimate member of
    both — this is about the id pairing, not about membership."""
    return await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Sibling")}
    )


async def test_a_dashboard_cannot_be_reached_through_another_app(
    admin: Api, app, dashboard, sibling_app
):
    other = sibling_app["id"]
    for method, path in (
        ("GET", ""),
        ("PATCH", ""),
        ("DELETE", ""),
        ("POST", "/publish"),
    ):
        r = await admin.request(
            method, f"/apps/{other}/dashboards/{dashboard['id']}{path}",
            json={"name": "Hijacked"} if method == "PATCH" else None,
        )
        assert r.status_code in (403, 404), (
            f"{method} /apps/{{sibling}}/dashboards/{{id}}{path} returned "
            f"{r.status_code}; the dashboard belongs to a different app"
        )

    # And nothing happened to it: not renamed, not published, not deleted.
    body = await admin.ok("GET", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    assert body["name"] == dashboard["name"]
    assert body["published_layout"] is None


async def test_the_dashboards_own_app_path_still_works(admin: Api, app, dashboard):
    body = await admin.ok(
        "PATCH", f"/apps/{app['id']}/dashboards/{dashboard['id']}",
        json={"name": "Renamed"},
    )
    assert body["name"] == "Renamed"


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_dashboard_routes_require_authentication(anon, app, dashboard):
    assert (await anon("GET", f"/apps/{app['id']}/dashboards")).status_code == 401
    assert (
        await anon("GET", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    ).status_code == 401
    assert (
        await anon("DELETE", f"/apps/{app['id']}/dashboards/{dashboard['id']}")
    ).status_code == 401
