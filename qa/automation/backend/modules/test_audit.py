"""Module: `app/api/routes/audit.py` — the audit trail and its CSV export.

An audit log is only worth having if it is complete, so these tests never
assert on a log entry the test itself wrote directly. Each one performs a real
product action — create a table, write a record, add a member — and then goes
looking for the event that action should have left behind.

Two route families live here and only one of them currently works. The generic
`/audit/events` feed is exercised in full below; everything under
`/apps/{app_id}/audit` raises before it reaches its own logic, and is pinned by
the strict xfails in the last section rather than being asserted around.

The read routes declare `prefer_replica`; in this environment the replica
resolves to the writer, so nothing here depends on propagation timing.
"""
from __future__ import annotations

import csv
import io
import uuid

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


async def _events(api: Api, app_id: str, **params) -> list[dict]:
    """App-scoped events via the generic feed, which is the route that works."""
    body = await api.ok(
        "GET", "/audit/events", params={"app_id": app_id, "limit": 500, **params}
    )
    return body["items"]


async def _types(api: Api, app_id: str, **params) -> list[str]:
    return [e["event_type"] for e in await _events(api, app_id, **params)]


async def _role_named(admin: Api, app_id: str, name: str) -> dict:
    roles = await admin.ok("GET", f"/apps/{app_id}/roles")
    return next(r for r in roles if r["name"] == name)


# ── The log actually records what happened ────────────────────────────────────


async def test_creating_a_table_is_recorded(admin: Api, app):
    await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("audited")}
    )
    assert "TABLE_CREATED" in await _types(admin, app["id"])


async def test_writing_a_record_is_recorded(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "audited"}
    )
    assert "RECORD_CREATED" in await _types(admin, app["id"])


async def test_adding_a_field_is_recorded(admin: Api, app, table):
    await admin.ok(
        "POST", f"/tables/{table['id']}/fields", 201,
        json={"name": unique("f"), "label": "F", "field_type": "text"},
    )
    assert "FIELD_ADDED" in await _types(admin, app["id"])


async def test_an_event_identifies_its_actor(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "whodunnit"}
    )
    event = next(
        e for e in await _events(admin, app["id"]) if e["event_type"] == "RECORD_CREATED"
    )
    assert event["actor_id"] == admin.user_id, "an event with no actor cannot be audited"
    assert event["actor_email"] == admin.user["email"]
    assert event["org_id"], "every event must be attributable to an org"
    assert event["app_id"] == app["id"]
    assert event["status"] == "success"
    assert event["created_at"], "an event with no timestamp cannot be ordered"


async def test_a_record_event_carries_the_resource_id(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    record = await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "traceable"}
    )
    events = await _events(admin, app["id"], resource_id=str(record["id"]))
    assert events, f"no event referenced the record that was just created: {record['id']}"
    assert all(e["resource_id"] == str(record["id"]) for e in events)


async def test_an_update_is_recorded_separately_from_the_create(
    admin: Api, app, table_with_fields
):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    record = await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "before"})
    await admin.ok("PATCH", f"/tables/{tid}/records/{record['id']}", json={col: "after"})

    types = await _types(admin, app["id"], resource_id=str(record["id"]))
    assert "RECORD_CREATED" in types
    assert "RECORD_UPDATED" in types, "an edit left no trace in the audit log"


async def test_a_delete_is_recorded(admin: Api, app, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    record = await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "doomed"})
    await admin.ok("DELETE", f"/tables/{tid}/records/{record['id']}", 204)

    types = await _types(admin, app["id"], resource_id=str(record["id"]))
    assert "RECORD_DELETED" in types, (
        "a deletion is the event most worth auditing and it was not recorded"
    )


async def test_adding_a_member_is_recorded(admin: Api, app, org, member: Api):
    """Regression: the member-add route once inlined the repository call and so never
    emitted MEMBER_ADDED, unlike the PATCH and DELETE routes beside it.
    """
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    viewer = await _role_named(admin, app["id"], "Viewer")
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": viewer["id"]},
    )
    assert "MEMBER_ADDED" in await _types(admin, app["id"])


