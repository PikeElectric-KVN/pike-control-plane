"""Module: `app/api/deps.py` — which app's roles govern a `/tables/{id}` request.

A table has no owning app. The routes keyed on a table id therefore carry no
app anywhere in the request, and RBAC still has to run against *some* app's
roles, because roles live on apps. `_resolve_acting_app` picks it: the
`X-Pike-App-Id` header when the caller is a member of that app in the table's
org, and otherwise the app in that org where they hold a role.

The acting app is directly observable in a saved view's `app_id` — saved views
are scoped to the acting app, not to the table — so these tests read it back
rather than asserting on a 200.
"""
from __future__ import annotations

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


async def _view_app_id(api: Api, table_id: str, headers: dict | None = None) -> str:
    body = await api.ok(
        "POST", f"/tables/{table_id}/views", 201,
        json={"name": unique("View"), "config": {"view_type": "grid"}},
        **({"headers": headers} if headers else {}),
    )
    return body["app_id"]


async def test_no_header_acts_as_the_app_where_the_user_holds_a_role(
    admin: Api, org, app, table
):
    """The browser always sends the header; a direct API caller need not. With
    nothing to name an app, the user's own role is the only honest anchor."""
    user = await app_user(admin, org, app, "Contributor")
    assert await _view_app_id(user, table["id"]) == app["id"]


async def test_a_stale_header_falls_back_instead_of_locking_the_user_out(
    admin: Api, org, app, table
):
    """A header naming an app the user is not a member of — a closed tab, a
    stale local setting — is ignored, not rejected. Refusing would lock a user
    out of a table they genuinely hold a role for."""
    user = await app_user(admin, org, app, "Contributor")
    stranger_app = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Stranger")}
    )
    acting = await _view_app_id(
        user, table["id"], headers={"X-Pike-App-Id": stranger_app["id"]}
    )
    assert acting == app["id"], "a stale header must not change who the caller acts as"


async def test_a_header_the_user_is_a_member_of_is_honoured(admin: Api, org, app, table):
    """The header selects among role sets the caller already holds. It grants
    nothing: every app reachable this way is one they are a member of."""
    user = await app_user(admin, org, app, "Contributor")
    second = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Second")}
    )
    roles = await admin.ok("GET", f"/apps/{second['id']}/roles")
    role = next(r for r in roles if r["name"] == "Contributor")
    await admin.ok("POST", f"/apps/{second['id']}/members", 201,
                   json={"user_id": user.user_id, "role_id": role["id"]})

    acting = await _view_app_id(user, table["id"], headers={"X-Pike-App-Id": second["id"]})
    assert acting == second["id"]


async def test_a_user_with_no_role_in_the_org_is_refused(member: Api, table):
    """No role anywhere in the table's org means there is no app to act as, and
    so no role set that could permit the request. 403, not a guessed anchor."""
    r = await member.get(f"/tables/{table['id']}/views")
    assert r.status_code == 403, r.text


async def test_another_orgs_app_cannot_be_named_as_the_acting_app(admin: Api, table):
    """An org is a shard. Honouring an app from another org would both leak
    across tenants and route the read at the wrong database, so the header is
    ignored and the caller falls back to their own role in the table's org."""
    other_slug = unique("org").replace("_", "-")
    other_org = await admin.ok(
        "POST", "/orgs", 201, json={"name": f"Org {other_slug}", "slug": other_slug}
    )
    foreign_app = await admin.ok(
        "POST", f"/orgs/{other_org['id']}/apps", 201, json={"name": unique("Foreign")}
    )
    acting = await _view_app_id(
        admin, table["id"], headers={"X-Pike-App-Id": foreign_app["id"]}
    )
    assert acting != foreign_app["id"]
