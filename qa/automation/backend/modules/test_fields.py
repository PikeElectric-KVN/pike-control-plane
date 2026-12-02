"""Module: `app/api/routes/fields.py` — field CRUD and the physical column each type provisions.

The data-type matrix is asserted against `information_schema.columns` rather
than against the API echo: a field row claiming `field_type="decimal"` over a
column Postgres actually created as `VARCHAR` is a silent data-corruption bug,
and the response body cannot reveal it.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


async def _column_type(db_session, qualified_table: str, column: str) -> str | None:
    schema, _, table = qualified_table.partition(".")
    row = (
        await db_session.execute(
            text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_schema = :s AND table_name = :t AND column_name = :c"
            ),
            {"s": schema, "t": table, "c": column},
        )
    ).first()
    return row[0] if row else None


async def _indexes_on(db_session, qualified_table: str) -> str:
    schema, _, table = qualified_table.partition(".")
    rows = await db_session.execute(
        text("SELECT indexdef FROM pg_indexes WHERE schemaname = :s AND tablename = :t"),
        {"s": schema, "t": table},
    )
    return "\n".join(r[0] for r in rows)


# ── POST /tables/{table_id}/fields ────────────────────────────────────────────


async def test_create_field(admin: Api, table):
    name = unique("title")
    body = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "label": "Title", "field_type": "text", "is_required": True},
    )
    assert body["name"] == name
    assert body["label"] == "Title"
    assert body["field_type"] == "text"
    assert body["is_required"] is True
    assert body["table_id"] == table["id"]


async def test_create_field_requires_name_and_type(admin: Api, table):
    assert (
        await admin.post(f"/tables/{table['id']}/fields", json={"name": "x"})
    ).status_code == 422
    assert (
        await admin.post(f"/tables/{table['id']}/fields", json={"field_type": "text"})
    ).status_code == 422


@pytest.mark.parametrize(
    "field_type,expected_sql_type",
    [
        ("text", "character varying"),
        ("textarea", "text"),
        ("number", "double precision"),
        ("integer", "integer"),
        ("bigint", "bigint"),
        ("smallint", "smallint"),
        ("decimal", "numeric"),
        ("currency", "numeric"),
        ("real", "real"),
        ("date", "date"),
        ("datetime", "timestamp without time zone"),
        ("time", "time without time zone"),
        ("timestamptz", "timestamp with time zone"),
        ("boolean", "boolean"),
        ("json", "json"),
        ("jsonb", "jsonb"),
        ("inet", "inet"),
        ("email", "character varying"),
        ("phone", "character varying"),
        ("url", "character varying"),
        ("rich_text", "text"),
        ("select", "character varying"),
    ],
)
async def test_field_type_maps_to_expected_postgres_column(
    admin: Api, table, db_session, field_type, expected_sql_type
):
    name = unique(f"f_{field_type}")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": field_type},
    )
    actual = await _column_type(db_session, table["physical_table_name"], name)
    assert actual == expected_sql_type, (
        f"field_type={field_type} provisioned {actual!r}, expected {expected_sql_type!r}"
    )


async def test_formula_field_has_no_physical_column(admin: Api, table, db_session):
    """Formula values are computed on read, so a stored column would go stale."""
    name = unique("calc")
    body = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "formula", "formula": "1 + 1"},
    )
    assert body["field_type"] == "formula"
    assert await _column_type(db_session, table["physical_table_name"], name) is None, (
        "a formula field must not materialise a physical column"
    )


async def test_unique_field_creates_a_unique_index(admin: Api, table, db_session):
    name = unique("sku")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text", "is_unique": True},
    )
    defs = await _indexes_on(db_session, table["physical_table_name"])
    assert "UNIQUE" in defs.upper() and name in defs, (
        f"no unique index covering {name} in:\n{defs}"
    )


async def test_unique_field_rejects_a_duplicate_value(admin: Api, table):
    """The index must actually reject a duplicate, not merely exist.

    Postgres does reject it — the write never lands. What is asserted here is
    only that the rejection reaches the caller as an error, by whatever route.
    The *shape* of that error is pinned separately below.
    """
    import sqlalchemy.exc

    name = unique("serial")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text", "is_unique": True},
    )
    await admin.ok("POST", f"/tables/{table['id']}/records", 201, json={name: "ABC-1"})

    try:
        dupe = await admin.post(f"/tables/{table['id']}/records", json={name: "ABC-1"})
    except sqlalchemy.exc.IntegrityError:
        pass  # surfaced as an unhandled exception — see the xfail below
    else:
        assert dupe.status_code >= 400, "a duplicate in a unique field must be refused"

    # Whichever way it failed, the duplicate must not have been stored.
    rows = await admin.ok(
        "GET", f"/tables/{table['id']}/records", params={"filter_col": name, "filter_val": "ABC-1"}
    )
    assert rows["total"] == 1, f"expected exactly one ABC-1 row, found {rows['total']}"


async def test_duplicate_in_unique_field_returns_a_client_error(admin: Api, table):
    """Regression: a unique-constraint violation on the record write path once escaped as
    asyncpg's UniqueViolationError, so a duplicate value was a 500 with no field name.
    """
    name = unique("serial")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text", "is_unique": True},
    )
    await admin.ok("POST", f"/tables/{table['id']}/records", 201, json={name: "DUP-1"})

    dupe = await admin.post(f"/tables/{table['id']}/records", json={name: "DUP-1"})
    assert 400 <= dupe.status_code < 500, (
        f"expected a client error for a duplicate value, got {dupe.status_code}"
    )


async def test_indexed_field_creates_an_index(admin: Api, table, db_session):
    name = unique("lookupcol")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text", "is_indexed": True},
    )
    defs = await _indexes_on(db_session, table["physical_table_name"])
    assert name in defs, f"no index covering {name} in:\n{defs}"


async def test_sequence_field_autonumbers_records(admin: Api, table):
    name = unique("ticket")
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={
            "name": name,
            "field_type": "sequence",
            "sequence_config": {"prefix": "TK-", "start": 100, "increment": 1},
        },
    )
    first = await admin.ok("POST", f"/tables/{table['id']}/records", 201, json={})
    second = await admin.ok("POST", f"/tables/{table['id']}/records", 201, json={})

    assert first[name] == "TK-100", f"first sequence value was {first[name]!r}"
    assert second[name] == "TK-101", f"second sequence value was {second[name]!r}"


async def test_sequence_field_is_readonly(admin: Api, table):
    body = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": unique("seq"), "field_type": "sequence"},
    )
    assert body["is_readonly"] is True, "a counter the user can overwrite is not a counter"


async def test_relation_field_targets_another_table(admin: Api, app, table):
    other = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("parent")}
    )
    body = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={
            "name": unique("parent_ref"),
            "field_type": "relation",
            "related_table_id": other["id"],
        },
    )
    assert body["related_table_id"] == other["id"]


async def test_create_field_forbidden_for_non_member(member: Api, table):
    r = await member.post(
        f"/tables/{table['id']}/fields", json={"name": unique("x"), "field_type": "text"}
    )
    assert r.status_code in (403, 404)


# ── GET /tables/{table_id}/fields ─────────────────────────────────────────────


async def test_list_fields(admin: Api, table_with_fields):
    body = await admin.ok("GET", f"/tables/{table_with_fields['id']}/fields")
    names = {f["name"] for f in body["items"]}
    for expected in table_with_fields["field_names"].values():
        assert expected in names


async def test_list_fields_is_unrestricted_for_admin(admin: Api, table_with_fields):
    body = await admin.ok("GET", f"/tables/{table_with_fields['id']}/fields")
    for f in body["items"]:
        assert f["restricted_hidden"] is False
        assert f["restricted_readonly"] is False


async def test_list_fields_paginates(admin: Api, table_with_fields):
    body = await admin.ok(
        "GET", f"/tables/{table_with_fields['id']}/fields", params={"limit": 1}
    )
    assert len(body["items"]) <= 1


async def test_list_fields_rejects_bad_pagination(admin: Api, table):
    assert (
        await admin.get(f"/tables/{table['id']}/fields", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/tables/{table['id']}/fields", params={"limit": 5000})
    ).status_code == 422


# ── PATCH /fields/{field_id} ──────────────────────────────────────────────────


async def test_rename_field_renames_the_column(admin: Api, table, db_session):
    old = unique("before")
    created = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": old, "field_type": "text"},
    )
    new = unique("after")
    body = await admin.ok("PATCH", f"/fields/{created['id']}", json={"name": new})
    assert body["name"] == new

    physical = table["physical_table_name"]
    assert await _column_type(db_session, physical, new) is not None, "new column name missing"
    assert await _column_type(db_session, physical, old) is None, "old column name still present"


async def test_change_field_type_alters_the_column(admin: Api, table, db_session):
    name = unique("morph")
    created = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text"},
    )
    assert await _column_type(db_session, table["physical_table_name"], name) == "character varying"

    await admin.ok("PATCH", f"/fields/{created['id']}", json={"field_type": "integer"})

    assert await _column_type(db_session, table["physical_table_name"], name) == "integer", (
        "changing field_type must issue the ALTER, not just update the metadata row"
    )


async def test_update_field_label_and_flags(admin: Api, table):
    created = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": unique("flags"), "field_type": "text"},
    )
    body = await admin.ok(
        "PATCH", f"/fields/{created['id']}",
        json={"label": "Nice Label", "is_required": True, "display_order": 7},
    )
    assert body["label"] == "Nice Label"
    assert body["is_required"] is True
    assert body["display_order"] == 7


async def test_update_unknown_field_is_404(admin: Api):
    assert (await admin.patch(f"/fields/{uuid.uuid4()}", json={"label": "x"})).status_code == 404


# ── DELETE /fields/{field_id} ─────────────────────────────────────────────────


async def test_delete_field_drops_the_column(admin: Api, table, db_session):
    name = unique("doomed")
    created = await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": name, "field_type": "text"},
    )
    await admin.ok("DELETE", f"/fields/{created['id']}", 204)

    listed = await admin.ok("GET", f"/tables/{table['id']}/fields")
    assert created["id"] not in [f["id"] for f in listed["items"]]
    assert await _column_type(db_session, table["physical_table_name"], name) is None, (
        "deleting a field must DROP its column"
    )


async def test_delete_unknown_field_is_404(admin: Api):
    assert (await admin.delete(f"/fields/{uuid.uuid4()}")).status_code == 404


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_field_routes_require_authentication(anon, table):
    assert (await anon("GET", f"/tables/{table['id']}/fields")).status_code == 401
    assert (await anon("POST", f"/tables/{table['id']}/fields", json={})).status_code == 401