async def test_changing_a_members_role_is_recorded(admin: Api, app, org, member: Api):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    viewer = await _role_named(admin, app["id"], "Viewer")
    contributor = await _role_named(admin, app["id"], "Contributor")
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": viewer["id"]},
    )
    await admin.ok(
        "PATCH", f"/apps/{app['id']}/members/{member.user_id}",
        json={"role_id": contributor["id"]},
    )
    assert "MEMBER_ROLE_UPDATED" in await _types(admin, app["id"]), (
        "a privilege escalation left no trace in the audit log"
    )


async def test_removing_a_member_is_recorded(admin: Api, app, org, member: Api):
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    viewer = await _role_named(admin, app["id"], "Viewer")
    await admin.ok(
        "POST", f"/apps/{app['id']}/members", 201,
        json={"user_id": member.user_id, "role_id": viewer["id"]},
    )
    await admin.ok("DELETE", f"/apps/{app['id']}/members/{member.user_id}", 204)
    assert "MEMBER_REMOVED" in await _types(admin, app["id"])


async def test_an_invite_is_recorded(admin: Api, app):
    viewer = await _role_named(admin, app["id"], "Viewer")
    await admin.ok(
        "POST", f"/apps/{app['id']}/invitations", 201,
        json={
            "invitee_email": f"{unique('audited')}@example.com",
            "role_id": viewer["id"],
        },
    )
    assert "INVITE_SENT" in await _types(admin, app["id"])


# ── Filtering ─────────────────────────────────────────────────────────────────


async def test_filter_by_event_category(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(admin, app["id"], event_category="data")
    assert events, "the data category came back empty after a record write"
    assert {e["event_category"] for e in events} == {"data"}, (
        "the category filter let through other categories"
    )


async def test_filter_by_event_type(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(admin, app["id"], event_type="RECORD_CREATED")
    assert events
    assert {e["event_type"] for e in events} == {"RECORD_CREATED"}


async def test_filter_by_actor(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(admin, app["id"], actor_id=admin.user_id)
    assert events
    assert {e["actor_id"] for e in events} == {admin.user_id}


async def test_filter_by_an_actor_who_did_nothing_is_empty(admin: Api, app, member: Api):
    assert await _events(admin, app["id"], actor_id=member.user_id) == []


async def test_filter_by_resource_type(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(admin, app["id"], resource_type="record")
    assert events
    assert {e["resource_type"] for e in events} == {"record"}


async def test_filter_by_status(admin: Api, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(admin, app["id"], status="success")
    assert events
    assert {e["status"] for e in events} == {"success"}


async def test_filters_combine_as_a_conjunction(admin: Api, app, table_with_fields):
    """Two filters must narrow together, not union into a wider result."""
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    events = await _events(
        admin, app["id"], event_category="data", event_type="RECORD_CREATED"
    )
    assert events
    assert all(
        e["event_category"] == "data" and e["event_type"] == "RECORD_CREATED"
        for e in events
    )

    # A pair that cannot both hold must yield nothing.
    assert await _events(
        admin, app["id"], event_category="schema", event_type="RECORD_CREATED"
    ) == []


async def test_an_unmatched_filter_returns_nothing_rather_than_everything(admin: Api, app):
    """A typo in a filter must narrow to zero, never silently fall back to all."""
    body = await admin.ok(
        "GET", "/audit/events",
        params={"app_id": app["id"], "event_type": "NO_SUCH_EVENT_TYPE"},
    )
    assert body["items"] == []
    assert body["total"] == 0


# ── Pagination ────────────────────────────────────────────────────────────────


async def test_events_paginate(admin: Api, app, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(3):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"p{i}"})

    first = await admin.ok(
        "GET", "/audit/events", params={"app_id": app["id"], "limit": 2}
    )
    assert len(first["items"]) == 2
    assert first["total"] >= 3

    second = await admin.ok(
        "GET", "/audit/events", params={"app_id": app["id"], "limit": 2, "offset": 2}
    )
    assert not {e["id"] for e in first["items"]} & {e["id"] for e in second["items"]}, (
        "audit pages overlap, so a reader paging through would see duplicates"
    )


async def test_events_reject_a_bad_page_size(admin: Api, org):
    assert (
        await admin.get("/audit/events", params={"org_id": org["id"], "limit": 0})
    ).status_code == 422
    assert (
        await admin.get("/audit/events", params={"org_id": org["id"], "limit": 501})
    ).status_code == 422
    assert (
        await admin.get("/audit/events", params={"org_id": org["id"], "offset": -1})
    ).status_code == 422


# ── Scoping and tenant isolation ──────────────────────────────────────────────


async def test_org_scoped_events(admin: Api, org, app, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "org-wide"}
    )
    body = await admin.ok("GET", "/audit/events", params={"org_id": org["id"], "limit": 500})
    assert body["items"], "the org-scoped feed is empty after a record write"
    assert {e["org_id"] for e in body["items"]} == {org["id"]}, (
        "another org's events appeared in this org's feed"
    )


async def test_app_scoped_events_exclude_sibling_apps(
    admin: Api, org, app, table_with_fields
):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "mine"}
    )
    other = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Other")}
    )

    events = await _events(admin, other["id"])
    assert all(e["app_id"] == other["id"] for e in events), (
        f"a sibling app's events leaked into this log: {events[:3]}"
    )
    assert not any(e.get("resource_type") == "record" for e in events), (
        "the new app has no records, so it cannot have record events"
    )


