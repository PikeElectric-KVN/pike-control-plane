"""Module: `app/api/routes/reports.py` — report CRUD, data fetch, export/import, publish.

`report_type` is load-bearing here: it selects the permission resource
(`chart`/`kanban`/`map`/`schedule`/`timesheet`, else plain `report`), so the
same route enforces a different permission depending on the row's own data.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def report(admin: Api, app, table_with_fields):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={
            "name": unique("Summary"),
            "report_type": "table",
            "table_id": table_with_fields["id"],
            "config": {"columns": []},
        },
    )


# ── POST /apps/{app_id}/reports ───────────────────────────────────────────────


async def test_create_report(admin: Api, app, table_with_fields):
    name = unique("Pipeline")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={
            "name": name,
            "report_type": "chart",
            "table_id": table_with_fields["id"],
            "config": {"chart": "bar", "x": "status"},
        },
    )
    assert body["name"] == name
    assert body["report_type"] == "chart"
    assert body["app_id"] == app["id"]
    assert body["config"]["chart"] == "bar"


@pytest.mark.parametrize(
    "report_type", ["table", "chart", "kanban", "map", "schedule", "timesheet"]
)
async def test_create_report_of_each_type(admin: Api, app, table_with_fields, report_type):
    """Every report_type the permission map knows about must be creatable."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={
            "name": unique(report_type),
            "report_type": report_type,
            "table_id": table_with_fields["id"],
        },
    )
    assert body["report_type"] == report_type

    # ...and immediately readable back through the type-specific permission path.
    assert (await admin.ok("GET", f"/reports/{body['id']}"))["report_type"] == report_type


async def test_create_report_requires_name_and_type(admin: Api, app):
    assert (
        await admin.post(f"/apps/{app['id']}/reports", json={"report_type": "table"})
    ).status_code == 422
    assert (
        await admin.post(f"/apps/{app['id']}/reports", json={"name": "No Type"})
    ).status_code == 422


async def test_create_report_forbidden_for_non_member(member: Api, app):
    r = await member.post(
        f"/apps/{app['id']}/reports", json={"name": "X", "report_type": "table"}
    )
    assert r.status_code == 403


async def test_report_can_be_bound_to_a_view_instead_of_a_table(admin: Api, app, table_with_fields):
    view = await admin.ok(
        "POST", f"/apps/{app['id']}/views", 201,
        json={
            "name": unique("v"),
            "sql_query": f"SELECT * FROM {table_with_fields['physical_table_name']}",
        },
    )
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={"name": unique("ViewReport"), "report_type": "table", "view_id": view["id"]},
    )
    assert body["view_id"] == view["id"]
    assert body["table_id"] is None


# ── GET /apps/{app_id}/reports ────────────────────────────────────────────────


async def test_list_reports(admin: Api, app, report):
    assert_contains(await admin.ok("GET", f"/apps/{app['id']}/reports"), report["id"], "report")


async def test_list_reports_paginates(admin: Api, app, table_with_fields):
    for _ in range(3):
        await admin.ok(
            "POST", f"/apps/{app['id']}/reports", 201,
            json={
                "name": unique("page"),
                "report_type": "table",
                "table_id": table_with_fields["id"],
            },
        )
    body = await admin.ok("GET", f"/apps/{app['id']}/reports", params={"limit": 2, "offset": 0})
    assert len(body["items"]) == 2
    assert body["total"] >= 3

    second = await admin.ok(
        "GET", f"/apps/{app['id']}/reports", params={"limit": 2, "offset": 2}
    )
    first_ids = {r["id"] for r in body["items"]}
    assert not first_ids & {r["id"] for r in second["items"]}, "pages must not overlap"


# ── GET/PATCH/DELETE /reports/{report_id} ─────────────────────────────────────


async def test_get_report(admin: Api, report):
    assert (await admin.ok("GET", f"/reports/{report['id']}"))["id"] == report["id"]


async def test_get_unknown_report_is_404(admin: Api):
    assert (await admin.get(f"/reports/{uuid.uuid4()}")).status_code in (403, 404)


async def test_update_report(admin: Api, report):
    body = await admin.ok(
        "PATCH", f"/reports/{report['id']}",
        json={"name": "Renamed Report", "config": {"columns": ["a", "b"]}},
    )
    assert body["name"] == "Renamed Report"
    assert body["config"]["columns"] == ["a", "b"]


async def test_update_report_config_survives_a_refetch(admin: Api, report):
    await admin.ok(
        "PATCH", f"/reports/{report['id']}", json={"config": {"group_by": "owner", "n": 5}}
    )
    body = await admin.ok("GET", f"/reports/{report['id']}")
    assert body["config"] == {"group_by": "owner", "n": 5}


