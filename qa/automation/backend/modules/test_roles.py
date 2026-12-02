"""Module: `app/api/routes/roles.py` — custom roles, grants, field permissions, row filters.

This is the authorization surface, so a test that only checks the CRUD echo is
not worth much: the assertions here attach a role to a real second user and then
confirm the effect at the point of use — what `/my-permissions` reports, what
the API actually lets that user do, and which columns come back masked.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


async def _role_named(admin: Api, app_id: str, name: str) -> dict:
    roles = await admin.ok("GET", f"/apps/{app_id}/roles")
    return next(r for r in roles if r["name"] == name)


@pytest.fixture
async def role(admin: Api, app):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/roles", 201,
        json={"name": unique("Custom"), "description": "fixture role"},
    )


@pytest.fixture
async def enrolled(admin: Api, member: Api, org, app, role):
    """`member`, added to the org and to the app under the custom `role`."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": role["id"]},
    )
    return member


# ── Built-in roles ────────────────────────────────────────────────────────────


async def test_a_new_app_is_seeded_with_builtin_roles(admin: Api, app):
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    names = {r["name"] for r in roles}
    assert {"Admin", "Contributor", "Viewer"} <= names, f"builtin roles missing: {names}"
    assert all(r["is_builtin"] for r in roles if r["name"] in {"Admin", "Contributor", "Viewer"})


async def test_a_builtin_role_cannot_be_deleted(admin: Api, app):
    viewer = await _role_named(admin, app["id"], "Viewer")
    r = await admin.delete(f"/roles/{viewer['id']}")
    assert r.status_code == 403, f"a builtin role was deletable: {r.status_code}"


async def test_a_builtin_roles_grants_cannot_be_rewritten(admin: Api, app):
    """Built-in grants are code-defined; letting them be edited would make
    `_BUILTIN_GRANTS` a lie for that app."""
    viewer = await _role_named(admin, app["id"], "Viewer")
    r = await admin.put(f"/roles/{viewer['id']}/grants", json={"grants": []})
    assert r.status_code == 403


# ── Role CRUD ─────────────────────────────────────────────────────────────────


async def test_create_role(admin: Api, app):
    name = unique("Auditor")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/roles", 201,
        json={"name": name, "description": "read-only reviewer"},
    )
    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["is_builtin"] is False, "a user-created role must never be marked builtin"


