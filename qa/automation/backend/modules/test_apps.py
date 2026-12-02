"""Module: `app/api/routes/apps.py` — app CRUD, listing scope, and the app-creation role gate."""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


# ── POST /orgs/{org_id}/apps ──────────────────────────────────────────────────


async def test_create_app(admin: Api, org):
    body = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201,
        json={"name": "Sales Tracker", "description": "pipeline"},
    )
    assert body["name"] == "Sales Tracker"
    assert body["org_id"] == org["id"]
    assert body["created_by"] == admin.user_id
    assert body["status"]


async def test_create_app_requires_name(admin: Api, org):
    assert (await admin.post(f"/orgs/{org['id']}/apps", json={})).status_code == 422


async def test_create_app_forbidden_for_non_member(member: Api, org):
    r = await member.post(f"/orgs/{org['id']}/apps", json={"name": "Trespass"})
    assert r.status_code == 403


async def test_plain_member_cannot_create_app_by_default(admin: Api, member: Api, org):
    """`app_creation_role` defaults to `admin`, so a plain member is refused."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await member.post(f"/orgs/{org['id']}/apps", json={"name": "Member App"})
    assert r.status_code == 403


async def test_member_can_create_app_when_org_allows_it(admin: Api, member: Api, org):
    """Lowering `app_creation_role` to `member` opens the gate — and only then."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    assert (
        await member.post(f"/orgs/{org['id']}/apps", json={"name": "Too Early"})
    ).status_code == 403

    await admin.ok("PATCH", f"/orgs/{org['id']}", json={"app_creation_role": "member"})

    body = await member.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": "Member App"}
    )
    assert body["created_by"] == member.user_id


async def test_owner_only_gate_blocks_admins(admin: Api, member: Api, org):
    """With `app_creation_role=owner`, an org *admin* must still be refused."""
    await admin.ok("PATCH", f"/orgs/{org['id']}", json={"app_creation_role": "owner"})
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "admin"},
    )
    r = await member.post(f"/orgs/{org['id']}/apps", json={"name": "Admin App"})
    assert r.status_code == 403


# ── GET /orgs/{org_id}/apps ───────────────────────────────────────────────────


async def test_list_apps(admin: Api, org, app):
    assert_contains(await admin.ok("GET", f"/orgs/{org['id']}/apps"), app["id"], "app")


async def test_list_apps_paginates(admin: Api, org, app):
    body = await admin.ok("GET", f"/orgs/{org['id']}/apps", params={"limit": 1, "offset": 0})
    assert len(body["items"]) <= 1
    assert body["total"] >= 1


async def test_plain_member_sees_only_their_own_apps(admin: Api, member: Api, org, app):
    """An org member with no app membership must not see other people's apps."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    body = await member.ok("GET", f"/orgs/{org['id']}/apps")
    assert app["id"] not in [a["id"] for a in body["items"]]


async def test_list_apps_forbidden_for_non_member(member: Api, org):
    assert (await member.get(f"/orgs/{org['id']}/apps")).status_code == 403


# ── GET /apps/{app_id} ────────────────────────────────────────────────────────


async def test_get_app(admin: Api, app):
    body = await admin.ok("GET", f"/apps/{app['id']}")
    assert body["id"] == app["id"]


async def test_get_app_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}")).status_code == 403


async def test_get_unknown_app_is_404(admin: Api):
    assert (await admin.get(f"/apps/{uuid.uuid4()}")).status_code == 404


# ── PATCH /apps/{app_id} ──────────────────────────────────────────────────────


async def test_update_app_fields(admin: Api, app):
    body = await admin.ok(
        "PATCH", f"/apps/{app['id']}",
        json={"name": "Renamed", "description": "new", "icon": "rocket", "icon_color": "#ff0000"},
    )
    assert body["name"] == "Renamed"
    assert body["description"] == "new"
    assert body["icon"] == "rocket"
    assert body["icon_color"] == "#ff0000"


async def test_update_app_config_round_trips(admin: Api, app):
    body = await admin.ok(
        "PATCH", f"/apps/{app['id']}", json={"config": {"theme": "dark", "nested": {"a": 1}}}
    )
    assert body["config"]["theme"] == "dark"
    assert body["config"]["nested"] == {"a": 1}

    refetched = await admin.ok("GET", f"/apps/{app['id']}")
    assert refetched["config"]["theme"] == "dark", "config must survive a round trip"


async def test_update_app_forbidden_for_non_member(member: Api, app):
    assert (await member.patch(f"/apps/{app['id']}", json={"name": "X"})).status_code == 403


# ── DELETE /apps/{app_id} ─────────────────────────────────────────────────────


async def test_delete_app(admin: Api, org):
    app = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Doomed")}
    )
    await admin.ok("DELETE", f"/apps/{app['id']}", 204)
    assert (await admin.get(f"/apps/{app['id']}")).status_code == 404

    body = await admin.ok("GET", f"/orgs/{org['id']}/apps")
    assert app["id"] not in [a["id"] for a in body["items"]]


async def test_deleting_an_app_leaves_its_tables_with_the_org(admin: Api, org, member: Api):
    """Tables belong to the org, so deleting the app that created one keeps it.

    With the org's last app gone, its owners/admins (and super admins) still
    reach it, acting as the org; someone outside the org still cannot. (This
    used to assert the table became unreachable, which was the symptom of an org
    with no apps hiding its own tables, not a contract.)
    """
    app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Cascade")})
    table = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("tbl")}
    )
    await admin.ok("DELETE", f"/apps/{app['id']}", 204)
    assert (await admin.ok("GET", f"/tables/{table['id']}"))["id"] == table["id"]
    assert (await member.get(f"/tables/{table['id']}")).status_code == 403


async def test_delete_app_forbidden_for_non_member(member: Api, app):
    assert (await member.delete(f"/apps/{app['id']}")).status_code == 403


# ── Super admin reaches apps it never joined ──────────────────────────────────


async def test_an_env_super_admin_can_open_a_non_member_app(admin: Api, test_client):
    """`require_app_member` has to grant a super admin the same virtual Admin
    membership `require_org_member` does, and it has to do so from the env
    allowlist and not only the DB flag — it once read the flag directly, and
    env-listed admins got a 403 opening any app they had not joined.

    The app is built by a second, DB-flag admin precisely so that no membership
    row exists for the caller to pass on.
    """
    from .conftest import _register_and_login

    suffix = uuid.uuid4().hex[:8]
    other = await _register_and_login(
        test_client, f"runtime-admin-{suffix}@example.com", "Testpassword123!", "Runtime Admin"
    )
    await admin.ok("POST", "/admin/superadmins", 201, json={"user_id": other.user_id})
    foreign_org = await other.ok(
        "POST", "/orgs", 201,
        json={"name": f"Foreign Org {suffix}", "slug": f"foreign-org-{suffix}"},
    )
    foreign_app = await other.ok(
        "POST", f"/orgs/{foreign_org['id']}/apps", 201, json={"name": f"Foreign App {suffix}"}
    )

    body = await admin.ok("GET", f"/apps/{foreign_app['id']}")
    assert body["id"] == foreign_app["id"]


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_app_routes_require_authentication(anon, org, app):
    assert (await anon("GET", f"/orgs/{org['id']}/apps")).status_code == 401
    assert (await anon("GET", f"/apps/{app['id']}")).status_code == 401
    assert (await anon("DELETE", f"/apps/{app['id']}")).status_code == 401
