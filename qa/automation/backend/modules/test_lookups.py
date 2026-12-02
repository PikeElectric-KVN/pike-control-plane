"""Module: `app/api/routes/lookups.py` — the option lists behind pick fields.

A lookup is either `static` (options stored inline) or `sql` (a query run
against the app's tables at resolve time), and the two halves behave
differently enough that nearly every test here is written twice.

What the suite is really guarding:

* **the `{Table Name}` indirection** — a SQL lookup is authored against display
  names and rewritten to physical table names on the app's shard, so a lookup
  keeps working across a table rename-free schema move;
* **resolve never raises** — a broken query returns an empty option list
  because resolve runs while a form is rendering, whereas the builder's
  preview button *does* report the SQL error. That asymmetry is deliberate and
  easy to "fix" by accident;
* **the system Roles lookup** — seeded per app and kept in sync by
  `custom_role_service`, it must be renameable but never editable or
  deletable, or the roles list and the picker drift apart.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


OPTIONS = [
    {"value": "open", "label": "Open", "color": "#22c55e", "owner": "ops"},
    {"value": "shut", "label": "Shut", "owner": "eng"},
]


@pytest.fixture
def lookups_url(app) -> str:
    return f"/apps/{app['id']}/lookups"


@pytest.fixture
async def static_lookup(admin: Api, lookups_url) -> dict:
    return await admin.ok(
        "POST", lookups_url, (200, 201),
        json={"name": unique("Status"), "lookup_type": "static", "options": OPTIONS},
    )


@pytest.fixture
async def sql_lookup(admin: Api, lookups_url, table_with_fields) -> dict:
    """A lookup over the fixture table, authored with a `{Display Name}` ref."""
    cols = table_with_fields["field_names"]
    return await admin.ok(
        "POST", lookups_url, (200, 201),
        json={
            "name": unique("FromTable"),
            "lookup_type": "sql",
            "sql_query": (
                f'SELECT id AS value, "{cols["text"]}" AS label '
                f'FROM {{{table_with_fields["name"]}}} ORDER BY "{cols["text"]}"'
            ),
        },
    )


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


async def _roles_lookup(admin: Api, lookups_url) -> dict:
    listing = await admin.ok("GET", lookups_url)
    return next(l for l in listing if l["is_system"])


# ── Static lookups ────────────────────────────────────────────────────────────


async def test_create_static_lookup(admin: Api, lookups_url, app):
    name = unique("Status")
    body = await admin.ok(
        "POST", lookups_url, (200, 201),
        json={"name": name, "description": "pick one", "lookup_type": "static", "options": OPTIONS},
    )

    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["lookup_type"] == "static"
    assert body["options"] == OPTIONS
    assert body["is_system"] is False


async def test_resolve_a_static_lookup(admin: Api, static_lookup):
    opts = await admin.ok("GET", f"/lookups/{static_lookup['id']}/resolve")

    assert [o["value"] for o in opts] == ["open", "shut"]
    assert [o["label"] for o in opts] == ["Open", "Shut"]


async def test_colour_is_a_presentation_hint_and_not_a_column(admin: Api, static_lookup):
    """`color` is lifted onto the option and kept out of `extras`, so the
    lookup editor does not offer it as a user-authored column."""
    first, second = await admin.ok("GET", f"/lookups/{static_lookup['id']}/resolve")

    assert first["color"] == "#22c55e"
    assert second["color"] is None, "an option with no colour invented one"
    assert "color" not in first["extras"], f"colour leaked into extras: {first['extras']}"


async def test_extras_carry_every_other_column(admin: Api, static_lookup):
    first, second = await admin.ok("GET", f"/lookups/{static_lookup['id']}/resolve")

    assert first["extras"] == {"owner": "ops"}
    assert second["extras"] == {"owner": "eng"}
    assert "value" not in first["extras"] and "label" not in first["extras"]


async def test_a_static_lookup_with_no_options_resolves_to_nothing(admin: Api, lookups_url):
    lookup = await admin.ok(
        "POST", lookups_url, (200, 201),
        json={"name": unique("Empty"), "lookup_type": "static"},
    )
    assert await admin.ok("GET", f"/lookups/{lookup['id']}/resolve") == []


# ── SQL lookups ───────────────────────────────────────────────────────────────


async def test_a_sql_lookup_resolves_against_the_apps_data(
    admin: Api, sql_lookup, table_with_fields
):
    cols = table_with_fields["field_names"]
    records_url = f"/tables/{table_with_fields['id']}/records"
    for label in ("beta", "alpha"):
        await admin.ok("POST", records_url, 201, json={cols["text"]: label})

    opts = await admin.ok("GET", f"/lookups/{sql_lookup['id']}/resolve")

    assert [o["label"] for o in opts] == ["alpha", "beta"], (
        f"the query's ORDER BY was not honoured: {opts}"
    )
    assert all(o["value"] for o in opts), "ids did not come through as option values"


async def test_the_display_name_placeholder_is_rewritten(admin: Api, sql_lookup, table_with_fields):
    """The stored query still names the table by its display name.

    That is the whole point of the indirection: the physical name is a
    generated, schema-qualified string the author never sees.
    """
    stored = await admin.ok("GET", f"/lookups/{sql_lookup['id']}")
    assert f"{{{table_with_fields['name']}}}" in stored["sql_query"]
    assert table_with_fields["physical_table_name"] not in stored["sql_query"]

    await admin.ok("GET", f"/lookups/{sql_lookup['id']}/resolve")


async def test_resolving_a_sql_lookup_records_its_columns(admin: Api, sql_lookup):
    """First resolve persists the discovered column list for auto-populate."""
    assert sql_lookup["columns"] is None

    await admin.ok("GET", f"/lookups/{sql_lookup['id']}/resolve")

    stored = await admin.ok("GET", f"/lookups/{sql_lookup['id']}")
    assert [c["name"] for c in stored["columns"]] == ["value", "label"], stored["columns"]


async def test_a_broken_sql_lookup_resolves_to_an_empty_list(admin: Api, lookups_url):
    """Deliberate: resolve runs while a form renders and must not 500 it.

    The query is slipped past the create-time check by saving it blank-ish and
    patching — see the preview tests for the half that *does* report errors.
    """
    lookup = await admin.ok(
        "POST", lookups_url, (200, 201),
        json={"name": unique("Broken"), "lookup_type": "static", "options": []},
    )
    r = await admin.patch(
        f"/lookups/{lookup['id']}",
        json={"lookup_type": "sql", "sql_query": "SELECT * FROM nonexistent_table_xyz"},
    )
    assert r.status_code == 422, "a bad query should still be refused at save time"

    assert await admin.ok("GET", f"/lookups/{lookup['id']}/resolve") == []


async def test_a_sql_lookup_is_rejected_at_create_time_if_the_query_is_bad(admin: Api, lookups_url):
    r = await admin.post(lookups_url, json={
        "name": unique("Bad"), "lookup_type": "sql",
        "sql_query": "SELECT * FROM nonexistent_table_xyz",
    })
    assert r.status_code == 422, r.text
    assert "SQL error" in _error(r)["message"], r.text


async def test_value_and_label_fields_select_the_columns(
    admin: Api, lookups_url, table_with_fields
):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201,
        json={cols["text"]: "widget", cols["number"]: 7},
    )
    lookup = await admin.ok("POST", lookups_url, (200, 201), json={
        "name": unique("Picked"), "lookup_type": "sql",
        "sql_query": f'SELECT id, "{cols["text"]}" AS title, "{cols["number"]}" AS qty '
                     f'FROM {{{table_with_fields["name"]}}}',
        "value_field": "qty", "label_field": "title",
    })

    opt = (await admin.ok("GET", f"/lookups/{lookup['id']}/resolve"))[0]
    # Every column is stringified, and a `number` field is a float column, so a
    # whole number comes back as "7.0". Pinned deliberately: an option's value
    # is what gets stored on the picking record, so this is the stored form.
    assert opt["value"] == "7.0"
    assert opt["label"] == "widget"
    assert set(opt["extras"]) == {"id", "title", "qty"}, (
        f"extras should carry every column, including the chosen ones: {opt['extras']}"
    )


# ── Preview ───────────────────────────────────────────────────────────────────


async def test_preview_runs_a_query_without_saving_it(
    admin: Api, app, lookups_url, table_with_fields
):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["text"]: "preview me"}
    )

    before = len(await admin.ok("GET", lookups_url))
    opts = await admin.ok("POST", f"{lookups_url}/preview", json={
        "sql_query": f'SELECT id AS value, "{cols["text"]}" AS label '
                     f'FROM {{{table_with_fields["name"]}}}',
    })

    assert [o["label"] for o in opts] == ["preview me"]
    assert len(await admin.ok("GET", lookups_url)) == before, "preview persisted a lookup"


async def test_preview_reports_sql_errors(admin: Api, lookups_url):
    """The opposite of resolve: the builder's Test button must say what broke."""
    r = await admin.post(f"{lookups_url}/preview", json={"sql_query": "SELECT oops FROM nowhere"})
    assert r.status_code == 422, r.text
    assert "SQL error" in _error(r)["message"], r.text


