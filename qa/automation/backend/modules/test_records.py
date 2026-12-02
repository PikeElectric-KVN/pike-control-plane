"""Module: `app/api/routes/records.py` — record CRUD, querying, CSV/Excel round-trips, tombstones."""
from __future__ import annotations

import io
import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def cols(table_with_fields):
    return table_with_fields["field_names"]


@pytest.fixture
def tid(table_with_fields):
    return table_with_fields["id"]


# ── POST /tables/{table_id}/records ───────────────────────────────────────────


async def test_create_record(admin: Api, tid, cols):
    body = await admin.ok(
        "POST", f"/tables/{tid}/records", 201,
        json={cols["text"]: "Alice", cols["number"]: 42, cols["bool"]: True},
    )
    assert body["id"]
    assert body[cols["text"]] == "Alice"
    assert body[cols["number"]] == 42
    assert body[cols["bool"]] is True


async def test_create_record_stamps_system_columns(admin: Api, tid, cols):
    body = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "x"})
    assert body.get("created_by") == admin.user_id
    assert body.get("created_on") or body.get("created_at")


async def test_create_record_coerces_types(admin: Api, tid, cols):
    """Values arrive from JSON/forms as strings and must land correctly typed."""
    body = await admin.ok(
        "POST", f"/tables/{tid}/records", 201,
        json={cols["number"]: "17.5", cols["bool"]: "true", cols["date"]: "2026-03-01"},
    )
    assert body[cols["number"]] == 17.5
    assert body[cols["bool"]] is True
    assert str(body[cols["date"]]).startswith("2026-03-01")


async def test_create_empty_record(admin: Api, tid):
    body = await admin.ok("POST", f"/tables/{tid}/records", 201, json={})
    assert body["id"], "a record with no user fields is still a row"


async def test_create_record_ignores_unknown_columns(admin: Api, tid, cols):
    """An unknown key must not become SQL — it is dropped, not injected."""
    r = await admin.post(
        f"/tables/{tid}/records",
        json={cols["text"]: "ok", "no_such_column_here": "boom"},
    )
    assert r.status_code in (201, 400, 422)
    if r.status_code == 201:
        assert "no_such_column_here" not in r.json()


async def test_create_record_forbidden_for_non_member(member: Api, tid, cols):
    r = await member.post(f"/tables/{tid}/records", json={cols["text"]: "x"})
    assert r.status_code in (403, 404)


# ── GET /tables/{table_id}/records ────────────────────────────────────────────


async def test_list_records(admin: Api, tid, cols):
    created = [
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: f"r{i}"})
        for i in range(3)
    ]
    body = await admin.ok("GET", f"/tables/{tid}/records")
    assert body["total"] == 3
    assert {c["id"] for c in created} == {r["id"] for r in body["items"]}


async def test_list_records_paginates(admin: Api, tid, cols):
    for i in range(5):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: f"p{i}"})

    page = await admin.ok("GET", f"/tables/{tid}/records", params={"limit": 2, "offset": 0})
    assert len(page["items"]) == 2
    assert page["total"] == 5

    rest = await admin.ok("GET", f"/tables/{tid}/records", params={"limit": 2, "offset": 4})
    assert len(rest["items"]) == 1


async def test_list_records_filter_col(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "keep"})
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "drop"})

    body = await admin.ok(
        "GET", f"/tables/{tid}/records",
        params={"filter_col": cols["text"], "filter_val": "keep"},
    )
    assert body["total"] == 1
    assert body["items"][0][cols["text"]] == "keep"


async def test_list_records_search(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "findable"})
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "other"})

    body = await admin.ok("GET", f"/tables/{tid}/records", params={"search": "finda"})
    assert [r[cols["text"]] for r in body["items"]] == ["findable"]


