"""Module: `app/api/routes/orgs.py` — org CRUD, membership, member search, metrics, org tables."""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


# ── POST /orgs ────────────────────────────────────────────────────────────────


async def test_create_org_provisions_schema(admin: Api):
    slug = unique("acme").replace("_", "-")
    org = await admin.ok("POST", "/orgs", 201, json={"name": "Acme", "slug": slug})
    assert org["name"] == "Acme"
    assert org["slug"] == slug
    assert org["data_plane_status"] == "active"
    assert org["db_schema"], (
        "a new org must get its Postgres schema up front, or its first table create fails"
    )


async def test_super_admin_creator_gets_no_explicit_membership(admin: Api):
    """Super admins hold *implicit* access, so no membership row is written.

    This is `OrgService.create_org`'s documented branch: seeding a row would
    make the super admin a tenant member, which is exactly what the implicit
    model is designed to avoid. The org is therefore created with an empty
    member list, while the creator can still administer it.
    """
    slug = unique("implicit").replace("_", "-")
    org = await admin.ok("POST", "/orgs", 201, json={"name": "Implicit", "slug": slug})

    members = await admin.ok("GET", f"/orgs/{org['id']}/members")
    assert members == [], f"expected no explicit members, got {members}"

    role = await admin.ok("GET", f"/orgs/{org['id']}/my-role")
    assert role["is_admin"] is True, "the creator must still administer the org implicitly"


async def test_create_org_forbidden_for_regular_user(member: Api):
    """Org creation fails closed — only super admins."""
    r = await member.post("/orgs", json={"name": "Nope", "slug": unique("nope").replace("_", "-")})
    assert r.status_code == 403


async def test_create_org_requires_name_and_slug(admin: Api):
    assert (await admin.post("/orgs", json={"name": "No Slug"})).status_code == 422
    assert (await admin.post("/orgs", json={"slug": "no-name"})).status_code == 422


async def test_create_org_rejects_duplicate_slug(admin: Api, org):
    r = await admin.post("/orgs", json={"name": "Clone", "slug": org["slug"]})
    assert r.status_code in (400, 409), "org slugs must be unique"


# ── GET /orgs ─────────────────────────────────────────────────────────────────


async def test_list_orgs_returns_own_orgs(admin: Api, member: Api, org):
    """Asserted from the *member's* listing, not the super admin's.

    `list_by_user` short-circuits for super admins to an unfiltered, unordered
    `SELECT ... LIMIT 50` over every org in the database (org_repo.py:28-29).
    In a shared `pike_test` that holds thousands of rows from the rest of the
    suite, a freshly created org is almost never on the first page — so the
    super admin's listing cannot answer "is my org in it". A member's listing
    is scoped to their memberships and stays small, which is also the question
    the route name actually poses.
    """
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    assert_contains(await member.ok("GET", "/orgs"), org["id"], "org")


async def test_list_orgs_hides_other_tenants(member: Api, org):
    """A user with no membership must not see the org in their listing."""
    body = await member.ok("GET", "/orgs")
    assert org["id"] not in [o["id"] for o in body["items"]]


async def test_list_orgs_paginates(admin: Api, org):
    body = await admin.ok("GET", "/orgs", params={"offset": 0, "limit": 1})
    assert len(body["items"]) <= 1
    assert body["limit"] == 1
    assert body["total"] >= 1


async def test_list_orgs_rejects_bad_pagination(admin: Api):
    assert (await admin.get("/orgs", params={"limit": 0})).status_code == 422
    assert (await admin.get("/orgs", params={"limit": 10_000})).status_code == 422
    assert (await admin.get("/orgs", params={"offset": -1})).status_code == 422


# ── GET /orgs/{id} ────────────────────────────────────────────────────────────


async def test_get_org(admin: Api, org):
    body = await admin.ok("GET", f"/orgs/{org['id']}")
    assert body["id"] == org["id"]


async def test_get_org_forbidden_for_non_member(member: Api, org):
    assert (await member.get(f"/orgs/{org['id']}")).status_code == 403


async def test_get_unknown_org_is_404(admin: Api):
    assert (await admin.get(f"/orgs/{uuid.uuid4()}")).status_code == 404


# ── PATCH /orgs/{id} ──────────────────────────────────────────────────────────