async def test_delete_report(admin: Api, app, report):
    await admin.ok("DELETE", f"/reports/{report['id']}", 204)

    listed = await admin.ok("GET", f"/apps/{app['id']}/reports")
    assert report["id"] not in [r["id"] for r in listed["items"]]


# ── GET /reports/{report_id}/data ─────────────────────────────────────────────


async def test_report_data_returns_the_underlying_rows(admin: Api, report, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(3):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"row-{i}"})

    body = await admin.ok("GET", f"/reports/{report['id']}/data")
    assert len(body["rows"]) >= 3, f"expected the 3 records back, got {body}"


async def test_report_data_respects_limit(admin: Api, report, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(5):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"row-{i}"})

    body = await admin.ok("GET", f"/reports/{report['id']}/data", params={"limit": 2})
    assert len(body["rows"]) <= 2


async def test_report_data_rejects_an_out_of_range_limit(admin: Api, report):
    assert (
        await admin.get(f"/reports/{report['id']}/data", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/reports/{report['id']}/data", params={"limit": 99999})
    ).status_code == 422


async def test_report_data_search_narrows_the_rows(admin: Api, report, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    needle = unique("findme")
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: needle})
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "unrelated"})

    body = await admin.ok("GET", f"/reports/{report['id']}/data", params={"search": needle})
    assert body["rows"], "search found nothing for a value that exists"
    assert all(needle in str(r) for r in body["rows"]), (
        f"search returned non-matching rows: {body['rows']}"
    )


async def test_report_data_accepts_a_wellformed_scope_chain(admin: Api, report):
    body = await admin.ok(
        "GET", f"/reports/{report['id']}/data", params={"scope_chain": "[]"}
    )
    assert "rows" in body


# Regression: both params went straight to `json.loads` with no guard, and
# `json.JSONDecodeError` is not a `PikeException` — so a malformed query string
# fell through to the catch-all handler and answered 500 for plainly bad input.
@pytest.mark.parametrize("param", ["scope_chain", "lookup_matches"])
async def test_report_data_rejects_malformed_json_params(admin: Api, report, param):
    r = await admin.get(f"/reports/{report['id']}/data", params={param: "{not json"})
    assert r.status_code != 200, "malformed JSON must not be treated as an empty value"
    assert r.status_code < 500, f"malformed JSON should be a client error, got {r.status_code}"


# ── Export / import ───────────────────────────────────────────────────────────


async def test_export_report(admin: Api, report, table_with_fields):
    bundle = await admin.ok("GET", f"/reports/{report['id']}/export")
    assert bundle["format"] == "pike-report"
    assert bundle["report"]["name"] == report["name"]
    assert bundle["report"]["table_id"] == table_with_fields["id"]
    assert "published_config" not in bundle["report"], "exports must not carry published state"


async def test_export_then_import_round_trips(admin: Api, app, report):
    bundle = await admin.ok("GET", f"/reports/{report['id']}/export")
    imported = await admin.ok(
        "POST", f"/apps/{app['id']}/reports/import", (200, 201), json=bundle
    )
    new_id = imported["report_id"]
    assert new_id != report["id"], "import must mint a fresh report id"

    copy = await admin.ok("GET", f"/reports/{new_id}")
    assert copy["name"] == report["name"]
    assert copy["published_config"] is None, "imports arrive as drafts"


async def test_import_rejects_a_document_without_the_format_marker(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/reports/import", json={"report": {"name": "Smuggled"}}
    )
    assert r.status_code in (400, 422)


async def test_import_rejects_a_report_without_a_name(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/reports/import",
        json={"format": "pike-report", "version": 1, "report": {"report_type": "table"}},
    )
    assert r.status_code in (400, 422)


# ── POST /reports/{report_id}/publish ─────────────────────────────────────────


async def test_publish_snapshots_the_current_config(admin: Api, report):
    await admin.ok("PATCH", f"/reports/{report['id']}", json={"config": {"v": 1}})
    published = await admin.ok("POST", f"/reports/{report['id']}/publish")
    assert published["published_config"] == {"v": 1}

    # A later draft edit must not leak into the published snapshot.
    await admin.ok("PATCH", f"/reports/{report['id']}", json={"config": {"v": 2}})
    body = await admin.ok("GET", f"/reports/{report['id']}")
    assert body["config"] == {"v": 2}
    assert body["published_config"] == {"v": 1}, (
        "editing a draft must not silently republish it"
    )


async def test_publish_forbidden_for_non_member(member: Api, report):
    assert (await member.post(f"/reports/{report['id']}/publish")).status_code in (403, 404)


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_report_routes_require_authentication(anon, app, report):
    assert (await anon("GET", f"/apps/{app['id']}/reports")).status_code == 401
    assert (await anon("GET", f"/reports/{report['id']}")).status_code == 401
    assert (await anon("GET", f"/reports/{report['id']}/data")).status_code == 401
