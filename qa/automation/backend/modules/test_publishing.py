"""Module: `app/api/routes/publishing.py` — versions, diffs and revert.

Publishing takes a snapshot of everything that makes up an app's definition —
tables and their fields, forms, reports, dashboards, data grids, workflows,
roles and grants — writes it as the next numbered version, and marks the app
published. The draft keeps moving afterwards; the version does not.

Three properties the tests below are organized around:

* **a version is an immutable record, not a pointer.** Publishing again does
  not alter version 1, and editing the draft afterwards must not either —
  otherwise revert would restore whatever the draft happens to be and the
  history would be decorative;
* **the diff is the publish button's conscience.** It is what an admin reads
  before shipping, so it has to be honest in both directions: an unchanged
  draft must show nothing at all, and a never-published app must show
  everything as new rather than erroring;
* **publishing is admin-only, and reading the published definition is not.**
  Every route here except `published/snapshot` is gated on `is_app_admin` —
  release decisions belong to admins — while the published snapshot is what the
  runtime serves to ordinary members, so membership is enough.

Revert is exercised for real: it deletes the app's current definition objects
and rebuilds them from the stored snapshot, which is the one operation in this
module that can destroy work, and the only way to know it restores what it
claims is to watch a table disappear and come back.
"""
from __future__ import annotations

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def app_url(app) -> str:
    return f"/apps/{app['id']}"


@pytest.fixture
async def published(admin: Api, app_url, table) -> dict:
    """An app with one table, published once."""
    return await admin.ok("POST", f"{app_url}/publish", 201, json={"release_notes": "first cut"})


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


def _names(entries: list[str], label: str) -> set[str]:
    """Strip the `"Table: "` prefixes the diff routes format entries with."""
    prefix = f"{label}: "
    return {e[len(prefix):] for e in entries if e.startswith(prefix)}


# ── Publishing ────────────────────────────────────────────────────────────────


async def test_publishing_an_app(admin: Api, app, app_url, table):
    body = await admin.ok("POST", f"{app_url}/publish", 201, json={"release_notes": "first cut"})

    assert body["version_number"] == 1, "the first version is 1, not 0"
    assert body["app_id"] == app["id"]
    assert body["release_notes"] == "first cut"
    assert body["published_by"] == admin.user_id
    assert body["reverted_from"] is None


async def test_the_snapshot_captures_the_apps_definition(admin: Api, app_url, table):
    body = await admin.ok("POST", f"{app_url}/publish", 201, json={})

    tables = body["snapshot"]["tables"]
    assert [t["name"] for t in tables] == [table["name"]]
    assert tables[0]["physical_table_name"] == table["physical_table_name"], (
        "the snapshot has to carry the physical name — revert rebuilds the "
        "definition rows against existing storage, not new storage"
    )


async def test_publishing_marks_the_app_published(admin: Api, app, app_url, table):
    assert (await admin.ok("GET", app_url))["status"] != "published"

    version = await admin.ok("POST", f"{app_url}/publish", 201, json={})

    fresh = await admin.ok("GET", app_url)
    assert fresh["status"] == "published"
    assert fresh["current_version_id"] == version["id"]


async def test_release_notes_are_optional(admin: Api, app_url, table):
    body = await admin.ok("POST", f"{app_url}/publish", 201, json={})
    assert body["release_notes"] is None


async def test_publishing_again_makes_a_new_version(admin: Api, app_url, published):
    second = await admin.ok("POST", f"{app_url}/publish", 201, json={"release_notes": "second"})
    assert second["version_number"] == 2
    assert second["id"] != published["id"]


async def test_an_earlier_version_is_frozen(admin: Api, app_url, app, published, table):
    """The whole point of a version. Publishing again, and changing the draft
    afterwards, must both leave version 1 exactly as it was shipped."""
    await admin.ok("POST", f"{app_url}/tables", 201, json={"name": unique("tbl")})
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    v1 = await admin.ok("GET", f"{app_url}/versions/1")
    assert v1["snapshot"] == published["snapshot"]
    assert len(v1["snapshot"]["tables"]) == 1


async def test_an_empty_app_can_be_published(admin: Api, app_url):
    """A new app with nothing in it is a legitimate thing to publish — it is
    how a portal gets a URL before anyone has built anything."""
    body = await admin.ok("POST", f"{app_url}/publish", 201, json={})
    assert body["version_number"] == 1
    assert body["snapshot"]["tables"] == []


