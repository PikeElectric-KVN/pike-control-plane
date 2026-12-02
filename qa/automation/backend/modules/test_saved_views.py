"""Module: `app/api/routes/saved_views.py` — per-table grid layouts (filters, sort, columns).

The behaviour worth defending here is scoping. A table is visible org-wide, so
two apps can both use it, and each must keep its own saved views and its own
default. That scoping keys off the *acting* app (`X-Pike-App-Id`), not the
table's owner — so these tests exercise the header explicitly.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def saved_view(admin: Api, table_with_fields):
    return await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/views", 201,
        json={"name": unique("Mine"), "config": {"view_type": "grid"}},
    )


# ── POST /tables/{table_id}/views ─────────────────────────────────────────────


async def test_create_saved_view(admin: Api, table_with_fields):
    name = unique("Open Items")
    body = await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/views", 201,
        json={"name": name, "config": {"view_type": "grid", "sort_dir": "desc"}},
    )
    assert body["name"] == name
    assert body["table_id"] == table_with_fields["id"]
    assert body["is_default"] is False
    assert body["created_by"] == admin.user_id


async def test_config_round_trips_in_full(admin: Api, table_with_fields):
    cols = table_with_fields["field_names"]
    config = {
        "view_type": "grid",
        "filters": {"status": "open"},
        "sort_col": cols["text"],
        "sort_dir": "desc",
        "hidden_cols": [cols["bool"]],
        "col_order": [cols["text"], cols["number"]],
        "col_widths": {cols["text"]: 240},
    }
    created = await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/views", 201,
        json={"name": unique("Full"), "config": config},
    )
    for key, expected in config.items():
        assert created["config"][key] == expected, f"{key} did not round-trip"


async def test_config_defaults_are_applied(admin: Api, table_with_fields):
    body = await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/views", 201,
        json={"name": unique("Bare"), "config": {}},
    )
    assert body["config"]["view_type"] == "grid"
    assert body["config"]["sort_dir"] == "asc"
    assert body["config"]["hidden_cols"] == []


async def test_create_saved_view_requires_a_name(admin: Api, table_with_fields):
    r = await admin.post(f"/tables/{table_with_fields['id']}/views", json={"config": {}})
    assert r.status_code == 422


async def test_create_saved_view_forbidden_for_non_member(member: Api, table):
    r = await member.post(f"/tables/{table['id']}/views", json={"name": "X", "config": {}})
    assert r.status_code in (403, 404)


# ── GET /tables/{table_id}/views ──────────────────────────────────────────────


async def test_list_saved_views(admin: Api, table_with_fields, saved_view):
    body = await admin.ok("GET", f"/tables/{table_with_fields['id']}/views")
    assert saved_view["id"] in [v["id"] for v in body]


async def test_saved_views_are_ordered_by_creation(admin: Api, table_with_fields):
    names = [unique("seq") for _ in range(3)]
    for name in names:
        await admin.ok(
            "POST", f"/tables/{table_with_fields['id']}/views", 201,
            json={"name": name, "config": {}},
        )
    body = await admin.ok("GET", f"/tables/{table_with_fields['id']}/views")
    assert [v["name"] for v in body if v["name"] in names] == names


# ── Default handling ──────────────────────────────────────────────────────────


async def test_marking_a_view_default_clears_the_previous_one(admin: Api, table_with_fields):
    tid = table_with_fields["id"]
    first = await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("First"), "config": {}, "is_default": True},
    )
    second = await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("Second"), "config": {}, "is_default": True},
    )

    body = await admin.ok("GET", f"/tables/{tid}/views")
    defaults = [v["id"] for v in body if v["is_default"]]
    assert defaults == [second["id"]], f"expected exactly one default, got {defaults}"
    assert first["id"] not in defaults


async def test_promoting_an_existing_view_to_default_demotes_the_other(admin: Api, table_with_fields):
    tid = table_with_fields["id"]
    first = await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("A"), "config": {}, "is_default": True},
    )
    second = await admin.ok("POST", f"/tables/{tid}/views", 201, json={"name": unique("B"), "config": {}})

    await admin.ok("PATCH", f"/tables/{tid}/views/{second['id']}", json={"is_default": True})

    body = await admin.ok("GET", f"/tables/{tid}/views")
    by_id = {v["id"]: v["is_default"] for v in body}
    assert by_id[second["id"]] is True
    assert by_id[first["id"]] is False


async def test_two_apps_sharing_a_table_keep_separate_views(admin: Api, org, app, table_with_fields):
    """Saved views belong to the acting app, not to the table."""
    tid = table_with_fields["id"]
    other_app = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Second App")}
    )

    owner_view = await admin.ok(
        "POST", f"/tables/{tid}/views", 201, json={"name": unique("OwnerView"), "config": {}}
    )
    guest_view = await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("GuestView"), "config": {}},
        headers={"X-Pike-App-Id": other_app["id"]},
    )

    owner_list = [v["id"] for v in await admin.ok("GET", f"/tables/{tid}/views")]
    guest_list = [
        v["id"]
        for v in await admin.ok(
            "GET", f"/tables/{tid}/views", headers={"X-Pike-App-Id": other_app["id"]}
        )
    ]

    assert owner_view["id"] in owner_list
    assert guest_view["id"] not in owner_list, "the second app's view leaked into the owner's list"
    assert guest_view["id"] in guest_list
    assert owner_view["id"] not in guest_list, "the owner's view leaked into the second app's list"


async def test_each_app_keeps_its_own_default(admin: Api, org, app, table_with_fields):
    tid = table_with_fields["id"]
    other_app = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Third App")}
    )

    owner_default = await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("OwnerDefault"), "config": {}, "is_default": True},
    )
    await admin.ok(
        "POST", f"/tables/{tid}/views", 201,
        json={"name": unique("GuestDefault"), "config": {}, "is_default": True},
        headers={"X-Pike-App-Id": other_app["id"]},
    )

    owner_views = await admin.ok("GET", f"/tables/{tid}/views")
    still_default = next(v for v in owner_views if v["id"] == owner_default["id"])
    assert still_default["is_default"] is True, (
        "another app setting its own default must not clear this app's"
    )


# ── PATCH / DELETE ────────────────────────────────────────────────────────────


async def test_update_saved_view_name_and_config(admin: Api, table_with_fields, saved_view):
    tid = table_with_fields["id"]
    body = await admin.ok(
        "PATCH", f"/tables/{tid}/views/{saved_view['id']}",
        json={"name": "Renamed", "config": {"view_type": "kanban", "sort_dir": "desc"}},
    )
    assert body["name"] == "Renamed"
    assert body["config"]["view_type"] == "kanban"
    assert body["config"]["sort_dir"] == "desc"


async def test_update_unknown_saved_view_is_404(admin: Api, table_with_fields):
    r = await admin.patch(
        f"/tables/{table_with_fields['id']}/views/{uuid.uuid4()}", json={"name": "X"}
    )
    assert r.status_code == 404


async def test_a_view_cannot_be_updated_through_the_wrong_table(
    admin: Api, app, table_with_fields, saved_view
):
    other = await admin.ok("POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("other")})
    r = await admin.patch(f"/tables/{other['id']}/views/{saved_view['id']}", json={"name": "X"})
    assert r.status_code == 404, "the view must be addressed under its own table"


async def test_delete_saved_view(admin: Api, table_with_fields, saved_view):
    tid = table_with_fields["id"]
    await admin.ok("DELETE", f"/tables/{tid}/views/{saved_view['id']}", 204)

    body = await admin.ok("GET", f"/tables/{tid}/views")
    assert saved_view["id"] not in [v["id"] for v in body]


async def test_delete_unknown_saved_view_is_404(admin: Api, table_with_fields):
    r = await admin.delete(f"/tables/{table_with_fields['id']}/views/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_another_app_cannot_delete_this_apps_view(
    admin: Api, org, table_with_fields, saved_view
):
    other_app = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Fourth App")}
    )
    r = await admin.delete(
        f"/tables/{table_with_fields['id']}/views/{saved_view['id']}",
        headers={"X-Pike-App-Id": other_app["id"]},
    )
    assert r.status_code == 404, "an app must not be able to delete another app's layout"


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_saved_view_routes_require_authentication(anon, table_with_fields, saved_view):
    tid = table_with_fields["id"]
    assert (await anon("GET", f"/tables/{tid}/views")).status_code == 401
    assert (await anon("DELETE", f"/tables/{tid}/views/{saved_view['id']}")).status_code == 401
