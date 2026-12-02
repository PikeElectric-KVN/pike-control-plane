"""Record pages — what the parent → child drill-down reads from the server.

* `GET /tables/{id}/records/labels?ids=` names records by the table's title
  column (link cells, page headers and breadcrumbs — no more loading whole
  tables to show a name);
* `GET /tables/{id}/records/{rid}/children` lists every column in the org that
  links to this table, with how many rows point at the record;
* `PATCH /tables/{id}` `display_field` picks the title column.
"""
from __future__ import annotations

import pytest

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


async def _field(admin: Api, table_id: str, name: str, field_type: str = "text", **extra) -> dict:
    return await admin.ok("POST", f"/tables/{table_id}/fields", 201,
                          json={"name": name, "label": name.title(), "field_type": field_type, **extra})


@pytest.fixture
async def company_with_children(admin: Api, app) -> dict:
    companies = await admin.ok("POST", f"/apps/{app['id']}/tables", 201,
                               json={"name": unique("companies"), "display_name": "Companies"})
    await _field(admin, companies["id"], "code")
    await _field(admin, companies["id"], "name")
    contacts = await admin.ok("POST", f"/apps/{app['id']}/tables", 201,
                              json={"name": unique("contacts"), "display_name": "Contacts"})
    await _field(admin, contacts["id"], "full_name")
    await _field(admin, contacts["id"], "company_id", "relation", related_table_id=companies["id"])
    notes = await admin.ok("POST", f"/apps/{app['id']}/tables", 201,
                           json={"name": unique("notes"), "display_name": "Notes"})
    await _field(admin, notes["id"], "body")
    # A plain text column linked through link_config counts as a child too.
    company_ref = await _field(admin, notes["id"], "company_ref")
    await admin.ok("PATCH", f"/fields/{company_ref['id']}",
                   json={"link_config": {"kind": "table", "table_id": companies["id"]}})

    acme = await admin.ok("POST", f"/tables/{companies['id']}/records", 201,
                          json={"code": "AC", "name": "Acme Corp"})
    other = await admin.ok("POST", f"/tables/{companies['id']}/records", 201,
                           json={"code": "OT", "name": "Other"})
    for who in ("Ann", "Bob"):
        await admin.ok("POST", f"/tables/{contacts['id']}/records", 201,
                       json={"full_name": who, "company_id": acme["id"]})
    await admin.ok("POST", f"/tables/{contacts['id']}/records", 201,
                   json={"full_name": "Cy", "company_id": other["id"]})
    await admin.ok("POST", f"/tables/{notes['id']}/records", 201,
                   json={"body": "hello", "company_ref": acme["id"]})
    return {"companies": companies, "contacts": contacts, "notes": notes, "acme": acme, "other": other}


async def test_labels_name_records_by_a_name_column(admin: Api, company_with_children):
    c = company_with_children
    labels = await admin.ok("GET", f"/tables/{c['companies']['id']}/records/labels",
                            params={"ids": f"{c['acme']['id']},{c['other']['id']},missing"})
    assert labels == {c["acme"]["id"]: "Acme Corp", c["other"]["id"]: "Other"}


async def test_the_title_column_can_be_chosen(admin: Api, company_with_children):
    c = company_with_children
    body = await admin.ok("PATCH", f"/tables/{c['companies']['id']}", json={"display_field": "code"})
    assert body["display_field"] == "code"

    labels = await admin.ok("GET", f"/tables/{c['companies']['id']}/records/labels",
                            params={"ids": c["acme"]["id"]})
    assert labels[c["acme"]["id"]] == "AC"

    r = await admin.patch(f"/tables/{c['companies']['id']}", json={"display_field": "nope"})
    assert r.status_code == 422, r.text
    cleared = await admin.ok("PATCH", f"/tables/{c['companies']['id']}", json={"display_field": ""})
    assert cleared["display_field"] is None


async def test_children_lists_every_linking_column_with_counts(admin: Api, company_with_children):
    c = company_with_children
    kids = await admin.ok("GET", f"/tables/{c['companies']['id']}/records/{c['acme']['id']}/children")

    by_table = {k["table_id"]: k for k in kids}
    assert by_table[c["contacts"]["id"]]["count"] == 2
    assert by_table[c["contacts"]["id"]]["fk_column"] == "company_id"
    assert by_table[c["notes"]["id"]]["count"] == 1, "a link_config table link should count as a child"


async def test_an_outsider_gets_no_labels(member: Api, company_with_children):
    c = company_with_children
    r = await member.get(f"/tables/{c['companies']['id']}/records/labels", params={"ids": c["acme"]["id"]})
    assert r.status_code in (403, 404), r.text


async def test_deleting_a_parent_with_children_says_why(admin: Api, company_with_children):
    """A header with lines used to fail on the foreign key with a bare 500 —
    which the browser couldn't read (no CORS headers), so the app said
    "you're offline". Now: a 409 naming what still links to it."""
    c = company_with_children
    r = await admin.delete(f"/tables/{c['companies']['id']}/records/{c['acme']['id']}")
    assert r.status_code == 409, r.text
    msg = r.json()["error"]["message"]
    assert "2 Contacts records" in msg, msg

    contacts = await admin.ok("GET", f"/tables/{c['contacts']['id']}/records",
                              params={"filter_col": "company_id", "filter_val": c["acme"]["id"]})
    for row in contacts["items"]:
        await admin.ok("DELETE", f"/tables/{c['contacts']['id']}/records/{row['id']}", (200, 204))
    await admin.ok("DELETE", f"/tables/{c['companies']['id']}/records/{c['acme']['id']}", (200, 204))


async def test_labels_ignore_a_field_that_is_not_a_column(admin: Api, company_with_children):
    """`field` only picks one of the table's own columns — anything else
    (including injection-shaped text) falls back to the title column."""
    c = company_with_children
    for bogus in ("nope", 'name" FROM x --', "name; DROP TABLE x"):
        labels = await admin.ok("GET", f"/tables/{c['companies']['id']}/records/labels",
                                params={"ids": c["acme"]["id"], "field": bogus})
        assert labels == {c["acme"]["id"]: "Acme Corp"}, bogus

    by_code = await admin.ok("GET", f"/tables/{c['companies']['id']}/records/labels",
                             params={"ids": c["acme"]["id"], "field": "CODE"})
    assert by_code == {c["acme"]["id"]: "AC"}
