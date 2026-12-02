"""Module: `app/api/routes/forms.py` — form + form-field CRUD, submission, export/import."""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def form(admin: Api, app, table_with_fields):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/forms", 201,
        json={
            "table_id": table_with_fields["id"],
            "name": unique("Intake"),
            "description": "fixture form",
        },
    )


@pytest.fixture
def cols(table_with_fields):
    return table_with_fields["field_names"]


async def _field_id(admin: Api, table_id: str, name: str) -> str:
    body = await admin.ok("GET", f"/tables/{table_id}/fields")
    return next(f["id"] for f in body["items"] if f["name"] == name)


# ── POST /apps/{app_id}/forms ─────────────────────────────────────────────────


async def test_create_form(admin: Api, app, table_with_fields):
    name = unique("Signup")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/forms", 201,
        json={"table_id": table_with_fields["id"], "name": name, "is_public": True},
    )
    assert body["name"] == name
    assert body["table_id"] == table_with_fields["id"]
    assert body["app_id"] == app["id"]
    assert body["is_public"] is True


async def test_create_form_requires_table_and_name(admin: Api, app, table):
    assert (
        await admin.post(f"/apps/{app['id']}/forms", json={"name": "No Table"})
    ).status_code == 422
    assert (
        await admin.post(f"/apps/{app['id']}/forms", json={"table_id": table["id"]})
    ).status_code == 422


async def test_create_form_forbidden_for_non_member(member: Api, app, table):
    r = await member.post(
        f"/apps/{app['id']}/forms", json={"table_id": table["id"], "name": "X"}
    )
    assert r.status_code == 403


# ── GET /apps/{app_id}/forms ──────────────────────────────────────────────────


async def test_list_forms(admin: Api, app, form):
    assert_contains(await admin.ok("GET", f"/apps/{app['id']}/forms"), form["id"], "form")


async def test_list_forms_paginates(admin: Api, app, form):
    body = await admin.ok("GET", f"/apps/{app['id']}/forms", params={"limit": 1})
    assert len(body["items"]) <= 1


# ── GET/PATCH/DELETE /forms/{form_id} ─────────────────────────────────────────


async def test_get_form(admin: Api, form):
    body = await admin.ok("GET", f"/forms/{form['id']}")
    assert body["id"] == form["id"]


async def test_get_unknown_form_is_404(admin: Api):
    assert (await admin.get(f"/forms/{uuid.uuid4()}")).status_code == 404


async def test_update_form(admin: Api, form):
    body = await admin.ok(
        "PATCH", f"/forms/{form['id']}",
        json={"name": "Renamed Form", "description": "d", "is_public": True},
    )
    assert body["name"] == "Renamed Form"
    assert body["is_public"] is True


async def test_update_form_steps_config_round_trips(admin: Api, form):
    steps = [{"step": 1, "title": "Details"}, {"step": 2, "title": "Review"}]
    body = await admin.ok("PATCH", f"/forms/{form['id']}", json={"steps_config": steps})
    assert body["steps_config"] == steps

    refetched = await admin.ok("GET", f"/forms/{form['id']}")
    assert refetched["steps_config"] == steps


async def test_delete_form(admin: Api, form):
    await admin.ok("DELETE", f"/forms/{form['id']}", 204)
    assert (await admin.get(f"/forms/{form['id']}")).status_code == 404


# ── Form fields ───────────────────────────────────────────────────────────────


async def test_add_form_field(admin: Api, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    body = await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201,
        json={"field_id": field_id, "display_order": 1, "is_required": True, "label": "Name"},
    )
    assert body["field_id"] == field_id
    assert body["is_required"] is True
    assert body["label"] == "Name"


async def test_list_form_fields(admin: Api, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    created = await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id}
    )
    listed = await admin.ok("GET", f"/forms/{form['id']}/fields")
    assert created["id"] in [f["id"] for f in listed]


async def test_listed_field_count_tracks_attachments(admin: Api, app, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    listed = await admin.ok("GET", f"/apps/{app['id']}/forms")
    mine = next(f for f in listed["items"] if f["id"] == form["id"])
    assert mine["field_count"] == 1


async def test_detail_field_count_tracks_attachments(admin: Api, form, table_with_fields, cols):
    """Regression: `field_count` was populated only by the list route, so a
    client that opened a form directly read the schema default of 0 however many
    fields the form actually had."""
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    body = await admin.ok("GET", f"/forms/{form['id']}")
    assert body["field_count"] == 1


async def test_update_form_field(admin: Api, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    created = await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id}
    )
    body = await admin.ok(
        "PATCH", f"/form-fields/{created['id']}",
        json={"label": "Updated", "is_required": True, "col_span": 1, "display_order": 3},
    )
    assert body["label"] == "Updated"
    assert body["is_required"] is True
    assert body["col_span"] == 1
    assert body["display_order"] == 3


async def test_form_field_visibility_condition_round_trips(
    admin: Api, form, table_with_fields, cols
):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    created = await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id}
    )
    condition = {"field": cols["bool"], "op": "eq", "value": True}
    body = await admin.ok(
        "PATCH", f"/form-fields/{created['id']}", json={"visibility_condition": condition}
    )
    assert body["visibility_condition"] == condition


async def test_delete_form_field(admin: Api, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    created = await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id}
    )
    await admin.ok("DELETE", f"/form-fields/{created['id']}", 204)

    listed = await admin.ok("GET", f"/forms/{form['id']}/fields")
    assert created["id"] not in [f["id"] for f in listed]


