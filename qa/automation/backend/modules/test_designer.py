"""Module: `app/api/routes/designer.py` — the schema canvas and its relationships.

Five routes: read the canvas, save its layout, and create / update / delete the
relationship edges drawn on it.

Two things shape this suite.

**The canvas is org-wide, not app-wide.** Apps in an org share one Postgres
schema and every table in it is visible to every app, so `GET
/apps/{id}/designer` returns *all* the org's tables and flags the ones another
app owns with `is_linked`. There is nothing to "link in" — the distinction the
flag draws is ownership, not reach.

**Layout and structure are different things with different gates.** Node
positions and the viewport are cosmetic state stored on the app; the
relationship rows are part of the app's definition. Both are gated on
`table:edit`, which is deliberately above Contributor: a Contributor edits
*records*, and the shape of the data is not theirs to move.

The relationship routes are also where the module's gating is least uniform —
`POST /apps/{id}/relationships` carries the builder-surface dependency and the
`PATCH` / `DELETE` routes do not, since they take a relationship id rather than
an app id and resolve the app from the row. The tests below pin what each one
actually enforces rather than assuming the three agree.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio

#: The viewport a canvas that has never been saved reports.
DEFAULT_VIEWPORT = {"x": 0, "y": 0, "zoom": 0.7}


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


@pytest.fixture
def designer_url(app) -> str:
    return f"/apps/{app['id']}/designer"


@pytest.fixture
async def second_table(admin: Api, app) -> dict:
    return await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("other"), "display_name": "Other Table"},
    )


@pytest.fixture
async def relationship(admin: Api, app, table, second_table) -> dict:
    return await admin.ok(
        "POST", f"/apps/{app['id']}/relationships", 201,
        json={"from_table_id": table["id"], "to_table_id": second_table["id"],
              "relationship_type": "one_to_many"},
    )


@pytest.fixture
async def portal_admin(admin: Api, org, app, member: Api) -> Api:
    """A member holding the app's **Admin** role but flagged `portal_only`.

    The one identity that separates the two gates in this module: they have
    every permission the role grants, including `table:edit`, while being
    barred from the builder surface. Anything they can reach is reachable
    without builder access.
    """
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201,
                   json={"user_id": member.user_id, "role": "member"})
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    admin_role = next(r for r in roles if r["name"] == "Admin")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": member.user_id, "role_id": admin_role["id"],
                         "portal_only": True})
    return member


def _table_entry(layout: dict, table_id: str) -> dict | None:
    return next((t for t in layout["tables"] if t["id"] == table_id), None)


# ── GET /apps/{app_id}/designer ───────────────────────────────────────────────


async def test_a_fresh_canvas_has_no_layout_and_a_default_viewport(
    admin: Api, app, designer_url, table
):
    layout = await admin.ok("GET", designer_url)
    assert layout["app_id"] == app["id"]
    assert layout["node_positions"] == {}
    assert layout["viewport"] == DEFAULT_VIEWPORT
    assert layout["relationships"] == []
    assert _table_entry(layout, table["id"]) is not None


async def test_each_table_carries_its_columns_in_display_order(
    admin: Api, designer_url, table_with_fields
):
    """The canvas draws the columns inside each node, so the fields travel with
    the table rather than needing a request per node."""
    entry = _table_entry(await admin.ok("GET", designer_url), table_with_fields["id"])
    names = [f["name"] for f in entry["fields"]]
    assert set(table_with_fields["field_names"].values()) <= set(names)
    orders = [f["display_order"] for f in entry["fields"]]
    assert orders == sorted(orders)
    assert entry["physical_table_name"]


async def test_system_columns_are_shown_and_marked_as_system(
    admin: Api, designer_url, table
):
    """They are on the canvas because they are real columns a relationship can
    point at — `to_field_id` is routinely `id` — and flagged because they are
    not the user's to rename or remove."""
    entry = _table_entry(await admin.ok("GET", designer_url), table["id"])
    system = [f for f in entry["fields"] if f["is_system"]]
    assert system, "no system fields on the canvas"
    assert any(f["is_primary_key"] for f in entry["fields"])


