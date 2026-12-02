"""Module: `app/api/routes/data_grids.py` — embeddable editable grids bound to a table."""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def grid(admin: Api, app, table_with_fields):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={"table_id": table_with_fields["id"], "name": unique("Grid")},
    )


# ── POST /apps/{app_id}/data-grids ────────────────────────────────────────────


async def test_create_data_grid(admin: Api, app, table_with_fields):
    name = unique("Line Items")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={"table_id": table_with_fields["id"], "name": name, "description": "child rows"},
    )
    assert body["name"] == name
    assert body["table_id"] == table_with_fields["id"]
    assert body["app_id"] == app["id"]
    assert body["description"] == "child rows"


async def test_create_data_grid_applies_defaults(admin: Api, app, table_with_fields):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={"table_id": table_with_fields["id"], "name": unique("Defaults")},
    )
    assert body["is_editable"] is True
    assert body["save_mode"] == "batch"
    assert body["freeze_first_column"] is False
    assert body["show_totals_row"] is False


async def test_create_data_grid_honours_explicit_flags(admin: Api, app, table_with_fields):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Flags"),
            "is_editable": False,
            "save_mode": "row",
            "freeze_first_column": True,
            "show_totals_row": True,
        },
    )
    assert body["is_editable"] is False
    assert body["save_mode"] == "row"
    assert body["freeze_first_column"] is True
    assert body["show_totals_row"] is True


async def test_column_overrides_round_trip(admin: Api, app, table_with_fields):
    cols = table_with_fields["field_names"]
    overrides = {cols["text"]: {"width": 300, "label": "Title", "hidden": False}}
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Overrides"),
            "column_overrides": overrides,
        },
    )
    assert body["column_overrides"][cols["text"]] == overrides[cols["text"]]

    refetched = await admin.ok("GET", f"/data-grids/{body['id']}")
    assert refetched["column_overrides"][cols["text"]] == overrides[cols["text"]]


async def test_system_columns_are_hidden_by_default(admin: Api, app, table_with_fields):
    """A new grid must not surface `id`/`created_at`/… to end users unasked."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={"table_id": table_with_fields["id"], "name": unique("SysCols")},
    )
    overrides = body["column_overrides"]
    for system_col in ("id", "created_at", "created_by", "created_on"):
        assert overrides.get(system_col, {}).get("hidden") is True, (
            f"system column {system_col} is not hidden by default: {overrides}"
        )


async def test_an_explicit_override_is_not_clobbered_by_the_system_defaults(
    admin: Api, app, table_with_fields
):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Unhide"),
            "column_overrides": {"created_at": {"hidden": False, "label": "Logged"}},
        },
    )
    assert body["column_overrides"]["created_at"] == {"hidden": False, "label": "Logged"}, (
        "the system-column defaults overwrote an explicit caller choice"
    )


async def test_unknown_save_mode_is_rejected(admin: Api, app, table_with_fields):
    r = await admin.post(
        f"/apps/{app['id']}/data-grids",
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Bad"),
            "save_mode": "immediate",
        },
    )
    assert r.status_code in (400, 422), f"an unknown save_mode was accepted: {r.status_code}"
    assert "save_mode" in r.text


async def test_create_data_grid_requires_table_and_name(admin: Api, app, table):
    assert (
        await admin.post(f"/apps/{app['id']}/data-grids", json={"name": "No Table"})
    ).status_code == 422
    assert (
        await admin.post(f"/apps/{app['id']}/data-grids", json={"table_id": table["id"]})
    ).status_code == 422


async def test_create_data_grid_forbidden_for_non_member(member: Api, app, table):
    r = await member.post(
        f"/apps/{app['id']}/data-grids", json={"table_id": table["id"], "name": "X"}
    )
    assert r.status_code == 403


# ── GET /apps/{app_id}/data-grids ─────────────────────────────────────────────


async def test_list_data_grids(admin: Api, app, grid):
    body = await admin.ok("GET", f"/apps/{app['id']}/data-grids")
    assert grid["id"] in [g["id"] for g in body]


async def test_list_data_grids_filtered_by_table(admin: Api, app, table_with_fields, grid):
    """`?table_id=` must narrow to that table's grids and exclude the rest."""
    other_table = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("other")}
    )
    other_grid = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={"table_id": other_table["id"], "name": unique("Other")},
    )

    body = await admin.ok(
        "GET", f"/apps/{app['id']}/data-grids", params={"table_id": table_with_fields["id"]}
    )
    ids = [g["id"] for g in body]
    assert grid["id"] in ids
    assert other_grid["id"] not in ids, "the table filter let through another table's grid"