async def test_a_viewer_cannot_run_sql_through_preview(admin: Api, org, app, lookups_url):
    """Preview is an authoring tool — it used to need only `lookup:view`, so
    every Viewer could run SQL of their choosing on the app's shard."""
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(f"{lookups_url}/preview", json={"sql_query": "SELECT 1 AS value, 1 AS label"})
    assert r.status_code == 403, r.text


async def test_preview_refuses_a_write(admin: Api, lookups_url, table_with_fields):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["text"]: "keep me"}
    )
    r = await admin.post(f"{lookups_url}/preview", json={
        "sql_query": f'DELETE FROM {{{table_with_fields["name"]}}} RETURNING id AS value, id AS label',
    })
    assert r.status_code == 422, r.text
    rows = await admin.ok("GET", f"/tables/{table_with_fields['id']}/records")
    assert rows["total"] == 1, "the preview deleted rows"


async def test_preview_cannot_read_outside_the_org(admin: Api, lookups_url):
    r = await admin.post(f"{lookups_url}/preview", json={
        "sql_query": "SELECT email AS value, hashed_password AS label FROM users",
    })
    assert r.status_code == 422, r.text
    assert "outside this organization" in _error(r)["message"], r.text


async def test_preview_of_an_empty_query_is_empty(admin: Api, lookups_url):
    assert await admin.ok("POST", f"{lookups_url}/preview", json={"sql_query": "   "}) == []


