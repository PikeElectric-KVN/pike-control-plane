"""Module: the org-level Tables and DB Designer screens.

`GET /orgs/{id}/table-access`, `GET|POST /orgs/{id}/tables`,
`GET|PUT /orgs/{id}/designer`, `POST /orgs/{id}/relationships` — plus the
relationship-id routes, whose gate moved with them.

Tables belong to the org, but roles still live on apps. So these routes keep a
user's rights exactly as they were on the app-level screens: an action is
allowed when SOME app in the org grants it, and is carried out as that app.
The suite pins both halves — nobody gains a right no app gives them, and
nobody loses one because it comes from a different app than they expected.
"""
from __future__ import annotations

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


async def _sibling(admin: Api, org) -> dict:
    return await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Sibling")})


async def _table(admin: Api, app) -> dict:
    return await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("tbl"), "display_name": "T"},
    )


# ── Access ────────────────────────────────────────────────────────────────────


async def test_an_admin_may_do_everything_and_is_told_which_app_acts(admin: Api, org, app):
    access = await admin.ok("GET", f"/orgs/{org['id']}/table-access")
    assert all(access["can"].values()), access
    assert set(access["apps"].values()) == {app["id"]}


async def test_a_contributor_may_look_but_not_reshape(admin: Api, org, app):
    """A Contributor edits records; the shape of the data is not theirs to move
    — the same line the app-level Tables screen drew."""
    contributor = await app_user(admin, org, app, "Contributor")

    access = await contributor.ok("GET", f"/orgs/{org['id']}/table-access")

    assert access["can"]["view"] is True
    assert access["apps"]["view"] == app["id"]
    for action in ("create", "edit", "delete"):
        assert access["can"][action] is False, (action, access)
    # Export was never a table:edit right — the app route gated it on builder
    # access alone, which a Contributor has — and the org screen keeps that.
    assert access["can"]["export"] is True


async def test_rights_come_from_whichever_app_grants_them(admin: Api, org, app):
    """Admin in the second app only: the org screens act as that app, not as
    the first app in the org, which grants this user nothing."""
    sibling = await _sibling(admin, org)
    user = await app_user(admin, org, sibling, "Admin")

    access = await user.ok("GET", f"/orgs/{org['id']}/table-access")

    assert access["apps"]["view"] == sibling["id"]
    assert access["apps"]["create"] == sibling["id"]


async def test_a_stranger_gets_nothing(member: Api, org):
    r = await member.get(f"/orgs/{org['id']}/table-access")
    assert r.status_code == 403, r.text
    r = await member.get(f"/orgs/{org['id']}/tables/with-fields")
    assert r.status_code == 403, r.text


# ── Tables ────────────────────────────────────────────────────────────────────


async def test_the_org_lists_every_table_whichever_app_created_it(admin: Api, org, app):
    ours = await _table(admin, app)
    theirs = await _table(admin, await _sibling(admin, org))

    page = await admin.ok("GET", f"/orgs/{org['id']}/tables/with-fields")

    ids = {t["id"] for t in page["items"]}
    assert {ours["id"], theirs["id"]} <= ids


async def test_a_table_created_at_org_level_is_the_orgs(admin: Api, org, app):
    created = await admin.ok(
        "POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("orgtbl")},
    )

    assert created["org_id"] == org["id"]
    # Every app sees it: there is no owner to scope it to.
    listed = await admin.ok("GET", f"/apps/{app['id']}/tables")
    assert created["id"] in {t["id"] for t in listed["items"]}


async def test_a_contributor_cannot_create_a_table_at_org_level(admin: Api, org, app):
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.post(f"/orgs/{org['id']}/tables", json={"name": unique("nope")})
    assert r.status_code == 403, r.text


# ── Designer ──────────────────────────────────────────────────────────────────