async def test_list_records_sorts(admin: Api, tid, cols):
    for v in ("c", "a", "b"):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: v})

    asc = await admin.ok(
        "GET", f"/tables/{tid}/records", params={"sort_col": cols["text"], "sort_dir": "asc"}
    )
    assert [r[cols["text"]] for r in asc["items"]] == ["a", "b", "c"]

    desc = await admin.ok(
        "GET", f"/tables/{tid}/records", params={"sort_col": cols["text"], "sort_dir": "desc"}
    )
    assert [r[cols["text"]] for r in desc["items"]] == ["c", "b", "a"]


async def test_list_records_rejects_bad_sort_dir(admin: Api, tid):
    r = await admin.get(f"/tables/{tid}/records", params={"sort_dir": "sideways"})
    assert r.status_code == 422


async def test_sort_col_is_not_sql_injectable(admin: Api, tid, cols):
    """`sort_col` reaches an ORDER BY as an identifier, so it must be quoted.

    The payload below is only dangerous if it is interpolated raw. Quoted, it
    becomes one nonexistent column name and the statement fails harmlessly —
    which is what this asserts: the injected DDL must not run, whatever status
    the request ends up with.
    """
    import sqlalchemy.exc

    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "safe"})

    try:
        r = await admin.get(
            f"/tables/{tid}/records",
            params={"sort_col": f"{cols['text']}; DROP TABLE users--", "sort_dir": "asc"},
        )
        assert r.status_code in (200, 400, 422, 500), f"unexpected {r.status_code}"
    except sqlalchemy.exc.ProgrammingError as exc:
        # Quoted into a single identifier → "column ... does not exist".
        assert "does not exist" in str(exc), f"unexpected database error: {exc}"

    # The decisive assertion: `users` survived, and the table still queries.
    assert (await admin.ok("GET", f"/users/me"))["id"] == admin.user_id, (
        "the users table was damaged — sort_col is interpolated unsafely"
    )
    still = await admin.ok("GET", f"/tables/{tid}/records")
    assert still["total"] == 1


@pytest.mark.parametrize(
    "op,value,expected",
    [
        ("eq", "alpha", ["alpha"]),
        ("neq", "alpha", ["beta"]),
        ("contains", "lph", ["alpha"]),
    ],
)
async def test_list_records_structured_filters(admin: Api, tid, cols, op, value, expected):
    import json

    for v in ("alpha", "beta"):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: v})

    filters = json.dumps([{"col": cols["text"], "op": op, "value": value}])
    body = await admin.ok("GET", f"/tables/{tid}/records", params={"filters": filters})
    assert sorted(r[cols["text"]] for r in body["items"]) == sorted(expected)


async def test_list_records_in_filter(admin: Api, tid, cols):
    import json

    for v in ("x", "y", "z"):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: v})

    filters = json.dumps([{"col": cols["text"], "op": "in", "values": ["x", "z"]}])
    body = await admin.ok("GET", f"/tables/{tid}/records", params={"filters": filters})
    assert sorted(r[cols["text"]] for r in body["items"]) == ["x", "z"]


async def test_malformed_filters_json_is_ignored_not_fatal(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "a"})
    body = await admin.ok("GET", f"/tables/{tid}/records", params={"filters": "{not json"})
    assert body["total"] == 1, "unparseable filters must degrade to no filter, not 500"


async def test_updated_since_supports_incremental_sync(admin: Api, tid, cols):
    """Regression: the query param was bound straight into `updated_at > :p`
    as a `str`, and asyncpg refuses a str for a datetime argument — so the
    documented offline-sync parameter errored on every call. It is now parsed to
    a naive UTC datetime to match the `TIMESTAMP` column."""
    first = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "old"})
    watermark = first.get("updated_on") or first.get("updated_at")

    second = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "new"})

    body = await admin.ok(
        "GET", f"/tables/{tid}/records", params={"updated_since": str(watermark)}
    )
    returned = {r["id"] for r in body["items"]}
    assert second["id"] in returned
    assert first["id"] not in returned, "updated_since is strictly greater-than"


# ── GET /tables/{table_id}/records/{record_id} ────────────────────────────────


async def test_get_record(admin: Api, tid, cols):
    created = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "one"})
    body = await admin.ok("GET", f"/tables/{tid}/records/{created['id']}")
    assert body["id"] == created["id"]
    assert body[cols["text"]] == "one"