async def test_an_unscoped_query_returns_nothing(admin: Api):
    """With no org_id and no app_id there is no tenant to authorise against,
    so the route must fail closed rather than return the whole table."""
    body = await admin.ok("GET", "/audit/events")
    assert body["items"] == []
    assert body["total"] == 0


async def test_events_for_an_unknown_org_are_forbidden(admin: Api):
    r = await admin.get("/audit/events", params={"org_id": str(uuid.uuid4())})
    assert r.status_code in (403, 404), "an arbitrary org id returned data"


async def test_an_outsider_cannot_read_an_orgs_audit_log(member: Api, org):
    r = await member.get("/audit/events", params={"org_id": org["id"]})
    assert r.status_code == 403


async def test_an_outsider_cannot_read_an_apps_audit_log(member: Api, app):
    r = await member.get("/audit/events", params={"app_id": app["id"]})
    assert r.status_code == 403, "a non-member read the audit trail"


# ── CSV export ────────────────────────────────────────────────────────────────


@pytest.fixture
async def org_admin(admin: Api, org, member: Api) -> Api:
    """An identity holding a *real* `org_memberships` row with role `admin`.

    The export check reads that row directly, so the super admin — who is only
    ever an implicit member — cannot stand in for it here. See
    `test_a_super_admin_can_export_org_audit_events` below.
    """
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "admin"},
    )
    return member


async def test_export_org_audit_as_csv(admin: Api, org, org_admin: Api, table_with_fields):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "exported"}
    )
    r = await org_admin.get("/audit/events/export", params={"org_id": org["id"]})
    assert r.status_code == 200, r.text[:400]
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers.get("content-disposition", "")

    rows = list(csv.reader(io.StringIO(r.text)))
    assert len(rows) >= 2, f"the export has a header but no data: {r.text[:300]}"
    header = [h.lower() for h in rows[0]]
    for required in ("event_type", "created_at"):
        assert any(required in h for h in header), f"{required} missing from {header}"


async def test_the_csv_export_reflects_a_filter(
    admin: Api, org, org_admin: Api, table_with_fields
):
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "filtered"}
    )
    r = await org_admin.get(
        "/audit/events/export",
        params={"org_id": org["id"], "event_type": "NO_SUCH_EVENT_TYPE"},
    )
    assert r.status_code == 200
    rows = list(csv.reader(io.StringIO(r.text)))
    assert len(rows) <= 1, f"an unmatched filter still exported rows: {rows[:3]}"


async def test_a_super_admin_can_export_org_audit_events(admin: Api, org, table_with_fields):
    """Regression: _assert_can_export once looked only for a literal org_memberships row,
    so a super admin was refused an export of the feed they can already read.
    """
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "exported"}
    )
    # The same identity can read the feed, which makes the export refusal
    # inconsistent rather than merely strict.
    await admin.ok("GET", "/audit/events", params={"org_id": org["id"]})

    r = await admin.get("/audit/events/export", params={"org_id": org["id"]})
    assert r.status_code == 200, r.text[:300]