async def test_the_org_canvas_holds_every_app_s_relationships(admin: Api, org, app):
    a, b = await _table(admin, app), await _table(admin, app)
    sibling = await _sibling(admin, org)
    theirs = await admin.ok(
        "POST", f"/apps/{sibling['id']}/relationships", 201,
        json={"from_table_id": a["id"], "to_table_id": b["id"], "relationship_type": "one_to_one"},
    )
    ours = await admin.ok(
        "POST", f"/orgs/{org['id']}/relationships", 201,
        json={"from_table_id": b["id"], "to_table_id": a["id"], "relationship_type": "one_to_many"},
    )

    layout = await admin.ok("GET", f"/orgs/{org['id']}/designer")

    assert {ours["id"], theirs["id"]} <= {r["id"] for r in layout["relationships"]}
    assert {a["id"], b["id"]} <= {t["id"] for t in layout["tables"]}


async def test_the_org_canvas_has_its_own_arrangement(admin: Api, org, app):
    """One arrangement per org: saving it does not move any app's legacy canvas."""
    t = await _table(admin, app)
    positions = {t["id"]: {"x": 40, "y": 80}}

    saved = await admin.ok(
        "PUT", f"/orgs/{org['id']}/designer", json={"node_positions": positions},
    )
    assert saved["node_positions"] == positions

    await admin.ok("PUT", f"/orgs/{org['id']}/designer", json={"viewport": {"x": 1, "y": 2, "zoom": 1}})
    again = await admin.ok("GET", f"/orgs/{org['id']}/designer")
    assert again["node_positions"] == positions, "a viewport-only save wiped the positions"
    assert (await admin.ok("GET", f"/apps/{app['id']}/designer"))["node_positions"] == {}


async def test_a_contributor_may_read_the_org_canvas_but_not_move_it(admin: Api, org, app):
    contributor = await app_user(admin, org, app, "Contributor")

    await contributor.ok("GET", f"/orgs/{org['id']}/designer")
    r = await contributor.put(f"/orgs/{org['id']}/designer", json={"viewport": {"x": 0, "y": 0, "zoom": 1}})
    assert r.status_code == 403, r.text


async def test_a_portal_only_admin_is_told_why(admin: Api, org, app, member: Api):
    """The role allows the edit; the portal-only flag refuses it — and says so,
    as the app-level designer did."""
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    admin_role = next(r for r in roles if r["name"] == "Admin")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": admin_role["id"],
                         "portal_only": True})

    r = await member.put(f"/orgs/{org['id']}/designer", json={"viewport": {"x": 0, "y": 0, "zoom": 1}})

    assert r.status_code == 403, r.text
    assert "Portal-only" in r.json()["error"]["message"]


async def test_a_relationship_cannot_reach_into_another_org(admin: Api, org, app):
    ours = await _table(admin, app)
    slug = unique("other").replace("_", "-")
    other_org = await admin.ok("POST", "/orgs", 201, json={"name": f"Other {slug}", "slug": slug})
    other_app = await admin.ok("POST", f"/orgs/{other_org['id']}/apps", 201, json={"name": unique("X")})
    foreign = await _table(admin, other_app)

    r = await admin.post(
        f"/orgs/{org['id']}/relationships",
        json={"from_table_id": ours["id"], "to_table_id": foreign["id"],
              "relationship_type": "one_to_many"},
    )

    assert r.status_code in (400, 422), r.text


async def test_an_edge_can_be_edited_by_an_admin_of_another_app(admin: Api, org, app):
    """The edge belongs to the org's model, not to the app that drew it, so
    table:edit in any app of the org is enough to change it."""
    a, b = await _table(admin, app), await _table(admin, app)
    rel = await admin.ok(
        "POST", f"/apps/{app['id']}/relationships", 201,
        json={"from_table_id": a["id"], "to_table_id": b["id"], "relationship_type": "one_to_many"},
    )
    other_admin = await app_user(admin, org, await _sibling(admin, org), "Admin")

    moved = await other_admin.ok("PATCH", f"/relationships/{rel['id']}", json={"canvas_x": 12.0})

    assert moved["canvas_x"] == 12.0