async def test_get_unknown_record_is_404(admin: Api, tid):
    assert (await admin.get(f"/tables/{tid}/records/{uuid.uuid4()}")).status_code == 404


# ── PATCH /tables/{table_id}/records/{record_id} ──────────────────────────────


async def test_update_record(admin: Api, tid, cols):
    created = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "before"})
    body = await admin.ok(
        "PATCH", f"/tables/{tid}/records/{created['id']}", json={cols["text"]: "after"}
    )
    assert body[cols["text"]] == "after"

    refetched = await admin.ok("GET", f"/tables/{tid}/records/{created['id']}")
    assert refetched[cols["text"]] == "after"


async def test_update_record_is_partial(admin: Api, tid, cols):
    """An omitted column must keep its value, not be nulled."""
    created = await admin.ok(
        "POST", f"/tables/{tid}/records", 201,
        json={cols["text"]: "keep", cols["number"]: 5},
    )
    await admin.ok(
        "PATCH", f"/tables/{tid}/records/{created['id']}", json={cols["number"]: 6}
    )
    body = await admin.ok("GET", f"/tables/{tid}/records/{created['id']}")
    assert body[cols["text"]] == "keep"
    assert body[cols["number"]] == 6


async def test_update_unknown_record_is_404(admin: Api, tid, cols):
    r = await admin.patch(f"/tables/{tid}/records/{uuid.uuid4()}", json={cols["text"]: "x"})
    assert r.status_code == 404


# ── POST /tables/{table_id}/records/bulk ──────────────────────────────────────


async def test_bulk_create_records(admin: Api, tid, cols):
    payload = [{cols["text"]: f"bulk{i}", cols["number"]: i} for i in range(4)]
    body = await admin.ok("POST", f"/tables/{tid}/records/bulk", 201, json=payload)
    assert len(body) == 4

    listed = await admin.ok("GET", f"/tables/{tid}/records")
    assert listed["total"] == 4


async def test_bulk_create_empty_list(admin: Api, tid):
    body = await admin.ok("POST", f"/tables/{tid}/records/bulk", (201, 422), json=[])
    if body is not None:
        assert body == []


# ── DELETE /tables/{table_id}/records/{record_id} ─────────────────────────────


async def test_delete_record(admin: Api, tid, cols):
    created = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "bye"})
    await admin.ok("DELETE", f"/tables/{tid}/records/{created['id']}", 204)

    assert (await admin.get(f"/tables/{tid}/records/{created['id']}")).status_code == 404
    assert (await admin.ok("GET", f"/tables/{tid}/records"))["total"] == 0


async def test_delete_unknown_record_is_idempotent(admin: Api, tid):
    """Deleting a row that is not there succeeds rather than 404ing.

    Deliberate: offline clients replay queued deletes, and a 404 on the second
    attempt would strand the queue. The guarantee callers get is the
    post-condition (the row is absent), not that they were the one to remove it.
    """
    r = await admin.delete(f"/tables/{tid}/records/{uuid.uuid4()}")
    assert r.status_code == 204


# ── GET /tables/{table_id}/tombstones ─────────────────────────────────────────


async def test_tombstones_record_deletions(admin: Api, tid, cols):
    """Offline clients learn about deletions here — the row is gone, the id is not."""
    created = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "gone"})
    await admin.ok("DELETE", f"/tables/{tid}/records/{created['id']}", 204)

    body = await admin.ok("GET", f"/tables/{tid}/tombstones")
    assert created["id"] in str(body), f"deleted id missing from tombstones: {str(body)[:400]}"


async def test_tombstones_empty_when_nothing_deleted(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "alive"})
    body = await admin.ok("GET", f"/tables/{tid}/tombstones")
    ids = body.get("record_ids") or body.get("ids") or body.get("items") or []
    assert list(ids) == []


# ── CSV round-trip ────────────────────────────────────────────────────────────


