"""Module: `app/api/routes/sections.py` — app navigation sections, reorder, publish."""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def section(admin: Api, app):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/sections", 201,
        json={"name": unique("Section"), "description": "fixture"},
    )


# ── POST /apps/{app_id}/sections ──────────────────────────────────────────────


async def test_create_section(admin: Api, app):
    name = unique("Operations")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/sections", 201,
        json={"name": name, "description": "ops pages", "display_order": 3},
    )
    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["description"] == "ops pages"
    assert body["display_order"] == 3


async def test_create_section_with_content(admin: Api, app):
    content = {"blocks": [{"type": "text", "value": "hello"}]}
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/sections", 201,
        json={"name": unique("Rich"), "content": content},
    )
    assert body["content"] == content


async def test_create_section_requires_a_name(admin: Api, app):
    assert (await admin.post(f"/apps/{app['id']}/sections", json={})).status_code == 422


async def test_oversized_section_content_is_rejected(admin: Api, app):
    """Section content shares the custom-page size cap — prove it applies here."""
    r = await admin.post(
        f"/apps/{app['id']}/sections",
        json={"name": unique("Huge"), "content": {"html": "x" * (256 * 1024 + 1)}},
    )
    assert r.status_code in (400, 413, 422), (
        f"an over-cap section body was accepted with {r.status_code}"
    )


async def test_create_section_forbidden_for_non_member(member: Api, app):
    assert (
        await member.post(f"/apps/{app['id']}/sections", json={"name": "Trespass"})
    ).status_code == 403


# ── GET /apps/{app_id}/sections ───────────────────────────────────────────────


async def test_list_sections(admin: Api, app, section):
    body = await admin.ok("GET", f"/apps/{app['id']}/sections")
    items = body["items"] if isinstance(body, dict) else body
    assert section["id"] in [s["id"] for s in items]


async def test_list_sections_is_ordered(admin: Api, app):
    names = [unique("ord") for _ in range(3)]
    for position, name in enumerate(reversed(names)):
        await admin.ok(
            "POST", f"/apps/{app['id']}/sections", 201,
            json={"name": name, "display_order": position},
        )
    body = await admin.ok("GET", f"/apps/{app['id']}/sections")
    items = body["items"] if isinstance(body, dict) else body
    orders = [s["display_order"] for s in items if s["name"] in names]
    assert orders == sorted(orders), f"sections came back unordered: {orders}"


async def test_list_sections_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/sections")).status_code == 403


# ── GET/PATCH/DELETE /sections/{section_id} ───────────────────────────────────


async def test_get_section(admin: Api, section):
    assert (await admin.ok("GET", f"/sections/{section['id']}"))["id"] == section["id"]


async def test_get_unknown_section_is_404(admin: Api):
    assert (await admin.get(f"/sections/{uuid.uuid4()}")).status_code in (403, 404)


async def test_update_section(admin: Api, section):
    body = await admin.ok(
        "PATCH", f"/sections/{section['id']}",
        json={"name": "Renamed", "description": "d", "display_order": 9},
    )
    assert body["name"] == "Renamed"
    assert body["description"] == "d"
    assert body["display_order"] == 9


async def test_update_section_content_survives_a_refetch(admin: Api, section):
    content = {"blocks": [{"type": "chart", "id": "c1"}]}
    await admin.ok("PATCH", f"/sections/{section['id']}", json={"content": content})
    assert (await admin.ok("GET", f"/sections/{section['id']}"))["content"] == content


async def test_delete_section(admin: Api, app, section):
    await admin.ok("DELETE", f"/sections/{section['id']}", 204)

    body = await admin.ok("GET", f"/apps/{app['id']}/sections")
    items = body["items"] if isinstance(body, dict) else body
    assert section["id"] not in [s["id"] for s in items]


async def test_delete_section_forbidden_for_non_member(member: Api, section):
    assert (await member.delete(f"/sections/{section['id']}")).status_code in (403, 404)


# ── PUT /apps/{app_id}/sections/reorder ───────────────────────────────────────


async def test_reorder_sections(admin: Api, app):
    created = [
        await admin.ok(
            "POST", f"/apps/{app['id']}/sections", 201,
            json={"name": unique("re"), "display_order": i},
        )
        for i in range(3)
    ]
    reversed_ids = [s["id"] for s in reversed(created)]

    await admin.ok(
        "PUT", f"/apps/{app['id']}/sections/reorder", 204, json={"ordered_ids": reversed_ids}
    )

    body = await admin.ok("GET", f"/apps/{app['id']}/sections")
    items = body["items"] if isinstance(body, dict) else body
    by_id = {s["id"]: s["display_order"] for s in items}
    actual = [by_id[i] for i in reversed_ids]
    assert actual == sorted(actual), f"reorder did not take effect: {actual}"


async def test_reorder_requires_ordered_ids(admin: Api, app):
    assert (await admin.put(f"/apps/{app['id']}/sections/reorder", json={})).status_code == 422


async def test_reorder_forbidden_for_non_member(member: Api, app, section):
    r = await member.put(
        f"/apps/{app['id']}/sections/reorder", json={"ordered_ids": [section["id"]]}
    )
    assert r.status_code == 403


# ── POST /sections/{section_id}/publish ───────────────────────────────────────


async def test_publish_snapshots_the_content(admin: Api, section):
    await admin.ok("PATCH", f"/sections/{section['id']}", json={"content": {"v": 1}})
    published = await admin.ok("POST", f"/sections/{section['id']}/publish")
    assert published["published_content"] == {"v": 1}

    await admin.ok("PATCH", f"/sections/{section['id']}", json={"content": {"v": 2}})
    body = await admin.ok("GET", f"/sections/{section['id']}")
    assert body["content"] == {"v": 2}
    assert body["published_content"] == {"v": 1}, (
        "a draft edit must not reach the published content"
    )


async def test_publish_forbidden_for_non_member(member: Api, section):
    assert (await member.post(f"/sections/{section['id']}/publish")).status_code in (403, 404)


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_section_routes_require_authentication(anon, app, section):
    assert (await anon("GET", f"/apps/{app['id']}/sections")).status_code == 401
    assert (await anon("GET", f"/sections/{section['id']}")).status_code == 401
    assert (await anon("DELETE", f"/sections/{section['id']}")).status_code == 401