# ── POST /forms/{form_id}/submit ──────────────────────────────────────────────


async def test_submit_form_creates_a_record(admin: Api, form, table_with_fields, cols):
    """`data` is keyed by **field id**, not column name — that is the contract."""
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    await admin.ok(
        "POST", f"/forms/{form['id']}/submit", 201, json={"data": {field_id: "from-form"}}
    )

    rows = await admin.ok("GET", f"/tables/{table_with_fields['id']}/records")
    assert any(r[cols["text"]] == "from-form" for r in rows["items"]), (
        f"submitted value not persisted: {rows['items']}"
    )


async def test_submit_ignores_values_for_fields_the_form_does_not_expose(
    admin: Api, form, table_with_fields, cols
):
    """A form is the allow-list: a field it doesn't carry must not be writable."""
    tid = table_with_fields["id"]
    exposed = await _field_id(admin, tid, cols["text"])
    hidden = await _field_id(admin, tid, cols["number"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": exposed})

    await admin.ok(
        "POST", f"/forms/{form['id']}/submit", 201,
        json={"data": {exposed: "ok", hidden: 999}},
    )

    row = (await admin.ok("GET", f"/tables/{tid}/records"))["items"][0]
    assert row[cols["text"]] == "ok"
    assert row[cols["number"]] is None, (
        "a value for a field outside the form was written to the record"
    )


async def test_submit_enforces_a_required_form_field(admin: Api, form, table_with_fields, cols):
    tid = table_with_fields["id"]
    field_id = await _field_id(admin, tid, cols["text"])
    await admin.ok(
        "POST", f"/forms/{form['id']}/fields", 201,
        json={"field_id": field_id, "is_required": True, "label": "Name"},
    )
    existing = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "old"})

    r = await admin.post(
        f"/forms/{form['id']}/submit",
        json={"data": {field_id: "   "}, "record_id": existing["id"]},
    )
    assert r.status_code in (400, 422), f"blank required field accepted: {r.status_code}"
    assert "required" in r.text.lower()


async def test_submit_form_with_record_id_updates(admin: Api, form, table_with_fields, cols):
    tid = table_with_fields["id"]
    field_id = await _field_id(admin, tid, cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    existing = await admin.ok("POST", f"/tables/{tid}/records", 201, json={cols["text"]: "old"})
    await admin.ok(
        "POST", f"/forms/{form['id']}/submit", 201,
        json={"data": {field_id: "new"}, "record_id": existing["id"]},
    )

    refetched = await admin.ok("GET", f"/tables/{tid}/records/{existing['id']}")
    assert refetched[cols["text"]] == "new", "submitting with record_id must update, not insert"

    rows = await admin.ok("GET", f"/tables/{tid}/records")
    assert rows["total"] == 1, "update-mode submit must not create a second row"


async def test_submit_form_applies_context_values(admin: Api, form, table_with_fields, cols):
    """`context_values` land on the record regardless of the form's field list."""
    tid = table_with_fields["id"]
    await admin.ok(
        "POST", f"/forms/{form['id']}/submit", 201,
        json={"data": {}, "context_values": {cols["text"]: "contextual"}},
    )
    rows = await admin.ok("GET", f"/tables/{tid}/records")
    assert any(r[cols["text"]] == "contextual" for r in rows["items"])


async def test_submit_unknown_form_is_404(admin: Api):
    r = await admin.post(f"/forms/{uuid.uuid4()}/submit", json={"data": {}})
    assert r.status_code == 404


# ── Export / import ───────────────────────────────────────────────────────────


async def test_export_form_returns_a_bundle(admin: Api, form, table_with_fields, cols):
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    bundle = await admin.ok("GET", f"/forms/{form['id']}/export")
    assert bundle["format"] == "pike-form"
    assert bundle["form"]["name"] == form["name"]
    assert bundle["form"]["table_id"] == table_with_fields["id"]
    assert [f["field_id"] for f in bundle["fields"]] == [field_id]
    assert bundle["form"]["is_public"] is False, (
        "an export must never carry public access into the target app"
    )


async def test_export_then_import_round_trips(admin: Api, app, form, table_with_fields, cols):
    """Export → import must yield a usable second form, not a 500."""
    field_id = await _field_id(admin, table_with_fields["id"], cols["text"])
    await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={"field_id": field_id})

    bundle = await admin.ok("GET", f"/forms/{form['id']}/export")
    imported = await admin.ok(
        "POST", f"/apps/{app['id']}/forms/import", (200, 201), json=bundle
    )

    new_id = imported.get("form_id") or imported.get("id")
    assert new_id and new_id != form["id"], "import must mint a fresh form id"

    copy = await admin.ok("GET", f"/forms/{new_id}")
    assert copy["is_public"] is False, "imports come in locked down until re-enabled"

    copied_fields = await admin.ok("GET", f"/forms/{new_id}/fields")
    assert [f["field_id"] for f in copied_fields] == [field_id], (
        "the field list must come across with the form"
    )


async def test_import_rejects_a_document_without_the_format_marker(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/forms/import", json={"form": {"name": "Smuggled"}}
    )
    assert r.status_code in (400, 422), f"unmarked payload accepted: {r.status_code}"


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_form_routes_require_authentication(anon, app, form):
    assert (await anon("GET", f"/apps/{app['id']}/forms")).status_code == 401
    assert (await anon("GET", f"/forms/{form['id']}")).status_code == 401