async def test_update_org_name(admin: Api, org):
    body = await admin.ok("PATCH", f"/orgs/{org['id']}", json={"name": "Renamed Org"})
    assert body["name"] == "Renamed Org"
    assert (await admin.ok("GET", f"/orgs/{org['id']}"))["name"] == "Renamed Org"


async def test_update_org_app_creation_role(admin: Api, org):
    body = await admin.ok("PATCH", f"/orgs/{org['id']}", json={"app_creation_role": "member"})
    assert body["app_creation_role"] == "member"


async def test_update_org_forbidden_for_plain_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    r = await member.patch(f"/orgs/{org['id']}", json={"name": "Hijacked"})
    assert r.status_code == 403, "a plain org member must not be able to rename the org"


# ── DELETE /orgs/{id} ─────────────────────────────────────────────────────────


async def test_delete_org(admin: Api):
    slug = unique("doomed").replace("_", "-")
    org = await admin.ok("POST", "/orgs", 201, json={"name": "Doomed", "slug": slug})
    await admin.ok("DELETE", f"/orgs/{org['id']}", 204)
    assert (await admin.get(f"/orgs/{org['id']}")).status_code == 404


async def test_delete_org_forbidden_for_plain_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    assert (await member.delete(f"/orgs/{org['id']}")).status_code == 403


# ── GET /orgs/{id}/my-role ────────────────────────────────────────────────────


async def test_my_role_reports_owner(admin: Api, org):
    body = await admin.ok("GET", f"/orgs/{org['id']}/my-role")
    assert body["role"] in ("owner", "admin")
    assert body["is_admin"] is True


async def test_my_role_reports_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    body = await member.ok("GET", f"/orgs/{org['id']}/my-role")
    assert body["role"] == "member"
    assert body["is_admin"] is False


# ── Org membership ────────────────────────────────────────────────────────────


async def test_add_and_list_org_member(admin: Api, member: Api, org):
    added = await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    assert added["user_id"] == member.user_id
    assert added["role"] == "member"
    assert added["email"] == member.user["email"]

    members = await admin.ok("GET", f"/orgs/{org['id']}/members")
    assert member.user_id in [m["user_id"] for m in members]


async def test_add_duplicate_member_is_409(admin: Api, member: Api, org):
    payload = {"user_id": member.user_id, "role": "member"}
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201, json=payload)
    assert (await admin.post(f"/orgs/{org['id']}/members", json=payload)).status_code == 409


async def test_add_member_rejects_unknown_role(admin: Api, member: Api, org):
    r = await admin.post(
        f"/orgs/{org['id']}/members", json={"user_id": member.user_id, "role": "wizard"}
    )
    assert r.status_code == 422


async def test_add_member_rejects_unknown_user(admin: Api, org):
    r = await admin.post(
        f"/orgs/{org['id']}/members", json={"user_id": str(uuid.uuid4()), "role": "member"}
    )
    assert r.status_code == 404


async def test_update_member_role(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    body = await admin.ok(
        "PATCH", f"/orgs/{org['id']}/members/{member.user_id}", json={"role": "admin"}
    )
    assert body["role"] == "admin"


async def test_cannot_demote_the_last_owner(admin: Api, member: Api, org):
    """The org must always retain at least one owner.

    The super admin that created the org holds only implicit access, so an
    explicit owner is added first — that row is then the *only* owner, which
    is the state the guard protects.
    """
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "owner"},
    )
    r = await admin.patch(f"/orgs/{org['id']}/members/{member.user_id}", json={"role": "member"})
    assert r.status_code == 400


async def test_cannot_remove_the_last_owner(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "owner"},
    )
    assert (await admin.delete(f"/orgs/{org['id']}/members/{member.user_id}")).status_code == 400


async def test_second_owner_may_be_demoted(admin: Api, member: Api, org, test_client):
    """With two owners the guard must stand down — it protects the *last* one only."""
    from .conftest import _register_and_login

    other = await _register_and_login(
        test_client, f"{unique('owner2')}@example.com", "Owner1234!", "Owner Two"
    )
    for user_id in (member.user_id, other.user_id):
        await admin.ok(
            "POST", f"/orgs/{org['id']}/members", 201,
            json={"user_id": user_id, "role": "owner"},
        )

    body = await admin.ok(
        "PATCH", f"/orgs/{org['id']}/members/{other.user_id}", json={"role": "member"}
    )
    assert body["role"] == "member"


