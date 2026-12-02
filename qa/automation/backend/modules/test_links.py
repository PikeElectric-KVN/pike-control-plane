"""Links — a column that points at a user, a record in another table, or a lookup option.

The link (what it points at, how it shows, what it copies) lives on the FIELD:
tables are shared by every app in the org, so a link must behave the same in
all of them, and the server applies its fills on every write path. Lookup
lists are org-wide reference data, like tables.
"""
from __future__ import annotations

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


async def _field(admin: Api, table_id: str, name: str, field_type: str = "text", **extra) -> dict:
    return await admin.ok(
        "POST", f"/tables/{table_id}/fields", 201,
        json={"name": name, "label": name.title(), "field_type": field_type, **extra},
    )


async def _table(admin: Api, app: dict, label: str) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/tables", 201,
                          json={"name": unique(label.lower()), "display_name": label})


@pytest.fixture
async def customers(admin: Api, app) -> dict:
    t = await _table(admin, app, "Customers")
    for name in ("name", "phone", "secret"):
        await _field(admin, t["id"], name)
    return t


@pytest.fixture
async def orders(admin: Api, app, customers) -> dict:
    t = await _table(admin, app, "Orders")
    fields = {n: await _field(admin, t["id"], n) for n in ("customer_id", "customer_phone", "status", "status_label")}
    return {**t, "fields": fields}


async def _link_customer(admin: Api, orders: dict, customers: dict, **extra) -> dict:
    return await admin.ok("PATCH", f"/fields/{orders['fields']['customer_id']['id']}", json={
        "link_config": {"kind": "table", "table_id": customers["id"], "display_field": "name"},
        "auto_populate": [{"source_column": "phone", "target_field_name": "customer_phone"}],
        **extra,
    })


# ── Table links ───────────────────────────────────────────────────────────────


async def test_a_table_link_copies_columns_of_the_linked_record(admin: Api, customers, orders):
    body = await _link_customer(admin, orders, customers)
    assert body["link_config"]["display_field"] == "name"
    cust = await admin.ok("POST", f"/tables/{customers['id']}/records", 201,
                          json={"name": "Acme", "phone": "555-0100"})

    order = await admin.ok("POST", f"/tables/{orders['id']}/records", 201,
                           json={"customer_id": cust["id"]})

    assert order["customer_phone"] == "555-0100"


async def test_repicking_the_linked_record_refreshes_the_copy(admin: Api, customers, orders):
    await _link_customer(admin, orders, customers)
    a = await admin.ok("POST", f"/tables/{customers['id']}/records", 201, json={"name": "A", "phone": "1"})
    b = await admin.ok("POST", f"/tables/{customers['id']}/records", 201, json={"name": "B", "phone": "2"})
    order = await admin.ok("POST", f"/tables/{orders['id']}/records", 201, json={"customer_id": a["id"]})

    updated = await admin.ok("PATCH", f"/tables/{orders['id']}/records/{order['id']}",
                             json={"customer_id": b["id"]})

    assert updated["customer_phone"] == "2"


async def test_a_fill_from_a_column_the_linked_table_lacks_is_rejected(admin: Api, customers, orders):
    r = await admin.patch(f"/fields/{orders['fields']['customer_id']['id']}", json={
        "link_config": {"kind": "table", "table_id": customers["id"]},
        "auto_populate": [{"source_column": "fax", "target_field_name": "customer_phone"}],
    })
    assert r.status_code == 422, r.text
    assert "fax" in r.json()["error"]["message"]


async def test_also_fill_needs_a_link(admin: Api, orders):
    r = await admin.patch(f"/fields/{orders['fields']['status']['id']}", json={
        "auto_populate": [{"source_column": "value", "target_field_name": "status_label"}],
    })
    assert r.status_code == 422, r.text
    assert "link" in r.json()["error"]["message"].lower()