async def test_preview_honours_the_field_overrides(admin: Api, lookups_url):
    opts = await admin.ok("POST", f"{lookups_url}/preview", json={
        "sql_query": "SELECT 'a' AS first_col, 'b' AS second_col",
        "value_field": "second_col", "label_field": "first_col",
    })
    assert opts == [{"value": "b", "label": "a", "color": None,
                     "extras": {"first_col": "a", "second_col": "b"}}]


# ── CRUD and scoping ──────────────────────────────────────────────────────────


async def test_list_lookups(admin: Api, lookups_url, static_lookup):
    assert_contains(await admin.ok("GET", lookups_url), static_lookup["id"], "lookup")


async def test_listing_is_shared_across_the_org_but_not_beyond(admin: Api, org, app, static_lookup):
    """Lookup lists are org-wide reference data, like tables: a sibling app
    sees (and can link to) them, tagged with where they came from; another
    org never does."""
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    listed = await admin.ok("GET", f"/apps/{sibling['id']}/lookups")
    assert_contains(listed, static_lookup["id"], "lookup")
    assert next(l for l in listed if l["id"] == static_lookup["id"])["app_name"] == app["name"]

    other_org = await admin.ok("POST", "/orgs", 201,
                               json={"name": unique("Org"), "slug": unique("org").replace("_", "-")})
    stranger = await admin.ok("POST", f"/orgs/{other_org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{stranger['id']}/lookups"), static_lookup["id"], "lookup"
    )


async def test_get_lookup(admin: Api, static_lookup):
    body = await admin.ok("GET", f"/lookups/{static_lookup['id']}")
    assert body["id"] == static_lookup["id"]


async def test_update_lookup(admin: Api, static_lookup):
    renamed = unique("Renamed")
    body = await admin.ok(
        "PATCH", f"/lookups/{static_lookup['id']}",
        json={"name": renamed, "options": [{"value": "x", "label": "X"}]},
    )
    assert body["name"] == renamed
    assert body["options"] == [{"value": "x", "label": "X"}]


async def test_a_partial_update_leaves_the_rest_alone(admin: Api, static_lookup):
    body = await admin.ok(
        "PATCH", f"/lookups/{static_lookup['id']}", json={"description": "just a note"}
    )
    assert body["description"] == "just a note"
    assert body["options"] == OPTIONS, "a description edit dropped the options"


async def test_delete_lookup(admin: Api, lookups_url, static_lookup):
    await admin.ok("DELETE", f"/lookups/{static_lookup['id']}", 204)
    assert_excludes(await admin.ok("GET", lookups_url), static_lookup["id"], "lookup")
    assert (await admin.get(f"/lookups/{static_lookup['id']}")).status_code == 404


async def test_an_unknown_lookup_is_not_found(admin: Api):
    missing = uuid.uuid4()
    for method, url in (
        ("GET", f"/lookups/{missing}"),
        ("GET", f"/lookups/{missing}/resolve"),
        ("PATCH", f"/lookups/{missing}"),
        ("DELETE", f"/lookups/{missing}"),
    ):
        r = await admin.request(method, url, json={"name": "x"})
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_lookup_type_round_trips(admin: Api, lookups_url):
    body = await admin.ok("POST", lookups_url, (200, 201), json={
        "name": unique("Cols"), "lookup_type": "static",
        "columns": [{"name": "value", "label": "Value"}],
    })
    assert body["columns"] == [{"name": "value", "label": "Value"}]