# ── An org with no apps ───────────────────────────────────────────────────────
#
# A fresh environment, or a data model promoted ahead of its apps, has tables
# and no app to act as. The org's owners/admins (and super admins) act as the
# org; nobody else gains anything, and an admin of ANOTHER org gains nothing
# here.


async def _org_admin(admin: Api, org) -> Api:
    """A non-super-admin user who is an admin of `org` and holds no app role."""
    from .conftest import _register_and_login
    user = await _register_and_login(
        admin.client, f"{unique('orgadmin')}@example.com", "Member1234!", "Org Admin",
    )
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": user.user_id, "role": "admin"})
    return user


async def test_an_org_admin_works_on_tables_with_no_app(admin: Api, org):
    owner = await _org_admin(admin, org)

    access = await owner.ok("GET", f"/orgs/{org['id']}/table-access")
    assert all(access["can"].values()), access
    assert set(access["apps"].values()) == {""}  # "" = acting as the org

    a = await owner.ok("POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("cust")})
    b = await owner.ok("POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("ord")})
    col = unique("name")
    await owner.ok("POST", f"/tables/{a['id']}/fields", 201,
                   json={"name": col, "label": "Name", "field_type": "text"})

    page = await owner.ok("GET", f"/orgs/{org['id']}/tables/with-fields")
    assert {a["id"], b["id"]} <= {t["id"] for t in page["items"]}
    fetched = await owner.ok("GET", f"/tables/{a['id']}")
    assert col in {f["name"] for f in fetched["fields"]}

    await owner.ok("POST", f"/tables/{a['id']}/records", 201, json={col: "Acme"})
    rows = await owner.ok("GET", f"/tables/{a['id']}/records")
    assert any(r.get(col) == "Acme" for r in rows["items"])

    rel = await owner.ok(
        "POST", f"/orgs/{org['id']}/relationships", 201,
        json={"from_table_id": a["id"], "to_table_id": b["id"], "relationship_type": "one_to_many"},
    )
    assert rel["app_id"] is None
    canvas = await owner.ok("GET", f"/orgs/{org['id']}/designer")
    assert rel["id"] in {r["id"] for r in canvas["relationships"]}


async def test_a_plain_org_member_gets_nothing_with_no_app(admin: Api, org, member: Api):
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    t = await admin.ok("POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("t")})

    assert (await member.get(f"/orgs/{org['id']}/tables/with-fields")).status_code == 403
    assert (await member.post(f"/orgs/{org['id']}/tables", json={"name": unique("x")})).status_code == 403
    assert (await member.get(f"/tables/{t['id']}")).status_code == 403


async def test_an_admin_of_another_org_gets_nothing_here(admin: Api, org):
    other_slug = unique("other").replace("_", "-")
    other = await admin.ok("POST", "/orgs", 201, json={"name": f"Org {other_slug}", "slug": other_slug})
    outsider = await _org_admin(admin, other)
    t = await admin.ok("POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("t")})

    assert (await outsider.get(f"/tables/{t['id']}")).status_code == 403
    assert (await outsider.get(f"/tables/{t['id']}/records")).status_code == 403


async def test_saved_views_need_an_app(admin: Api, org):
    owner = await _org_admin(admin, org)
    t = await owner.ok("POST", f"/orgs/{org['id']}/tables", 201, json={"name": unique("t")})
    r = await owner.post(f"/tables/{t['id']}/views", json={"name": "Mine", "config": {}})
    assert r.status_code == 422, r.text
    assert "app" in r.text.lower()


async def test_deleting_an_app_keeps_the_relationships_it_drew(admin: Api, org, app):
    a, b = await _table(admin, app), await _table(admin, app)
    rel = await admin.ok(
        "POST", f"/apps/{app['id']}/relationships", 201,
        json={"from_table_id": a["id"], "to_table_id": b["id"], "relationship_type": "one_to_one"},
    )
    await admin.ok("DELETE", f"/apps/{app['id']}", 204)

    canvas = await admin.ok("GET", f"/orgs/{org['id']}/designer")
    assert rel["id"] in {r["id"] for r in canvas["relationships"]}