async def test_admin_cannot_grant_owner_role(admin: Api, member: Api, org, test_client):
    """Only an owner (or super admin) may mint another owner — no self-coups."""
    from .conftest import _register_and_login

    promoter = await _register_and_login(
        test_client, f"{unique('promoter')}@example.com", "Promo1234!", "Promoter"
    )
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": promoter.user_id, "role": "admin"},
    )
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )

    r = await promoter.patch(
        f"/orgs/{org['id']}/members/{member.user_id}", json={"role": "owner"}
    )
    assert r.status_code == 403, "an org admin must not be able to grant the owner role"


async def test_remove_org_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    await admin.ok("DELETE", f"/orgs/{org['id']}/members/{member.user_id}", 204)
    members = await admin.ok("GET", f"/orgs/{org['id']}/members")
    assert member.user_id not in [m["user_id"] for m in members]
    assert (await member.get(f"/orgs/{org['id']}")).status_code == 403, (
        "removing the membership must revoke org access immediately"
    )


async def test_remove_unknown_member_is_404(admin: Api, org):
    r = await admin.delete(f"/orgs/{org['id']}/members/{uuid.uuid4()}")
    assert r.status_code == 404


async def test_member_listing_forbidden_for_plain_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    assert (await member.get(f"/orgs/{org['id']}/members")).status_code == 403


# ── GET /orgs/{id}/members/search ─────────────────────────────────────────────


async def test_search_org_members(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    results = await admin.ok(
        "GET", f"/orgs/{org['id']}/members/search", params={"q": "Member User"}
    )
    assert member.user_id in [u["id"] for u in results]


async def test_search_org_members_scoped_to_the_org(admin: Api, member: Api, org):
    """A user who is not in this org must never come back from its search."""
    results = await admin.ok(
        "GET", f"/orgs/{org['id']}/members/search", params={"q": member.user["email"]}
    )
    assert member.user_id not in [u["id"] for u in results]


async def test_search_org_members_empty_query_lists_all(admin: Api, member: Api, org):
    """No `q` means "everyone in this org" — the picker's default state.

    The listing is built from `org_memberships`, so it contains the explicitly
    added member and *not* the implicit super admin.
    """
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    results = await admin.ok("GET", f"/orgs/{org['id']}/members/search")
    assert member.user_id in [u["id"] for u in results]


# ── GET /orgs/{id}/members/{user_id}/profile ──────────────────────────────────


async def test_member_profile_readable_by_any_org_member(admin: Api, member: Api, org):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    body = await member.ok("GET", f"/orgs/{org['id']}/members/{member.user_id}/profile")
    assert body["id"] == member.user_id
    assert body["email"] == member.user["email"]


async def test_member_profile_404s_for_a_user_outside_the_org(admin: Api, member: Api, org):
    """The route resolves through `org_memberships`, so a non-member is a 404.

    The implicit super admin is the convenient probe: they administer the org
    but hold no membership row, so their own profile is not addressable here.
    """
    r = await admin.get(f"/orgs/{org['id']}/members/{admin.user_id}/profile")
    assert r.status_code == 404


async def test_member_profile_forbidden_for_outsider(member: Api, admin: Api, org):
    r = await member.get(f"/orgs/{org['id']}/members/{admin.user_id}/profile")
    assert r.status_code == 403


# ── GET /orgs/{id}/metrics ────────────────────────────────────────────────────


async def test_org_metrics_shape(admin: Api, org, app):
    body = await admin.ok("GET", f"/orgs/{org['id']}/metrics")
    for key in ("workflow_runs_by_status", "activity_by_day", "apps_trend", "recent_activity"):
        assert key in body, f"metrics payload is missing {key}"
    assert isinstance(body["recent_activity"], list)


async def test_org_metrics_forbidden_for_non_member(member: Api, org):
    assert (await member.get(f"/orgs/{org['id']}/metrics")).status_code == 403


# ── GET /orgs/{id}/tables ─────────────────────────────────────────────────────


async def test_list_org_tables_spans_apps(admin: Api, org, app, table):
    rows = await admin.ok("GET", f"/orgs/{org['id']}/tables")
    mine = [t for t in rows if t["id"] == table["id"]]
    assert mine, "a table created in an app of this org must appear in the org listing"
    # Name and id, and nothing about an app: tables hang off the org, so the
    # app that happened to create one is not part of the table's identity.
    assert mine[0] == {"id": table["id"], "name": table["name"]}


async def test_list_org_tables_forbidden_for_non_member(member: Api, org):
    assert (await member.get(f"/orgs/{org['id']}/tables")).status_code == 403


# ── Super admin reaches orgs it never joined ──────────────────────────────────
#
# Super-admin status has two sources that have to behave identically: the
# `SUPER_ADMIN_EMAILS` env allowlist (which is what the `admin` fixture uses)
# and the `users.is_super_admin` DB flag granted at runtime through
# `POST /admin/superadmins`. Several routes once read the DB flag directly
# instead of going through `app.api.deps.is_super_admin()`, so an env-listed
# admin was treated as an ordinary user: `GET /orgs` came back
# membership-filtered and the org switcher silently omitted every org they had
# not personally joined, and opening one returned 403.
#
# Every test below is set up the same way, and the setup is the point: the org
# is created by a *different*, DB-flag admin, because a DB-flag creator is not
# auto-added as a member. That leaves an org with no explicit members at all,
# so the env admin's access cannot come from a membership row — it can only
# come from the super-admin check being env-aware.


@pytest.fixture
async def foreign_org(admin: Api, test_client) -> dict:
    """An org the `admin` fixture is provably not a member of."""
    from .conftest import _register_and_login

    suffix = uuid.uuid4().hex[:8]
    other = await _register_and_login(
        test_client, f"runtime-admin-{suffix}@example.com", "Testpassword123!", "Runtime Admin"
    )
    await admin.ok("POST", "/admin/superadmins", 201, json={"user_id": other.user_id})

    org = await other.ok(
        "POST", "/orgs", 201,
        json={"name": f"Foreign Org {suffix}", "slug": f"foreign-org-{suffix}"},
    )
    app = await other.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": f"Foreign App {suffix}"}
    )
    return {"org": org, "app": app, "creator": other}