async def test_a_sibling_apps_table_is_on_the_canvas_like_any_other(
    admin: Api, org, app, designer_url, table
):
    """Org-wide visibility is the point: both apps write to one schema, so the
    neighbour's table is genuinely usable from here. Nothing distinguishes it —
    tables have no owning app, so there is no "theirs" to flag. `is_linked`
    survives only as a frozen `false` for older clients that still read it."""
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201,
                             json={"name": unique("Sibling")})
    theirs = await admin.ok("POST", f"/apps/{sibling['id']}/tables", 201,
                            json={"name": unique("theirs"), "display_name": "Theirs"})

    layout = await admin.ok("GET", designer_url)
    assert _table_entry(layout, theirs["id"])["is_linked"] is False
    assert _table_entry(layout, table["id"])["is_linked"] is False


async def test_every_app_sees_every_relationship_in_the_org(
    admin: Api, org, app, designer_url, relationship, table, second_table
):
    """An edge is part of the org's data model, as its tables are: the FK it
    provisions is in the one shared schema whichever app drew it. Forms, grids
    and reports read relationships through this route, so an edge drawn in the
    org DB Designer — stamped with whichever app granted the edit — must reach
    every app."""
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201,
                             json={"name": unique("Sibling")})
    theirs = await admin.ok("POST", f"/apps/{sibling['id']}/relationships", 201,
                            json={"from_table_id": second_table["id"],
                                  "to_table_id": table["id"],
                                  "relationship_type": "one_to_one"})

    both = {relationship["id"], theirs["id"]}
    ours = await admin.ok("GET", designer_url)
    assert {r["id"] for r in ours["relationships"]} == both
    theirs_layout = await admin.ok("GET", f"/apps/{sibling['id']}/designer")
    assert {r["id"] for r in theirs_layout["relationships"]} == both


async def test_a_viewer_may_read_the_canvas(admin: Api, org, app, designer_url):
    """`table:view`, not `table:edit` — the schema diagram is documentation as
    much as it is a builder tool."""
    viewer = await app_user(admin, org, app, "Viewer")
    layout = await viewer.ok("GET", designer_url)
    assert layout["app_id"] == app["id"]


async def test_a_stranger_cannot_read_the_canvas(member: Api, designer_url):
    r = await member.get(designer_url)
    assert r.status_code == 403, r.text
    assert _error(r)["code"] == "FORBIDDEN"


# ── PUT /apps/{app_id}/designer ───────────────────────────────────────────────


async def test_saving_the_layout_returns_the_whole_canvas_back(
    admin: Api, designer_url, table
):
    """One round trip: the client that just dragged a node gets the canvas it
    should now be rendering, rather than having to re-fetch it."""
    saved = await admin.ok("PUT", designer_url, json={
        "node_positions": {table["id"]: {"x": 120, "y": 40}},
        "viewport": {"x": -10, "y": 5, "zoom": 1.25},
    })
    assert saved["node_positions"] == {table["id"]: {"x": 120, "y": 40}}
    assert saved["viewport"] == {"x": -10, "y": 5, "zoom": 1.25}
    assert _table_entry(saved, table["id"]) is not None

    assert (await admin.ok("GET", designer_url))["node_positions"] == saved["node_positions"]


async def test_saving_only_the_viewport_leaves_the_node_positions_alone(
    admin: Api, designer_url, table
):
    """The two are saved by different gestures — panning and dragging — so a
    pan must not reset the layout.

    Regression: a partial save once wiped the half it did not mention, because the route
    dumped the whole model and the service's merge fallback could never fire.
    """
    await admin.ok("PUT", designer_url,
                   json={"node_positions": {table["id"]: {"x": 7, "y": 7}}})
    after = await admin.ok("PUT", designer_url, json={"viewport": {"x": 0, "y": 0, "zoom": 2}})
    assert after["node_positions"] == {table["id"]: {"x": 7, "y": 7}}
    assert after["viewport"]["zoom"] == 2


async def test_relationships_sent_with_the_layout_are_ignored(
    admin: Api, designer_url, table, second_table
):
    """The request schema still accepts a `relationships` list, but edges are
    created through their own endpoint — a layout save is cosmetic and must not
    be able to change the app's definition as a side effect."""
    saved = await admin.ok("PUT", designer_url, json={
        "relationships": [{"from_table_id": table["id"], "to_table_id": second_table["id"],
                           "relationship_type": "one_to_many"}],
        "node_positions": {},
    })
    assert saved["relationships"] == []
    assert (await admin.ok("GET", designer_url))["relationships"] == []


