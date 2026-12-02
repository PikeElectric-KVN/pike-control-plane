"""Module: `app/api/routes/members.py` — app membership, self-introspection, portal-only.

Two identity models meet here. Explicit members have an `app_memberships` row
pointing at a role. Super admins and org owners/admins have *implicit* admin
access with no row at all — so `/my-membership` has to synthesise an answer for
them, and these tests check it does that rather than 404ing or reporting "".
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
async def viewer_role(admin: Api, app):
    return await _role_named(admin, app["id"], "Viewer")


@pytest.fixture
async def org_member(admin: Api, member: Api, org):
    """`member`, in the org but not yet in any app."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    return member


# ── GET /apps/{app_id}/my-membership ──────────────────────────────────────────


async def test_my_membership_for_an_explicit_member(
    admin: Api, app, viewer_role, org_member: Api
):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    body = await org_member.ok("GET", f"/apps/{app['id']}/my-membership")
    assert body["user_id"] == org_member.user_id
    assert body["role_id"] == viewer_role["id"]
    assert body["role_name"] == "Viewer"
    assert body["user_email"]


async def test_my_membership_for_an_implicit_admin(admin: Api, app):
    """The super admin has no membership row — the route must still answer Admin."""
    body = await admin.ok("GET", f"/apps/{app['id']}/my-membership")
    assert body["role_name"] == "Admin"
    assert body["portal_only"] is False, "an implicit admin must never be portal-only"


async def test_my_membership_is_403_for_an_outsider(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/my-membership")).status_code == 403


# ── GET /apps/{app_id}/my-permissions ─────────────────────────────────────────


async def test_my_permissions_for_an_admin_allows_everything(admin: Api, app):
    body = await admin.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["is_admin"] is True
    denied = [
        f"{resource}.{action}"
        for resource, actions in body["can"].items()
        for action, ok in actions.items()
        if not ok
    ]
    assert denied == [], f"an app admin was denied: {denied}"


async def test_my_permissions_covers_every_resource_type(admin: Api, app):
    """The shape is a UI contract — a missing key silently disables a button."""
    body = await admin.ok("GET", f"/apps/{app['id']}/my-permissions")
    expected = {
        "table", "form", "report", "dashboard", "workflow", "kanban", "chart", "map",
        "schedule", "timesheet", "lookup", "agent", "tool", "rule", "data_grid",
        "knowledge_base", "section", "record", "view", "ai",
    }
    assert expected <= set(body["can"]), f"missing: {expected - set(body['can'])}"
    assert set(body["can"]["record"]) == {"view", "create", "edit", "delete"}
    assert set(body["can"]["ai"]) == {"run", "create"}
    assert set(body["can"]["lookup"]) == {"view", "create", "edit", "delete"}, (
        "lookup uses its own action set with no `run`"
    )


async def test_a_viewer_can_read_but_not_write(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    body = await org_member.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["is_admin"] is False
    assert body["can"]["table"]["view"] is True
    assert body["can"]["table"]["create"] is False
    assert body["can"]["table"]["delete"] is False
    assert body["can"]["record"]["view"] is True
    assert body["can"]["record"]["edit"] is False, "Viewer must not be able to edit records"


async def test_a_contributor_can_write_records_but_not_schema(
    admin: Api, app, org_member: Api
):
    contributor = await _role_named(admin, app["id"], "Contributor")
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": contributor["id"]},
    )
    body = await org_member.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["is_admin"] is False
    for action in ("view", "create", "edit", "delete"):
        assert body["can"]["record"][action] is True, f"Contributor lacks record.{action}"
    assert body["can"]["table"]["create"] is False, "Contributor must not alter the schema"
    assert body["can"]["table"]["delete"] is False


# ── POST /apps/{app_id}/members ───────────────────────────────────────────────


async def test_add_member(admin: Api, app, viewer_role, org_member: Api):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    assert body["user_id"] == org_member.user_id
    assert body["role_id"] == viewer_role["id"]
    assert body["role_name"] == "Viewer"
    assert body["user_email"] == org_member.user["email"]
    assert body["portal_only"] is False


async def test_add_member_as_portal_only(admin: Api, app, viewer_role, org_member: Api):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={
            "user_id": org_member.user_id,
            "role_id": viewer_role["id"],
            "portal_only": True,
        },
    )
    assert body["portal_only"] is True

    reported = await org_member.ok("GET", f"/apps/{app['id']}/my-membership")
    assert reported["portal_only"] is True, "portal_only must reach the user's own view"