async def test_an_env_super_admin_sees_orgs_it_never_joined(admin: Api, foreign_org):
    """The listing is walked rather than sampled.

    `pike_test` is shared and a full run leaves thousands of orgs behind, so a
    single page proves nothing: the super-admin branch of
    `OrgRepository.list_by_user` applies no ORDER BY, and a row absent from an
    arbitrary page is not a row the caller cannot see. One page passed when this
    file ran alone and failed on the pipeline — which looks like the defect
    under test and is not.
    """
    wanted = foreign_org["org"]["id"]
    offset, total = 0, None
    while total is None or offset < total:
        page = await admin.ok("GET", "/orgs", params={"offset": offset, "limit": 500})
        total = page["total"]
        if wanted in {o["id"] for o in page["items"]}:
            return
        if not page["items"]:
            break
        offset += len(page["items"])

    pytest.fail(
        f"the org is absent from all {total} rows GET /orgs returned — the listing "
        "came back membership-filtered for a super admin, which is the org-switcher bug"
    )


async def test_an_env_super_admin_can_open_a_non_member_org(admin: Api, foreign_org):
    await admin.ok("GET", f"/orgs/{foreign_org['org']['id']}")


async def test_an_env_super_admin_sees_every_app_in_a_non_member_org(admin: Api, foreign_org):
    listing = await admin.ok("GET", f"/orgs/{foreign_org['org']['id']}/apps")
    assert foreign_org["app"]["id"] in {a["id"] for a in listing["items"]}


async def test_an_env_super_admin_can_grant_the_owner_role_in_a_non_member_org(
    admin: Api, member: Api, foreign_org
):
    """Adding an owner is gated on being one. A super admin holds no membership
    row anywhere, so this passes only if the gate consults the env allowlist."""
    body = await admin.ok(
        "POST", f"/orgs/{foreign_org['org']['id']}/members", 201,
        json={"user_id": member.user_id, "role": "owner"},
    )
    assert body["role"] == "owner"


async def test_a_runtime_granted_super_admin_can_create_an_org(foreign_org):
    """The other source of the privilege. `POST /admin/superadmins` sets the DB
    flag, and the holder must then clear the same org-creation gate the env
    allowlist clears — the fixture's org exists only because it did."""
    assert foreign_org["org"]["id"]
    role = await foreign_org["creator"].ok("GET", f"/orgs/{foreign_org['org']['id']}/my-role")
    assert role["is_admin"] is True


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_org_routes_require_authentication(anon, org):
    assert (await anon("GET", "/orgs")).status_code == 401
    assert (await anon("GET", f"/orgs/{org['id']}")).status_code == 401
    assert (await anon("GET", f"/orgs/{org['id']}/members")).status_code == 401