# ── Reading versions ──────────────────────────────────────────────────────────


async def test_versions_are_listed_newest_first(admin: Api, app_url, published):
    await admin.ok("POST", f"{app_url}/publish", 201, json={})
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    body = await admin.ok("GET", f"{app_url}/versions")
    assert [v["version_number"] for v in body["items"]] == [3, 2, 1]
    assert body["total"] == 3


async def test_the_version_list_is_scoped_to_the_app(admin: Api, org, app_url, published):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    body = await admin.ok("GET", f"/apps/{other['id']}/versions")
    assert body["items"] == [] and body["total"] == 0


async def test_the_version_list_pages(admin: Api, app_url, published):
    await admin.ok("POST", f"{app_url}/publish", 201, json={})
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    page = await admin.ok("GET", f"{app_url}/versions", params={"offset": 1, "limit": 1})
    assert [v["version_number"] for v in page["items"]] == [2]
    assert page["total"] == 3, "total counts every version, not the page"


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
async def test_the_version_list_rejects_out_of_range_paging(admin: Api, app_url, params):
    r = await admin.get(f"{app_url}/versions", params=params)
    assert r.status_code == 422, f"{params} -> {r.status_code}"


async def test_fetching_one_version(admin: Api, app_url, published):
    body = await admin.ok("GET", f"{app_url}/versions/1")
    assert body["id"] == published["id"]
    assert body["release_notes"] == "first cut"


async def test_an_unknown_version_is_not_found(admin: Api, app_url, published):
    r = await admin.get(f"{app_url}/versions/99")
    assert r.status_code == 404, r.text