async def test_a_link_to_a_table_in_another_org_is_rejected(admin: Api, orders):
    other_org = await admin.ok("POST", "/orgs", 201,
                               json={"name": unique("Org"), "slug": unique("org").replace("_", "-")})
    other_app = await admin.ok("POST", f"/orgs/{other_org['id']}/apps", 201, json={"name": unique("App")})
    foreign = await _table(admin, other_app, "Foreign")

    r = await admin.patch(f"/fields/{orders['fields']['customer_id']['id']}",
                          json={"link_config": {"kind": "table", "table_id": foreign["id"]}})
    assert r.status_code == 422, r.text


async def test_a_fill_never_copies_a_column_the_user_cannot_see(admin: Api, org, app, customers, orders):
    """A contributor whose role hides `secret` on Customers must not get it
    copied into an order by linking to the customer."""
    await admin.ok("PATCH", f"/fields/{orders['fields']['customer_id']['id']}", json={
        "link_config": {"kind": "table", "table_id": customers["id"]},
        "auto_populate": [{"source_column": "secret", "target_field_name": "customer_phone"}],
    })
    cust = await admin.ok("POST", f"/tables/{customers['id']}/records", 201,
                          json={"name": "Acme", "secret": "s3cr3t"})
    contributor = await app_user(admin, org, app, "Contributor")
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    role = next(r for r in roles if r["name"] == "Contributor")
    fields = await admin.ok("GET", f"/tables/{customers['id']}/fields")
    secret = next(f for f in fields["items"] if f["name"] == "secret")
    await admin.ok(
        "PUT", f"/roles/{role['id']}/field-permissions",
        json={"permissions": [{"field_id": secret["id"], "is_hidden": True}]},
    )

    order = await contributor.ok("POST", f"/tables/{orders['id']}/records", 201,
                                 json={"customer_id": cust["id"]})

    assert order.get("customer_phone") in (None, ""), "a hidden column leaked through a link fill"


# ── Lookup links + org-wide lookup lists ─────────────────────────────────────


@pytest.fixture
async def statuses(admin: Api, app) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/lookups", (200, 201), json={
        "name": unique("Statuses"), "lookup_type": "static",
        "options": [{"value": "o", "label": "Open", "code": "OPN"}, {"value": "c", "label": "Closed"}],
    })


async def test_a_text_column_linked_to_a_lookup_fills_from_the_option(admin: Api, orders, statuses):
    await admin.ok("PATCH", f"/fields/{orders['fields']['status']['id']}", json={
        "link_config": {"kind": "lookup", "lookup_id": statuses["id"]},
        "auto_populate": [{"source_column": "label", "target_field_name": "status_label"}],
    })

    order = await admin.ok("POST", f"/tables/{orders['id']}/records", 201, json={"status": "o"})

    assert order["status_label"] == "Open"


async def test_another_app_in_the_org_can_use_a_lookup_list(admin: Api, org, statuses):
    """Lookup lists are shared like tables — a contributor of app B resolves
    app A's list (a link column on a shared table needs it)."""
    app_b = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("B")})
    user_b = await app_user(admin, org, app_b, "Contributor")

    listed = await user_b.ok("GET", f"/apps/{app_b['id']}/lookups")
    options = await user_b.ok("GET", f"/lookups/{statuses['id']}/resolve",
                              headers={"X-Pike-App-Id": app_b["id"]})

    mine = next(l for l in listed if l["id"] == statuses["id"])
    assert mine["app_name"], "a shared list should say which app it came from"
    assert {o["value"] for o in options} == {"o", "c"}


async def test_an_outsider_still_cannot_read_a_lookup(member: Api, statuses):
    r = await member.get(f"/lookups/{statuses['id']}/resolve")
    assert r.status_code == 403, r.text


async def test_deleting_the_creating_app_keeps_the_list(admin: Api, org, statuses, app):
    keeper = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Keeper")})
    await admin.ok("DELETE", f"/apps/{app['id']}", 204)

    body = await admin.ok("GET", f"/lookups/{statuses['id']}", headers={"X-Pike-App-Id": keeper["id"]})

    assert body["app_id"] is None
    assert body["org_id"] == org["id"]