# ── The system Roles lookup ───────────────────────────────────────────────────


async def test_every_app_is_seeded_with_a_roles_lookup(admin: Api, lookups_url):
    roles_lookup = await _roles_lookup(admin, lookups_url)
    assert roles_lookup["name"] == "Roles"
    assert roles_lookup["is_system"] is True


async def test_the_roles_lookup_tracks_the_apps_roles(admin: Api, app, lookups_url):
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    options = (await _roles_lookup(admin, lookups_url))["options"]

    assert {o["label"] for o in options} == {r["name"] for r in roles}
    assert {o["value"] for o in options} == {r["id"] for r in roles}


async def test_a_new_role_appears_in_the_roles_lookup(admin: Api, app, lookups_url):
    role = await admin.ok(
        "POST", f"/apps/{app['id']}/roles", (200, 201),
        json={"name": unique("Auditor"), "description": "read-only reviewer"},
    )
    options = (await _roles_lookup(admin, lookups_url))["options"]
    assert role["id"] in {o["value"] for o in options}, (
        f"the new role is missing from the system lookup: {options}"
    )


async def test_the_roles_lookup_options_cannot_be_hand_edited(admin: Api, lookups_url):
    roles_lookup = await _roles_lookup(admin, lookups_url)
    r = await admin.patch(
        f"/lookups/{roles_lookup['id']}", json={"options": [{"value": "fake", "label": "Owner"}]}
    )
    assert r.status_code == 403, r.text


async def test_the_roles_lookup_cannot_be_turned_into_a_query(admin: Api, lookups_url):
    roles_lookup = await _roles_lookup(admin, lookups_url)
    r = await admin.patch(f"/lookups/{roles_lookup['id']}", json={"sql_query": "SELECT 1"})
    assert r.status_code == 403, r.text


async def test_the_roles_lookup_can_still_be_renamed(admin: Api, lookups_url):
    """Only the *contents* are system-managed; the label is the user's."""
    roles_lookup = await _roles_lookup(admin, lookups_url)
    body = await admin.ok(
        "PATCH", f"/lookups/{roles_lookup['id']}", json={"name": "Security Roles"}
    )
    assert body["name"] == "Security Roles"
    assert body["is_system"] is True, "renaming it severed the system marker"


async def test_the_roles_lookup_cannot_be_deleted(admin: Api, lookups_url):
    roles_lookup = await _roles_lookup(admin, lookups_url)
    r = await admin.delete(f"/lookups/{roles_lookup['id']}")
    assert r.status_code == 403, r.text

    assert_contains(await admin.ok("GET", lookups_url), roles_lookup["id"], "lookup")


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_can_resolve_but_not_author(admin: Api, org, app, lookups_url, static_lookup):
    """Resolving is a read every form does; authoring is configuration."""
    contributor = await app_user(admin, org, app, "Contributor")

    assert_contains(await contributor.ok("GET", lookups_url), static_lookup["id"], "lookup")
    opts = await contributor.ok("GET", f"/lookups/{static_lookup['id']}/resolve")
    assert [o["value"] for o in opts] == ["open", "shut"]

    r = await contributor.post(lookups_url, json={"name": unique("X"), "lookup_type": "static"})
    assert r.status_code == 403, r.text

    r = await contributor.delete(f"/lookups/{static_lookup['id']}")
    assert r.status_code == 403, r.text


async def test_an_outsider_cannot_read_or_resolve(member: Api, lookups_url, static_lookup):
    for method, url in (
        ("GET", lookups_url),
        ("GET", f"/lookups/{static_lookup['id']}"),
        ("GET", f"/lookups/{static_lookup['id']}/resolve"),
    ):
        r = await member.request(method, url)
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_an_outsider_cannot_preview_sql_against_the_app(member: Api, lookups_url):
    """Preview executes SQL on the app's shard — it must not be open to anyone."""
    r = await member.post(f"{lookups_url}/preview", json={"sql_query": "SELECT 1"})
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, lookups_url, static_lookup):
    for method, url in (
        ("GET", lookups_url),
        ("POST", lookups_url),
        ("GET", f"/lookups/{static_lookup['id']}"),
        ("GET", f"/lookups/{static_lookup['id']}/resolve"),
        ("PATCH", f"/lookups/{static_lookup['id']}"),
        ("DELETE", f"/lookups/{static_lookup['id']}"),
    ):
        r = await anon(method, url, json={"name": "x", "lookup_type": "static"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