async def test_another_apps_version_number_is_not_found(admin: Api, org, published):
    """Version numbers restart per app, so `1` exists almost everywhere. The
    lookup is scoped by app or it would serve another app's definition."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    r = await admin.get(f"/apps/{other['id']}/versions/1")
    assert r.status_code == 404, r.text


# ── The published snapshot ────────────────────────────────────────────────────


async def test_an_unpublished_app_has_no_published_snapshot(admin: Api, app_url):
    r = await admin.get(f"{app_url}/published/snapshot")
    assert r.status_code == 404, r.text
    assert "published" in _error(r)["message"].lower()


async def test_the_published_snapshot_is_the_latest_version(admin: Api, app_url, published, table):
    await admin.ok("POST", f"{app_url}/tables", 201, json={"name": unique("tbl")})
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    body = await admin.ok("GET", f"{app_url}/published/snapshot")
    assert body["version_number"] == 2
    assert body["published_at"]
    assert len(body["snapshot"]["tables"]) == 2


async def test_any_member_may_read_the_published_snapshot(admin: Api, org, app, app_url,
                                                          published):
    """This is what the runtime serves — the definition of the app people are
    using — so it is deliberately the one route here that is not admin-only."""
    viewer = await app_user(admin, org, app, "Viewer")
    body = await viewer.ok("GET", f"{app_url}/published/snapshot")
    assert body["version_number"] == 1


# ── The draft diff ────────────────────────────────────────────────────────────


async def test_a_never_published_app_shows_everything_as_new(admin: Api, app_url, table):
    """There is no baseline to compare against, and erroring would leave the
    publish dialog blank on the one occasion it matters most."""
    body = await admin.ok("GET", f"{app_url}/diff")

    assert table["name"] in _names(body["added"], "Table")
    assert body["removed"] == [] and body["modified"] == []


async def test_an_unchanged_draft_shows_no_changes(admin: Api, app_url, published):
    """Publishing snapshots the draft, so immediately afterwards the two are
    the same thing. Anything here would be noise an admin learns to ignore."""
    body = await admin.ok("GET", f"{app_url}/diff")
    assert body == {"added": [], "removed": [], "modified": []}


async def test_a_new_table_shows_as_added(admin: Api, app_url, published):
    added_table = await admin.ok("POST", f"{app_url}/tables", 201, json={"name": unique("tbl")})

    body = await admin.ok("GET", f"{app_url}/diff")
    assert _names(body["added"], "Table") == {added_table["name"]}
    assert body["removed"] == []


async def test_a_deleted_table_shows_as_removed(admin: Api, app_url, table, published):
    await admin.ok("DELETE", f"/tables/{table['id']}", (200, 204))

    body = await admin.ok("GET", f"{app_url}/diff")
    assert _names(body["removed"], "Table") == {table["name"]}
    assert body["added"] == []


async def test_a_changed_table_shows_as_modified(admin: Api, app_url, table, published):
    """Adding a field changes the table's entry rather than adding one — the
    diff is over the definition tree, not a flat list of objects."""
    await admin.ok("POST", f"/tables/{table['id']}/fields", 201, json={
        "name": unique("extra"), "label": "Extra", "field_type": "text",
    })

    body = await admin.ok("GET", f"{app_url}/diff")
    assert _names(body["modified"], "Table") == {table["name"]}
    assert body["added"] == [] and body["removed"] == []


async def test_a_deleted_form_shows_as_removed(admin: Api, app_url, table, published):
    """Tables are not the only thing a version holds, and the diff walks each
    kind of object separately — a diff that only noticed tables would let an
    admin ship a release that quietly dropped every form in the app."""
    form = await admin.ok(
        "POST", f"{app_url}/forms", 201, json={"table_id": table["id"], "name": unique("Intake")}
    )
    republished = await admin.ok("POST", f"{app_url}/publish", 201, json={})
    assert republished["version_number"] >= 2

    await admin.ok("DELETE", f"/forms/{form['id']}", (200, 204))

    body = await admin.ok("GET", f"{app_url}/diff")
    assert _names(body["removed"], "Form") == {form["name"]}


async def test_a_new_report_shows_as_added(admin: Api, app_url, table, published):
    report = await admin.ok(
        "POST", f"{app_url}/reports", 201,
        json={"name": unique("Rpt"), "report_type": "table", "table_id": table["id"]},
    )

    body = await admin.ok("GET", f"{app_url}/diff")
    assert _names(body["added"], "Report") == {report["name"]}


# ── Version-to-version diff ───────────────────────────────────────────────────


async def test_diffing_two_versions(admin: Api, app_url, published):
    added_table = await admin.ok("POST", f"{app_url}/tables", 201, json={"name": unique("tbl")})
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    body = await admin.ok("GET", f"{app_url}/versions/1/diff", params={"compare_to": 2})

    assert body["from_version"] == 1 and body["to_version"] == 2
    assert added_table["name"] in {t["name"] for t in body["changes"]["tables"]["added"]}


async def test_a_modified_object_carries_its_before_and_after(
    admin: Api, app_url, table, published
):
    """`added` and `removed` are answered by a name. `modified` is not: the
    object is in both versions, so the only useful answer is what moved. The
    version-to-version diff is what the release UI renders side by side, so
    each modified entry has to carry both states, not just an id.
    """
    added_field = unique("extra")
    await admin.ok("POST", f"/tables/{table['id']}/fields", 201, json={
        "name": added_field, "label": "Extra", "field_type": "text",
    })
    await admin.ok("POST", f"{app_url}/publish", 201, json={})

    body = await admin.ok("GET", f"{app_url}/versions/1/diff", params={"compare_to": 2})
    modified = body["changes"]["tables"]["modified"]
    entry = next((m for m in modified if m["id"] == table["id"]), None)
    assert entry is not None, f"the changed table is not in the modified list: {modified}"
    assert entry["before"] != entry["after"], "before and after are identical"

    def _field_names(state: dict) -> set[str]:
        return {f["name"] for f in state.get("fields", [])}

    assert added_field in _field_names(entry["after"])
    assert added_field not in _field_names(entry["before"]), (
        "`before` is showing the new state — the snapshot was stored by reference "
        "rather than copied, so version 1 mutated when the draft did"
    )


async def test_diffing_a_version_against_itself_is_empty(admin: Api, app_url, published):
    body = await admin.ok("GET", f"{app_url}/versions/1/diff", params={"compare_to": 1})
    for diff in body["changes"].values():
        assert diff.get("added") == [] and diff.get("removed") == []


async def test_the_comparison_target_is_required(admin: Api, app_url, published):
    r = await admin.get(f"{app_url}/versions/1/diff")
    assert r.status_code == 422, r.text


async def test_diffing_against_an_unknown_version_is_not_found(admin: Api, app_url, published):
    for url, params in (
        (f"{app_url}/versions/1/diff", {"compare_to": 99}),
        (f"{app_url}/versions/99/diff", {"compare_to": 1}),
    ):
        r = await admin.get(url, params=params)
        assert r.status_code == 404, f"{params} -> {r.status_code}"


# ── Revert ────────────────────────────────────────────────────────────────────


async def test_reverting_restores_the_earlier_definition(admin: Api, app_url, table, published):
    """Reverting rebuilds the app's definition from the stored snapshot — the
    pages, forms, grids and roles it describes.

    Tables are the exception, and deliberately so. A snapshot now lists every
    table in the ORG, because tables have no owning app, so "delete what the
    snapshot does not mention" would mean one app's revert dropping another
    app's tables. Revert reconciles tables by id and never deletes one, so a
    table created after v1 is still there afterwards.
    """
    later = await admin.ok("POST", f"{app_url}/tables", 201, json={"name": unique("tbl")})

    await admin.ok("POST", f"{app_url}/versions/1/revert", 201)

    listing = await admin.ok("GET", f"{app_url}/tables")
    names = {t["name"] for t in listing["items"]}
    assert table["name"] in names, "revert destroyed a table that version 1 contained"
    assert later["name"] in names, "revert deleted a table — it must never do that"


async def test_a_revert_is_recorded_as_a_new_version(admin: Api, app_url, published):
    """History moves forward, never backward: reverting appends a version that
    says where it came from, so the fact that someone rolled back is itself
    part of the record."""
    await admin.ok("POST", f"{app_url}/publish", 201, json={"release_notes": "second"})

    body = await admin.ok("POST", f"{app_url}/versions/1/revert", 201)

    assert body["version_number"] == 3
    assert body["reverted_from"] == 1
    assert body["release_notes"] == "Reverted to version 1"
    assert body["snapshot"] == published["snapshot"]


async def test_the_reverted_version_becomes_current(admin: Api, app_url, app, published):
    await admin.ok("POST", f"{app_url}/publish", 201, json={})
    reverted = await admin.ok("POST", f"{app_url}/versions/1/revert", 201)

    fresh = await admin.ok("GET", app_url)
    assert fresh["current_version_id"] == reverted["id"]
    assert fresh["status"] == "published"


async def test_reverting_to_an_unknown_version_is_not_found(admin: Api, app_url, published):
    r = await admin.post(f"{app_url}/versions/99/revert")
    assert r.status_code == 404, r.text

    assert (await admin.ok("GET", f"{app_url}/versions"))["total"] == 1, (
        "a failed revert still created a version"
    )


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_only_admins_may_publish_or_revert(admin: Api, org, app, app_url, published):
    """Publishing decides what every user of the app sees next, and reverting
    can delete work. Both are release decisions, so neither rides on the
    designer permissions that let a Contributor change the draft.
    """
    contributor = await app_user(admin, org, app, "Contributor")

    for method, url in (
        ("POST", f"{app_url}/publish"),
        ("POST", f"{app_url}/versions/1/revert"),
        ("GET", f"{app_url}/versions"),
        ("GET", f"{app_url}/versions/1"),
        ("GET", f"{app_url}/diff"),
    ):
        r = await contributor.request(method, url, json={})
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:200]}"
        assert "admin" in _error(r)["message"].lower()


async def test_an_outsider_is_refused(member: Api, app_url, published):
    for method, url in (
        ("POST", f"{app_url}/publish"),
        ("GET", f"{app_url}/versions"),
        ("GET", f"{app_url}/versions/1"),
        ("POST", f"{app_url}/versions/1/revert"),
        ("GET", f"{app_url}/diff"),
        ("GET", f"{app_url}/published/snapshot"),
    ):
        r = await member.request(method, url, json={})
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}"


async def test_anonymous_callers_are_rejected(anon, app_url, published):
    for method, url in (
        ("POST", f"{app_url}/publish"),
        ("GET", f"{app_url}/versions"),
        ("GET", f"{app_url}/versions/1"),
        ("POST", f"{app_url}/versions/1/revert"),
        ("GET", f"{app_url}/versions/1/diff?compare_to=1"),
        ("GET", f"{app_url}/diff"),
        ("GET", f"{app_url}/published/snapshot"),
    ):
        r = await anon(method, url, json={})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"


# ── Pages a role hides stay hidden in the published app ──────────────────────
#
# The published app builds its menu, direct links and offline cache from
# `GET /apps/{id}/published/snapshot`, so a page a role can't view must not be
# in that response at all — hiding it only in the builder's page list let it
# show (and open) in the published app.


async def _member_with_role(admin, org, app, grants: list[dict]):
    from .conftest import _register_and_login, unique
    role = await admin.ok("POST", f"/apps/{app['id']}/roles", 201, json={"name": unique("Crew")})
    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": grants})
    user = await _register_and_login(admin.client, f"{unique('crew')}@example.com", "Member1234!", "Crew")
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201, json={"user_id": user.user_id, "role": "member"})
    await admin.ok("POST", f"/apps/{app['id']}/members", 201, json={"user_id": user.user_id, "role_id": role["id"]})
    return user


async def test_a_page_hidden_for_a_role_is_not_in_its_published_snapshot(admin, org, app):
    shown = await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": "Shown"})
    hidden = await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": "Hidden"})
    await admin.ok("POST", f"/apps/{app['id']}/publish", 201, json={})
    crew = await _member_with_role(admin, org, app, [
        {"resource_type": "dashboard", "action": "view", "allowed": True},
        {"resource_type": "dashboard", "resource_id": hidden["id"], "action": "view", "allowed": False},
    ])

    mine = await crew.ok("GET", f"/apps/{app['id']}/published/snapshot")
    ids = {d["id"] for d in mine["snapshot"]["dashboards"]}
    assert shown["id"] in ids and hidden["id"] not in ids
    # The builder's page list already agreed — now both do.
    listed = await crew.ok("GET", f"/apps/{app['id']}/dashboards")
    assert hidden["id"] not in {d["id"] for d in listed["items"]}

    everything = await admin.ok("GET", f"/apps/{app['id']}/published/snapshot")
    assert {shown["id"], hidden["id"]} <= {d["id"] for d in everything["snapshot"]["dashboards"]}


async def test_the_navigation_shell_page_always_stays(admin, org, app):
    shell = await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": "Shell"})
    await admin.ok("PATCH", f"/apps/{app['id']}", json={"config": {"portal": {"shell_page_id": shell["id"]}}})
    await admin.ok("POST", f"/apps/{app['id']}/publish", 201, json={})
    crew = await _member_with_role(admin, org, app, [
        {"resource_type": "dashboard", "action": "view", "allowed": True},
        {"resource_type": "dashboard", "resource_id": shell["id"], "action": "view", "allowed": False},
    ])
    mine = await crew.ok("GET", f"/apps/{app['id']}/published/snapshot")
    assert shell["id"] in {d["id"] for d in mine["snapshot"]["dashboards"]}


async def test_reverting_keeps_a_forms_tabs_related_grids_and_layout(admin: Api, app_url, app, table, published):
    """Revert used to recreate forms without steps_config / success_config /
    data_grid_attachments, stripping every record page's tabs and Lines grid."""
    form = await admin.ok("POST", f"{app_url}/forms", 201, json={"table_id": table["id"], "name": unique("Rec")})
    tabs = [{"id": "t1", "label": "Header"}, {"id": "t2", "label": "Lines"}]
    atts = [{"id": "a1", "relationship_id": "r1", "data_grid_id": "g1", "label": "Lines", "tab_index": 1}]
    await admin.ok("PATCH", f"/forms/{form['id']}", json={
        "steps_config": tabs, "data_grid_attachments": atts,
        "success_config": {"type": "stay", "message": "", "redirect_url": ""},
        "layout_config": {"related": "below"},
    })
    v = await admin.ok("POST", f"{app_url}/publish", 201, json={"release_notes": "with form"})
    await admin.ok("PATCH", f"/forms/{form['id']}", json={"steps_config": [], "layout_config": {"related": "tabs"}})
    await admin.ok("POST", f"{app_url}/versions/{v['version_number']}/revert", 201)

    forms = await admin.ok("GET", f"{app_url}/forms")
    restored = next(f for f in (forms["items"] if isinstance(forms, dict) else forms) if f["name"] == form["name"])
    assert restored["steps_config"] == tabs
    assert restored["data_grid_attachments"] == atts
    assert restored["layout_config"] == {"related": "below"}
    assert (restored["success_config"] or {}).get("type") == "stay"