async def test_list_data_grids_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/data-grids")).status_code == 403


# ── GET /data-grids/{grid_id} ─────────────────────────────────────────────────


async def test_get_data_grid(admin: Api, grid):
    assert (await admin.ok("GET", f"/data-grids/{grid['id']}"))["id"] == grid["id"]


async def test_get_unknown_data_grid_is_404(admin: Api):
    assert (await admin.get(f"/data-grids/{uuid.uuid4()}")).status_code == 404


async def test_get_data_grid_forbidden_for_non_member(member: Api, grid):
    assert (await member.get(f"/data-grids/{grid['id']}")).status_code in (403, 404)


# ── PUT /data-grids/{grid_id} ─────────────────────────────────────────────────


async def test_update_data_grid(admin: Api, grid):
    body = await admin.ok(
        "PUT", f"/data-grids/{grid['id']}",
        json={"name": "Renamed Grid", "is_editable": False, "show_totals_row": True},
    )
    assert body["name"] == "Renamed Grid"
    assert body["is_editable"] is False
    assert body["show_totals_row"] is True


async def test_update_leaves_unsent_fields_alone(admin: Api, app, table_with_fields):
    """A partial PUT must not reset the flags it didn't mention."""
    created = await admin.ok(
        "POST", f"/apps/{app['id']}/data-grids", 201,
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Partial"),
            "freeze_first_column": True,
            "save_mode": "row",
        },
    )
    body = await admin.ok("PUT", f"/data-grids/{created['id']}", json={"name": "Just A Rename"})
    assert body["name"] == "Just A Rename"
    assert body["freeze_first_column"] is True, "an unsent flag was reset"
    assert body["save_mode"] == "row", "an unsent save_mode was reset"


async def test_update_unknown_data_grid_is_404(admin: Api):
    r = await admin.put(f"/data-grids/{uuid.uuid4()}", json={"name": "X"})
    assert r.status_code == 404


async def test_update_data_grid_forbidden_for_non_member(member: Api, grid):
    assert (await member.put(f"/data-grids/{grid['id']}", json={"name": "X"})).status_code in (
        403,
        404,
    )


# ── DELETE /data-grids/{grid_id} ──────────────────────────────────────────────


async def test_delete_data_grid(admin: Api, app, grid):
    await admin.ok("DELETE", f"/data-grids/{grid['id']}", 204)
    assert (await admin.get(f"/data-grids/{grid['id']}")).status_code == 404

    body = await admin.ok("GET", f"/apps/{app['id']}/data-grids")
    assert grid["id"] not in [g["id"] for g in body]


async def test_delete_unknown_data_grid_is_404(admin: Api):
    assert (await admin.delete(f"/data-grids/{uuid.uuid4()}")).status_code == 404


async def test_delete_data_grid_forbidden_for_non_member(member: Api, grid):
    assert (await member.delete(f"/data-grids/{grid['id']}")).status_code in (403, 404)


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_data_grid_routes_require_authentication(anon, app, grid):
    assert (await anon("GET", f"/apps/{app['id']}/data-grids")).status_code == 401
    assert (await anon("GET", f"/data-grids/{grid['id']}")).status_code == 401
    assert (await anon("DELETE", f"/data-grids/{grid['id']}")).status_code == 401