async def test_export_csv_contains_rows(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "csvrow"})
    raw = await admin.ok("GET", f"/tables/{tid}/records/export-csv")
    body = raw.decode() if isinstance(raw, bytes) else str(raw)
    assert "csvrow" in body
    assert cols["text"] in body, "the CSV header must name the columns"


async def test_import_csv_creates_records(admin: Api, tid, cols):
    csv_body = f"{cols['text']},{cols['number']}\nimported-a,1\nimported-b,2\n"
    files = {"file": ("rows.csv", io.BytesIO(csv_body.encode()), "text/csv")}
    await admin.ok("POST", f"/tables/{tid}/records/import-csv", (200, 201), files=files)

    listed = await admin.ok("GET", f"/tables/{tid}/records")
    values = {r[cols["text"]] for r in listed["items"]}
    assert {"imported-a", "imported-b"} <= values


async def test_csv_round_trip_preserves_values(admin: Api, admin2_table_factory, cols, tid):
    """Export then re-import into a sibling table must reproduce the same rows."""
    await admin.ok(
        "POST", f"/tables/{tid}/records", 201,
        json={cols["text"]: "round", cols["number"]: 9},
    )
    raw = await admin.ok("GET", f"/tables/{tid}/records/export-csv")
    exported = raw.decode() if isinstance(raw, bytes) else str(raw)

    target = await admin2_table_factory(cols)
    files = {"file": ("rows.csv", io.BytesIO(exported.encode()), "text/csv")}
    await admin.ok(
        "POST", f"/tables/{target['id']}/records/import-csv", (200, 201), files=files
    )

    rows = await admin.ok("GET", f"/tables/{target['id']}/records")
    assert any(r[cols["text"]] == "round" and r[cols["number"]] == 9 for r in rows["items"]), (
        f"round-tripped row not found in {rows['items']}"
    )


async def test_export_excel_returns_a_workbook(admin: Api, tid, cols):
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "xl"})
    raw = await admin.ok("GET", f"/tables/{tid}/records/export-excel")
    data = raw if isinstance(raw, bytes) else str(raw).encode()
    assert data[:2] == b"PK", "an .xlsx file is a zip container and must start with PK"


# ── POST /tables/{table_id}/formula-preview ───────────────────────────────────


async def test_formula_preview_evaluates_against_supplied_values(admin: Api, tid, cols):
    """Preview computes the table's formula fields over an unsaved draft row."""
    calc = unique("total")
    await admin.ok(
        "POST", f"/tables/{tid}/fields", 201,
        json={
            "name": calc,
            "field_type": "formula",
            # Field references are brace-delimited; a bare name is not resolved.
            "formula": "{%s} * 2" % cols["number"],
            "result_format": "number",
        },
    )
    body = await admin.ok(
        "POST", f"/tables/{tid}/formula-preview", json={"values": {cols["number"]: 21}}
    )
    assert body[calc] == 42, f"preview returned {body}"


async def test_formula_preview_is_empty_without_formula_fields(admin: Api, tid, cols):
    body = await admin.ok(
        "POST", f"/tables/{tid}/formula-preview", json={"values": {cols["text"]: "x"}}
    )
    assert body == {}, "a table with no formula fields has nothing to preview"


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_record_routes_require_authentication(anon, tid):
    assert (await anon("GET", f"/tables/{tid}/records")).status_code == 401
    assert (await anon("POST", f"/tables/{tid}/records", json={})).status_code == 401


# ── local fixture ─────────────────────────────────────────────────────────────


@pytest.fixture
def admin2_table_factory(admin: Api, app):
    """Build a second table with the same column names as `table_with_fields`."""

    async def _make(cols):
        table = await admin.ok(
            "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("target")}
        )
        for role, field_type in (
            ("text", "text"),
            ("number", "number"),
            ("date", "date"),
            ("bool", "boolean"),
        ):
            await admin.ok(
                "POST", f"/tables/{table['id']}/fields", 201,
                json={"name": cols[role], "field_type": field_type},
            )
        return table

    return _make