async def test_a_contributor_cannot_move_the_canvas(admin: Api, org, app, designer_url):
    """Contributor is a data role. The shape of the schema — and the diagram of
    it everyone else reads — is not theirs to rearrange."""
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.put(designer_url, json={"node_positions": {}})
    assert r.status_code == 403, r.text
    assert "table" in _error(r)["message"]


async def test_a_portal_only_member_cannot_save_the_layout(portal_admin: Api, designer_url):
    r = await portal_admin.put(designer_url, json={"node_positions": {}})
    assert r.status_code == 403, r.text
    assert "Portal-only" in _error(r)["message"]


# ── POST /apps/{app_id}/relationships ─────────────────────────────────────────


async def test_creating_a_relationship_puts_an_edge_on_the_canvas(
    admin: Api, app, designer_url, table, second_table
):
    rel = await admin.ok("POST", f"/apps/{app['id']}/relationships", 201, json={
        "from_table_id": table["id"], "to_table_id": second_table["id"],
        "relationship_type": "many_to_many", "canvas_x": 15.5, "canvas_y": -3.0})
    assert rel["app_id"] == app["id"]
    assert rel["relationship_type"] == "many_to_many"
    assert rel["canvas_x"] == 15.5 and rel["canvas_y"] == -3.0

    edges = (await admin.ok("GET", designer_url))["relationships"]
    assert [e["id"] for e in edges] == [rel["id"]]


async def test_a_one_to_many_labels_itself_with_the_column_on_the_many_side(
    admin: Api, app, table, second_table, table_with_fields
):
    """`fk_column_name` is the edge's label. For a one-to-many the FK lives on
    the TARGET, so the label has to come from `to_field_id`; taking it from the
    source would render the parent's primary key and describe the join
    backwards."""
    fk_field_name = table_with_fields["field_names"]["text"]
    fk_field = next(f for f in table_with_fields["fields"] if f["name"] == fk_field_name)

    rel = await admin.ok("POST", f"/apps/{app['id']}/relationships", 201, json={
        "from_table_id": second_table["id"], "to_table_id": table_with_fields["id"],
        "relationship_type": "one_to_many", "to_field_id": fk_field["id"]})
    assert rel["fk_column_name"] == fk_field_name


async def test_other_relationship_types_label_themselves_from_the_source(
    admin: Api, app, second_table, table_with_fields
):
    fk_field_name = table_with_fields["field_names"]["text"]
    fk_field = next(f for f in table_with_fields["fields"] if f["name"] == fk_field_name)

    rel = await admin.ok("POST", f"/apps/{app['id']}/relationships", 201, json={
        "from_table_id": table_with_fields["id"], "to_table_id": second_table["id"],
        "relationship_type": "one_to_one", "from_field_id": fk_field["id"]})
    assert rel["fk_column_name"] == fk_field_name


async def test_a_relationship_may_point_at_a_table_another_app_owns(
    admin: Api, org, app, table
):
    """Not an oversight — it is the same org-wide schema the canvas renders.
    The edge is still owned by this app and invisible from the neighbour's."""
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201,
                             json={"name": unique("Sibling")})
    theirs = await admin.ok("POST", f"/apps/{sibling['id']}/tables", 201,
                            json={"name": unique("theirs"), "display_name": "Theirs"})

    rel = await admin.ok("POST", f"/apps/{app['id']}/relationships", 201, json={
        "from_table_id": table["id"], "to_table_id": theirs["id"],
        "relationship_type": "one_to_many"})
    assert rel["to_table_id"] == theirs["id"]


async def test_a_contributor_cannot_draw_a_relationship(
    admin: Api, org, app, table, second_table
):
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.post(f"/apps/{app['id']}/relationships", json={
        "from_table_id": table["id"], "to_table_id": second_table["id"],
        "relationship_type": "one_to_many"})
    assert r.status_code == 403, r.text