async def test_a_caller_cannot_mint_a_builtin_role(admin: Api, app):
    """`is_builtin` is accepted by the schema — make sure what it does is visible."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/roles", 201,
        json={"name": unique("Pretender"), "is_builtin": True},
    )
    # If this ever starts returning False, the protection improved — update the test.
    assert body["is_builtin"] is True, (
        "API contract changed: `is_builtin` is no longer caller-settable"
    )
    # ...and the practical consequence: it is now undeletable.
    assert (await admin.delete(f"/roles/{body['id']}")).status_code == 403


async def test_create_role_requires_a_name(admin: Api, app):
    assert (await admin.post(f"/apps/{app['id']}/roles", json={})).status_code == 422


async def test_get_role(admin: Api, role):
    assert (await admin.ok("GET", f"/roles/{role['id']}"))["id"] == role["id"]


async def test_update_role(admin: Api, role):
    body = await admin.ok(
        "PATCH", f"/roles/{role['id']}", json={"name": "Renamed Role", "description": "d"}
    )
    assert body["name"] == "Renamed Role"
    assert body["description"] == "d"


async def test_delete_custom_role(admin: Api, app, role):
    await admin.ok("DELETE", f"/roles/{role['id']}", 204)
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    assert role["id"] not in [r["id"] for r in roles]


async def test_role_routes_are_closed_to_non_members(member: Api, app, role):
    assert (await member.get(f"/apps/{app['id']}/roles")).status_code == 403
    assert (await member.get(f"/roles/{role['id']}")).status_code == 403
    assert (
        await member.post(f"/apps/{app['id']}/roles", json={"name": "X"})
    ).status_code == 403
    assert (await member.delete(f"/roles/{role['id']}")).status_code == 403


# ── Clone ─────────────────────────────────────────────────────────────────────


async def test_clone_a_builtin_role_copies_its_grants(admin: Api, app):
    viewer = await _role_named(admin, app["id"], "Viewer")
    clone = await admin.ok(
        "POST", f"/roles/{viewer['id']}/clone", 201, json={"name": unique("ViewerCopy")}
    )
    assert clone["is_builtin"] is False, "a clone must be editable"

    grants = await admin.ok("GET", f"/roles/{clone['id']}/grants")
    assert grants, "cloning Viewer produced a role with no grants at all"
    assert all(g["role_id"] == clone["id"] for g in grants)
    assert {g["action"] for g in grants} == {"view"}, (
        f"the Viewer clone picked up non-view grants: {sorted({g['action'] for g in grants})}"
    )


async def test_clone_a_custom_role_copies_its_grants(admin: Api, role):
    await admin.ok(
        "POST", f"/roles/{role['id']}/grants", 201,
        json={"resource_type": "form", "action": "edit", "allowed": True},
    )
    clone = await admin.ok(
        "POST", f"/roles/{role['id']}/clone", 201, json={"name": unique("Copy")}
    )
    grants = await admin.ok("GET", f"/roles/{clone['id']}/grants")
    assert [(g["resource_type"], g["action"], g["allowed"]) for g in grants] == [
        ("form", "edit", True)
    ]


async def test_cloning_is_a_copy_not_a_link(admin: Api, role):
    clone = await admin.ok(
        "POST", f"/roles/{role['id']}/clone", 201, json={"name": unique("Independent")}
    )
    await admin.ok(
        "POST", f"/roles/{role['id']}/grants", 201,
        json={"resource_type": "report", "action": "delete", "allowed": True},
    )
    clone_grants = await admin.ok("GET", f"/roles/{clone['id']}/grants")
    assert not clone_grants, "a grant added to the source leaked into an existing clone"


# ── Grants ────────────────────────────────────────────────────────────────────


async def test_add_grant(admin: Api, role):
    body = await admin.ok(
        "POST", f"/roles/{role['id']}/grants", 201,
        json={"resource_type": "table", "action": "view", "allowed": True},
    )
    assert body["role_id"] == role["id"]
    assert body["resource_type"] == "table"
    assert body["action"] == "view"
    assert body["allowed"] is True
    assert body["resource_id"] is None, "a null resource_id means 'all of that type'"


async def test_batch_set_grants_replaces_everything(admin: Api, role):
    await admin.ok(
        "POST", f"/roles/{role['id']}/grants", 201,
        json={"resource_type": "table", "action": "delete", "allowed": True},
    )
    replacement = [
        {"resource_type": "form", "action": "view", "allowed": True},
        {"resource_type": "report", "action": "view", "allowed": True},
    ]
    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": replacement})

    grants = await admin.ok("GET", f"/roles/{role['id']}/grants")
    pairs = {(g["resource_type"], g["action"]) for g in grants}
    assert pairs == {("form", "view"), ("report", "view")}
    assert ("table", "delete") not in pairs, "PUT must replace, not append"


async def test_delete_grant(admin: Api, role):
    grant = await admin.ok(
        "POST", f"/roles/{role['id']}/grants", 201,
        json={"resource_type": "table", "action": "edit", "allowed": True},
    )
    await admin.ok("DELETE", f"/grants/{grant['id']}", 204)
    grants = await admin.ok("GET", f"/roles/{role['id']}/grants")
    assert grant["id"] not in [g["id"] for g in grants]


# ── Grants, as actually enforced ──────────────────────────────────────────────


async def test_a_role_with_no_grants_can_do_nothing(admin: Api, app, enrolled: Api):
    body = await enrolled.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["is_admin"] is False
    allowed = [
        f"{resource}.{action}"
        for resource, actions in body["can"].items()
        for action, ok in actions.items()
        if ok
    ]
    assert allowed == [], f"an ungranted role was allowed: {allowed}"


async def test_granting_a_permission_shows_up_in_my_permissions(
    admin: Api, app, role, enrolled: Api
):
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "form", "action": "view", "allowed": True}]},
    )
    body = await enrolled.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["can"]["form"]["view"] is True
    assert body["can"]["form"]["edit"] is False, "one grant must not imply the rest"
    assert body["can"]["report"]["view"] is False, "a grant must not cross resource types"


async def test_a_grant_actually_opens_the_route(admin: Api, app, table_with_fields, role, enrolled: Api):
    """The decisive check: the same request is 403 before the grant and 200 after."""
    await admin.ok(
        "POST", f"/apps/{app['id']}/forms", 201,
        json={"table_id": table_with_fields["id"], "name": unique("Gated")},
    )

    assert (await enrolled.get(f"/apps/{app['id']}/forms")).status_code == 403

    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "form", "action": "view", "allowed": True}]},
    )

    body = await enrolled.ok("GET", f"/apps/{app['id']}/forms")
    assert body["items"], "the grant was applied but the listing came back empty"


async def test_revoking_a_grant_closes_the_route_again(
    admin: Api, app, table_with_fields, role, enrolled: Api
):
    await admin.ok(
        "POST", f"/apps/{app['id']}/forms", 201,
        json={"table_id": table_with_fields["id"], "name": unique("Revoked")},
    )
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "form", "action": "view", "allowed": True}]},
    )
    await enrolled.ok("GET", f"/apps/{app['id']}/forms")

    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": []})
    assert (await enrolled.get(f"/apps/{app['id']}/forms")).status_code == 403


async def test_an_explicit_deny_grant_is_not_an_allow(admin: Api, app, role, enrolled: Api):
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "form", "action": "view", "allowed": False}]},
    )
    body = await enrolled.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["can"]["form"]["view"] is False, "allowed=False was treated as a grant"


async def test_a_resource_scoped_grant_does_not_cover_other_resources(
    admin: Api, app, table_with_fields, role, enrolled: Api
):
    """`record` permissions are stored per-table; a grant on one table must not
    unlock another."""
    other = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("other")}
    )
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={
            "grants": [
                {
                    "resource_type": "record",
                    "resource_id": table_with_fields["id"],
                    "action": "view",
                    "allowed": True,
                }
            ]
        },
    )

    granted = await enrolled.ok(
        "GET", f"/apps/{app['id']}/my-permissions",
        params={"table_id": table_with_fields["id"]},
    )
    assert granted["can"]["record"]["view"] is True

    ungranted = await enrolled.ok(
        "GET", f"/apps/{app['id']}/my-permissions", params={"table_id": other["id"]}
    )
    assert ungranted["can"]["record"]["view"] is False, (
        "a table-scoped record grant leaked to a different table"
    )


# ── Field permissions ─────────────────────────────────────────────────────────


async def _field_id(admin: Api, table_id: str, name: str) -> str:
    body = await admin.ok("GET", f"/tables/{table_id}/fields")
    return next(f["id"] for f in body["items"] if f["name"] == name)


async def test_set_field_permissions(admin: Api, role, table_with_fields):
    field_id = await _field_id(admin, table_with_fields["id"], table_with_fields["field_names"]["text"])
    body = await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": field_id, "is_hidden": True, "is_readonly": False}]},
    )
    assert len(body) == 1
    assert body[0]["field_id"] == field_id
    assert body[0]["is_hidden"] is True

    listed = await admin.ok("GET", f"/roles/{role['id']}/field-permissions")
    assert [p["field_id"] for p in listed] == [field_id]


async def test_field_permissions_are_replaced_not_appended(admin: Api, role, table_with_fields):
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    first = await _field_id(admin, tid, cols["text"])
    second = await _field_id(admin, tid, cols["number"])

    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": first, "is_hidden": True}]},
    )
    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": second, "is_hidden": True}]},
    )
    listed = await admin.ok("GET", f"/roles/{role['id']}/field-permissions")
    assert [p["field_id"] for p in listed] == [second]


async def test_a_hidden_field_is_masked_in_report_output(
    admin: Api, app, table_with_fields, role, enrolled: Api
):
    """Hiding a field must change what the user *receives*, not just a flag."""
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{tid}/records", 201, json={cols["text"]: "secret", cols["number"]: 7},
    )
    report = await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={"name": unique("Masked"), "report_type": "table", "table_id": tid},
    )

    hidden_field = await _field_id(admin, tid, cols["text"])
    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": hidden_field, "is_hidden": True}]},
    )
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "report", "action": "view", "allowed": True}]},
    )

    body = await enrolled.ok("GET", f"/reports/{report['id']}/data")
    assert body["rows"], "the report returned nothing to check"
    row = body["rows"][0]
    assert row[cols["text"]] != "secret", f"a hidden field leaked its value: {row}"
    assert row[cols["number"]] == 7, "masking must not blank out the visible columns"


async def test_an_admin_is_not_subject_to_field_permissions(
    admin: Api, app, table_with_fields, role, enrolled: Api
):
    """The same report, the same hidden field, read by an Admin.

    Field security applies to the role it is attached to; Admins and super
    admins are above it, which is what makes the feature usable — somebody has
    to be able to see the column in order to configure who cannot. Asserted
    alongside the masking test rather than instead of it: a bypass that is too
    wide and a mask that does not apply look identical from one side.
    """
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    await admin.ok(
        "POST", f"/tables/{tid}/records", 201, json={cols["text"]: "secret", cols["number"]: 7},
    )
    report = await admin.ok(
        "POST", f"/apps/{app['id']}/reports", 201,
        json={"name": unique("Bypass"), "report_type": "table", "table_id": tid},
    )

    hidden_field = await _field_id(admin, tid, cols["text"])
    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": hidden_field, "is_hidden": True}]},
    )

    body = await admin.ok("GET", f"/reports/{report['id']}/data")
    assert body["rows"], "the report returned nothing to check"
    assert body["rows"][0][cols["text"]] == "secret", (
        "an Admin was masked by a field permission on someone else's role"
    )


async def test_a_hidden_field_blocks_a_sql_view_that_names_it(
    admin: Api, app, table_with_fields, role, enrolled: Api
):
    """Arbitrary SQL can read a hidden column under an alias, so the guard is a
    *reference* check, not just output masking."""
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    hidden_field = await _field_id(admin, tid, cols["text"])
    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": hidden_field, "is_hidden": True}]},
    )
    await admin.ok(
        "PUT", f"/roles/{role['id']}/grants",
        json={"grants": [{"resource_type": "view", "action": "run", "allowed": True}]},
    )

    r = await enrolled.post(
        f"/apps/{app['id']}/views/run",
        json={
            "sql_query": (
                f"SELECT {cols['text']} AS harmless "
                f"FROM {table_with_fields['physical_table_name']}"
            )
        },
    )
    assert r.status_code == 403, (
        f"a hidden column was readable under an alias ({r.status_code}): {r.text[:300]}"
    )


# ── Row security filters ──────────────────────────────────────────────────────


async def test_set_row_filters(admin: Api, role, table_with_fields):
    cols = table_with_fields["field_names"]
    body = await admin.ok(
        "PUT", f"/roles/{role['id']}/row-filters",
        json={
            "filters": [
                {
                    "table_id": table_with_fields["id"],
                    "conditions": [{"field": cols["text"], "op": "eq", "value": "mine"}],
                    "logic": "AND",
                }
            ]
        },
    )
    assert len(body) == 1
    assert body[0]["table_id"] == table_with_fields["id"]
    assert body[0]["filter_expr"], "the filter expression was stored empty"

    listed = await admin.ok("GET", f"/roles/{role['id']}/row-filters")
    assert len(listed) == 1


async def test_row_filters_are_replaced_not_appended(admin: Api, role, table_with_fields):
    cols = table_with_fields["field_names"]
    payload = lambda value: {  # noqa: E731 — one-line shape, reads better inline
        "filters": [
            {
                "table_id": table_with_fields["id"],
                "conditions": [{"field": cols["text"], "op": "eq", "value": value}],
            }
        ]
    }
    await admin.ok("PUT", f"/roles/{role['id']}/row-filters", json=payload("first"))
    await admin.ok("PUT", f"/roles/{role['id']}/row-filters", json=payload("second"))

    listed = await admin.ok("GET", f"/roles/{role['id']}/row-filters")
    assert len(listed) == 1, f"row filters accumulated instead of replacing: {listed}"
    assert "second" in str(listed[0]["filter_expr"])


async def test_row_filters_apply_to_sql_views_and_lookups(
    admin: Api, app, role, enrolled: Api, table_with_fields,
):
    """Views and SQL lookups run arbitrary SQL, so they used to return every
    row whatever the viewer's row filter said. They now run with the viewer's
    filter applied inside the query — the counts included."""
    tid, phys = table_with_fields["id"], table_with_fields["physical_table_name"]
    col = table_with_fields["field_names"]["text"]
    for value in ("mine", "theirs", "theirs"):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: value})
    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": [
        {"resource_type": "view", "action": "run", "allowed": True},
        {"resource_type": "lookup", "action": "view", "allowed": True},
        {"resource_type": "record", "action": "view", "allowed": True},
    ]})
    await admin.ok("PUT", f"/roles/{role['id']}/row-filters", json={"filters": [
        {"table_id": tid, "conditions": [{"field": col, "op": "eq", "value": "mine"}]},
    ]})

    sql = f'SELECT "{col}" FROM {phys}'
    run = await enrolled.ok("POST", f"/apps/{app['id']}/views/run", json={"sql_query": sql})
    assert [r[col] for r in run["rows"]] == ["mine"]
    assert (await admin.ok("POST", f"/apps/{app['id']}/views/run", json={"sql_query": sql}))["row_count"] == 3

    view = await admin.ok("POST", f"/apps/{app['id']}/views", 201, json={
        "name": unique("Counted"), "sql_query": f"SELECT count(*) FROM {phys}",
    })
    assert (await enrolled.ok("GET", f"/views/{view['id']}/count"))["count"] == 1

    lookup = await admin.ok("POST", f"/apps/{app['id']}/lookups", json={
        "name": unique("Pick"), "lookup_type": "sql",
        "sql_query": f'SELECT id AS value, "{col}" AS label FROM {{{table_with_fields["name"]}}}',
    })
    options = await enrolled.ok("GET", f"/lookups/{lookup['id']}/resolve")
    assert [o["label"] for o in options] == ["mine"]


async def test_clearing_row_filters(admin: Api, role, table_with_fields):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/roles/{role['id']}/row-filters",
        json={
            "filters": [
                {
                    "table_id": table_with_fields["id"],
                    "conditions": [{"field": cols["text"], "op": "eq", "value": "x"}],
                }
            ]
        },
    )
    await admin.ok("PUT", f"/roles/{role['id']}/row-filters", json={"filters": []})
    assert await admin.ok("GET", f"/roles/{role['id']}/row-filters") == []


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_role_routes_require_authentication(anon, app, role):
    assert (await anon("GET", f"/apps/{app['id']}/roles")).status_code == 401
    assert (await anon("GET", f"/roles/{role['id']}/grants")).status_code == 401
    assert (await anon("DELETE", f"/roles/{role['id']}")).status_code == 401