async def test_org_export_requires_org_admin(admin: Api, org, member: Api):
    """Read access to the feed does not imply the right to exfiltrate it."""
    await admin.ok(
        "POST", f"/orgs/{org['id']}/members", 201,
        json={"user_id": member.user_id, "role": "member"},
    )
    await member.ok("GET", "/audit/events", params={"org_id": org["id"]})  # reading is fine

    r = await member.get("/audit/events/export", params={"org_id": org["id"]})
    assert r.status_code == 403, "a plain org member exported the full audit trail"


async def test_export_is_closed_to_outsiders(member: Api, org):
    assert (
        await member.get("/audit/events/export", params={"org_id": org["id"]})
    ).status_code == 403


async def test_export_without_a_scope_is_rejected(admin: Api):
    r = await admin.get("/audit/events/export")
    assert r.status_code == 403, "an unscoped export would dump every tenant's log"


# ── /apps/{app_id}/audit — currently unreachable ──────────────────────────────
#
# Both routes below are pinned rather than worked around. The app-level audit
# log is the only one the product UI links to, so this is not a cosmetic gap:
# the audit screen is dead for every app, and `export_app_audit_events` fails
# the same way, which means an operator cannot retrieve the trail by any route
# that scopes to a single app.

_NAIVE_DATETIME_BUG = (
    "BUG: `audit_events.created_at` is declared `DateTime` with no "
    "`timezone=True` (models/audit.py:25) and rows are written with a naive "
    "`datetime.utcnow()` (audit/emitter.py:56), so the column is "
    "TIMESTAMP WITHOUT TIME ZONE. Both app-scoped audit routes build their "
    "60-day retention cutoff with `datetime.now(timezone.utc)` — an *aware* "
    "value — and compare the two. asyncpg refuses the parameter with "
    "`DataError: can't subtract offset-naive and offset-aware datetimes`, "
    "which is not a `PikeException`, so the caller gets a 500. "
    "Fix: make the cutoff naive (`datetime.utcnow() - timedelta(...)`) to match "
    "the column, or migrate the column to `TIMESTAMP WITH TIME ZONE` and make "
    "`emit_event` write aware timestamps. The two must agree."
)


async def test_app_scoped_audit_route_is_readable(admin: Api, app, table_with_fields):
    """Regression: the 60-day cutoff was aware while audit_events.created_at is naive, so
    asyncpg refused the parameter and the route 500d for every app.
    """
    """`purge_old_events` (audit_service.py:143) runs before any query, so the
    route fails for every app regardless of filters."""
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    body = await admin.ok("GET", f"/apps/{app['id']}/audit", params={"limit": 500})
    assert "RECORD_CREATED" in [e["event_type"] for e in body["items"]]


async def test_app_scoped_audit_export_is_downloadable(admin: Api, app, table_with_fields):
    """Regression: the export passed the same aware cutoff as from_date, so it 500d even
    though the org-level export worked.
    """
    """`export_app_audit_events` (audit.py:287) passes the same aware cutoff as
    `from_date`, so the export fails even though the org-level export works."""
    col = table_with_fields["field_names"]["text"]
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={col: "x"}
    )
    r = await admin.get(f"/apps/{app['id']}/audit/export")
    assert r.status_code == 200
    assert len(list(csv.reader(io.StringIO(r.text)))) >= 2


async def test_the_app_audit_route_still_refuses_outsiders(member: Api, app):
    """The access check runs before the broken retention sweep, so the 403 half
    of this route is genuinely enforced and must stay that way after the fix."""
    assert (await member.get(f"/apps/{app['id']}/audit")).status_code == 403
    assert (await member.get(f"/apps/{app['id']}/audit/export")).status_code == 403


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_audit_routes_require_authentication(anon, app, org):
    assert (await anon("GET", f"/apps/{app['id']}/audit")).status_code == 401
    assert (await anon("GET", f"/apps/{app['id']}/audit/export")).status_code == 401
    assert (await anon("GET", "/audit/events")).status_code == 401
    assert (await anon("GET", "/audit/events/export")).status_code == 401