async def test_adding_the_same_member_twice_conflicts(
    admin: Api, app, viewer_role, org_member: Api
):
    payload = {"user_id": org_member.user_id, "role_id": viewer_role["id"]}
    await admin.ok("POST", f"/apps/{app['id']}/members", 201, json=payload)

    r = await admin.post(f"/apps/{app['id']}/members", json=payload)
    assert r.status_code == 409, f"a duplicate membership was accepted: {r.status_code}"


async def test_add_member_requires_user_and_role(admin: Api, app, viewer_role, org_member: Api):
    assert (
        await admin.post(f"/apps/{app['id']}/members", json={"role_id": viewer_role["id"]})
    ).status_code == 422
    assert (
        await admin.post(f"/apps/{app['id']}/members", json={"user_id": org_member.user_id})
    ).status_code == 422


async def test_a_non_admin_member_cannot_add_members(
    admin: Api, app, viewer_role, org_member: Api
):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    r = await org_member.post(
        f"/apps/{app['id']}/members",
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    assert r.status_code == 403, "a Viewer was able to add app members"


# ── GET /apps/{app_id}/members ────────────────────────────────────────────────


async def test_list_members(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    body = await admin.ok("GET", f"/apps/{app['id']}/members")
    mine = next(m for m in body["items"] if m["user_id"] == org_member.user_id)
    assert mine["role_name"] == "Viewer"
    assert mine["user_email"] == org_member.user["email"]
    assert mine["is_org_admin"] is False


async def test_list_members_paginates(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    body = await admin.ok("GET", f"/apps/{app['id']}/members", params={"limit": 1})
    assert len(body["items"]) <= 1
    assert body["total"] >= 1


async def test_list_members_rejects_a_bad_page_size(admin: Api, app):
    assert (
        await admin.get(f"/apps/{app['id']}/members", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/apps/{app['id']}/members", params={"limit": 501})
    ).status_code == 422
    assert (
        await admin.get(f"/apps/{app['id']}/members", params={"offset": -1})
    ).status_code == 422


async def test_list_members_is_closed_to_outsiders(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/members")).status_code == 403


# ── PATCH /apps/{app_id}/members/{user_id} ────────────────────────────────────


async def test_change_a_members_role(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    contributor = await _role_named(admin, app["id"], "Contributor")

    await admin.ok(
        "PATCH", f"/apps/{app['id']}/members/{org_member.user_id}",
        json={"role_id": contributor["id"]},
    )

    # The point of a role change is the permission change it causes.
    body = await org_member.ok("GET", f"/apps/{app['id']}/my-permissions")
    assert body["can"]["record"]["edit"] is True, "the promotion did not take effect"


async def test_toggle_portal_only(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    await admin.ok(
        "PATCH", f"/apps/{app['id']}/members/{org_member.user_id}",
        json={"portal_only": True},
    )
    assert (await org_member.ok("GET", f"/apps/{app['id']}/my-membership"))["portal_only"] is True


async def test_a_non_admin_cannot_change_roles(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    admin_role = await _role_named(admin, app["id"], "Admin")

    r = await org_member.patch(
        f"/apps/{app['id']}/members/{org_member.user_id}", json={"role_id": admin_role["id"]}
    )
    assert r.status_code == 403, "a Viewer promoted themselves to Admin"


# ── DELETE /apps/{app_id}/members/{user_id} ───────────────────────────────────


async def test_remove_member(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    await admin.ok("DELETE", f"/apps/{app['id']}/members/{org_member.user_id}", 204)

    body = await admin.ok("GET", f"/apps/{app['id']}/members")
    assert org_member.user_id not in [m["user_id"] for m in body["items"]]

    assert (
        await org_member.get(f"/apps/{app['id']}/my-membership")
    ).status_code == 403, "a removed member still had app access"


async def test_a_non_admin_cannot_remove_members(admin: Api, app, viewer_role, org_member: Api):
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": org_member.user_id, "role_id": viewer_role["id"]},
    )
    r = await org_member.delete(f"/apps/{app['id']}/members/{org_member.user_id}")
    assert r.status_code == 403


async def test_remove_member_is_closed_to_outsiders(member: Api, app):
    r = await member.delete(f"/apps/{app['id']}/members/{uuid.uuid4()}")
    assert r.status_code == 403


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_member_routes_require_authentication(anon, app):
    assert (await anon("GET", f"/apps/{app['id']}/members")).status_code == 401
    assert (await anon("GET", f"/apps/{app['id']}/my-membership")).status_code == 401
    assert (await anon("GET", f"/apps/{app['id']}/my-permissions")).status_code == 401