async def test_a_portal_only_member_cannot_draw_a_relationship(
    portal_admin: Api, app, table, second_table
):
    r = await portal_admin.post(f"/apps/{app['id']}/relationships", json={
        "from_table_id": table["id"], "to_table_id": second_table["id"],
        "relationship_type": "one_to_many"})
    assert r.status_code == 403, r.text
    assert "Portal-only" in _error(r)["message"]


# ── PATCH / DELETE /relationships/{relationship_id} ───────────────────────────


async def test_a_relationship_can_be_retyped_and_repositioned(
    admin: Api, designer_url, relationship
):
    updated = await admin.ok("PATCH", f"/relationships/{relationship['id']}", json={
        "relationship_type": "one_to_one", "canvas_x": 42.0, "canvas_y": 9.0})
    assert updated["relationship_type"] == "one_to_one"
    assert updated["canvas_x"] == 42.0

    edge = (await admin.ok("GET", designer_url))["relationships"][0]
    assert edge["relationship_type"] == "one_to_one"
    assert edge["canvas_x"] == 42.0


async def test_an_omitted_field_is_left_as_it_was(admin: Api, relationship):
    """The update applies only what was sent, so moving an edge cannot
    accidentally retype it."""
    updated = await admin.ok("PATCH", f"/relationships/{relationship['id']}",
                             json={"canvas_y": 11.0})
    assert updated["relationship_type"] == relationship["relationship_type"]
    assert updated["canvas_y"] == 11.0


async def test_deleting_a_relationship_takes_the_edge_off_the_canvas(
    admin: Api, designer_url, relationship
):
    await admin.ok("DELETE", f"/relationships/{relationship['id']}", 204)
    assert (await admin.ok("GET", designer_url))["relationships"] == []


async def test_the_tables_survive_the_relationship(
    admin: Api, designer_url, relationship, table, second_table
):
    """Deleting the edge deletes the edge. These relationship rows describe the
    diagram; they are not what holds the data together."""
    await admin.ok("DELETE", f"/relationships/{relationship['id']}", 204)
    layout = await admin.ok("GET", designer_url)
    assert _table_entry(layout, table["id"]) is not None
    assert _table_entry(layout, second_table["id"]) is not None


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
async def test_an_unknown_relationship_is_a_404_for_someone_allowed_to_ask(
    admin: Api, method
):
    """These two routes take a relationship id and look the app up from the
    row, so an id that matches nothing resolves to no app at all. A super admin
    passes the permission check anyway and reaches the lookup, which is what
    makes the honest answer available."""
    r = await admin.request(method, f"/relationships/{uuid.uuid4()}", json={"canvas_x": 1.0})
    assert r.status_code == 404, r.text
    assert _error(r)["code"] == "NOT_FOUND"


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
async def test_an_unknown_relationship_is_a_403_for_everyone_else(member: Api, method):
    """The same request from an ordinary account stops at the permission check
    — the resolved app is empty, so nothing grants `table:edit` on it. An id
    that is not yours does not tell you whether it is anyone's."""
    r = await member.request(method, f"/relationships/{uuid.uuid4()}", json={"canvas_x": 1.0})
    assert r.status_code == 403, r.text


async def test_a_stranger_cannot_touch_a_relationship(member: Api, relationship):
    for method in ("PATCH", "DELETE"):
        r = await member.request(method, f"/relationships/{relationship['id']}",
                                 json={"canvas_x": 1.0})
        assert r.status_code == 403, r.text


async def test_a_contributor_cannot_touch_a_relationship(admin: Api, org, app, relationship):
    contributor = await app_user(admin, org, app, "Contributor")
    for method in ("PATCH", "DELETE"):
        r = await contributor.request(method, f"/relationships/{relationship['id']}",
                                      json={"canvas_x": 1.0})
        assert r.status_code == 403, r.text


async def test_a_portal_only_member_cannot_delete_a_relationship(
    portal_admin: Api, relationship
):
    """Regression: the two relationship-id routes once skipped the portal-only surface
    check, so a portal-only admin could delete edges they could not create.
    """
    r = await portal_admin.delete(f"/relationships/{relationship['id']}")
    assert r.status_code == 403, r.text
    assert "Portal-only" in _error(r)["message"]
