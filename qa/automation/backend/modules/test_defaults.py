"""Defaults, rule defaults and user auto-fill — applied by the server on every create path.

The contract (see `RecordService.build_insert_values`):

* precedence: a value the caller sent > default rule > ``Field.default_value``;
* tokens resolve against the *acting* user — ``{{current_user}}``,
  ``{{current_user.name}}``, ``{{current_user.email}}`` — on the grid/API path,
  form submits, imports and workflows alike;
* a user column with ``auto_populate`` copies the user's name / email into
  other columns, only for members of the table's org;
* nothing ever overwrites a value the caller sent.

These are the behaviours that "my default rule doesn't work" reports were about,
so each one is asserted through the public API rather than the service.
"""
from __future__ import annotations

from datetime import date

import pytest

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


async def _field(admin: Api, table_id: str, name: str, field_type: str = "text", **extra) -> dict:
    return await admin.ok(
        "POST", f"/tables/{table_id}/fields", 201,
        json={"name": name, "label": name.title(), "field_type": field_type, **extra},
    )


@pytest.fixture
async def people(admin: Api, table) -> dict:
    """A table with a user column and the columns it should fill."""
    tid = table["id"]
    fields = {}
    for name, ftype in (
        ("user_id", "user"), ("user_name", "text"), ("user_email", "text"),
        ("status", "text"), ("due", "date"), ("priority", "text"),
        ("owner", "text"), ("owner_email", "text"),
    ):
        fields[name] = await _field(admin, tid, name, ftype)
    return {"id": tid, "fields": fields}


async def _make_user_field(admin: Api, people: dict) -> None:
    await admin.ok("PATCH", f"/fields/{people['fields']['user_id']['id']}", json={
        "default_value": "{{current_user}}",
        "auto_populate": [
            {"source_column": "full_name", "target_field_name": "user_name"},
            {"source_column": "email", "target_field_name": "user_email"},
        ],
    })


# ── User field: default to the logged-in user + fill name/email ──────────────


async def test_a_new_record_gets_the_logged_in_user_and_their_name_and_email(admin: Api, people):
    await _make_user_field(admin, people)

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    assert rec["user_id"] == admin.user_id
    assert rec["user_name"] == admin.user["full_name"]
    assert rec["user_email"] == admin.user["email"]
    assert rec["created_by"] == admin.user_id


async def test_auto_fill_never_overwrites_a_value_the_caller_sent(admin: Api, people):
    await _make_user_field(admin, people)

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={"user_name": "Typed"})

    assert rec["user_name"] == "Typed"
    assert rec["user_email"] == admin.user["email"]


async def test_a_text_column_marked_as_a_user_auto_fills_too(admin: Api, people):
    """AI-built tables store people in text columns — `source: user` opts them in."""
    await admin.ok("PATCH", f"/fields/{people['fields']['owner']['id']}", json={
        "auto_populate": [{"source_column": "email", "target_field_name": "owner_email", "source": "user"}],
    })

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={"owner": admin.user_id})

    assert rec["owner_email"] == admin.user["email"]


async def test_a_user_outside_the_org_does_not_resolve(admin: Api, member: Api, people):
    """Auto-fill must not become a way to read any user's email by id."""
    await _make_user_field(admin, people)

    rec = await admin.ok(
        "POST", f"/tables/{people['id']}/records", 201, json={"user_id": member.user_id},
    )

    assert rec["user_id"] == member.user_id
    assert not rec.get("user_email"), "a non-member's email leaked through auto-fill"


async def test_changing_the_user_refreshes_name_and_email(admin: Api, org, app, people):
    await _make_user_field(admin, people)
    other = await app_user(admin, org, app, "Contributor")
    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    updated = await admin.ok(
        "PATCH", f"/tables/{people['id']}/records/{rec['id']}", json={"user_id": other.user_id},
    )

    assert updated["user_email"] == other.user["email"]
    assert updated["user_name"] == other.user["full_name"]


async def test_name_and_email_tokens_resolve_in_field_defaults(admin: Api, people):
    await admin.ok("PATCH", f"/fields/{people['fields']['owner']['id']}",
                   json={"default_value": "{{ Current_User.Name }}"})
    await admin.ok("PATCH", f"/fields/{people['fields']['owner_email']['id']}",
                   json={"default_value": "{{current_user_email}}"})

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    assert rec["owner"] == admin.user["full_name"]
    assert rec["owner_email"] == admin.user["email"]


async def test_an_unknown_token_in_a_field_default_is_rejected(admin: Api, people):
    r = await admin.patch(f"/fields/{people['fields']['owner']['id']}",
                          json={"default_value": "{{logged_in_user}}"})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "UNKNOWN_TOKEN", r.text
    assert "{{current_user.email}}" in r.json()["error"]["message"], "the error should list valid tokens"


async def test_auto_fill_can_be_cleared(admin: Api, people):
    await _make_user_field(admin, people)
    fid = people["fields"]["user_id"]["id"]

    body = await admin.ok("PATCH", f"/fields/{fid}", json={"auto_populate": None, "default_value": None})

    assert body["auto_populate"] is None
    assert body["default_value"] is None


async def test_auto_fill_must_target_a_real_column(admin: Api, people):
    r = await admin.patch(f"/fields/{people['fields']['user_id']['id']}", json={
        "auto_populate": [{"source_column": "email", "target_field_name": "nope"}],
    })
    assert r.status_code == 422, r.text


async def test_a_field_created_with_a_default_keeps_it(admin: Api, table):
    """create_field used to drop default_value / auto_populate on the floor."""
    f = await _field(admin, table["id"], unique("stage"), default_value="New")
    assert f["default_value"] == "New"

    rec = await admin.ok("POST", f"/tables/{table['id']}/records", 201, json={})
    assert rec[f["name"]] == "New"


# ── Default rules ─────────────────────────────────────────────────────────────


async def _default_rule(admin: Api, app, table_id: str, sets: list[dict], **extra) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/rules", 201, json={
        "name": unique("Default"), "kind": "default", "table_id": table_id,
        "default_set_json": sets, **extra,
    })


async def test_an_unbound_table_rule_fires_on_api_create(admin: Api, app, people):
    """Rules page / AI builder rules have no binding; they used to fire on forms only."""
    await _default_rule(admin, app, people["id"], [{"field": "status", "value": "Open"}])

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    assert rec["status"] == "Open"


async def test_a_rule_default_today_lands_as_a_date(admin: Api, app, people):
    """Rule defaults used to be written after coercion — a string into a date column."""
    await _default_rule(admin, app, people["id"], [{"field": "due", "value": "{{today}}"}])

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    assert str(rec["due"])[:10] == date.today().isoformat()


async def test_a_rule_default_beats_a_field_default(admin: Api, app, people):
    await admin.ok("PATCH", f"/fields/{people['fields']['status']['id']}", json={"default_value": "FromField"})
    await _default_rule(admin, app, people["id"], [{"field": "status", "value": "FromRule"}])

    rec = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})

    assert rec["status"] == "FromRule"


async def test_a_conditional_rule_only_fires_when_it_matches(admin: Api, app, people):
    await _default_rule(
        admin, app, people["id"], [{"field": "status", "value": "Escalated"}],
        condition_json={"all": [{"field": "priority", "operator": "eq", "value": "High"}]},
    )
    tid = people["id"]

    high = await admin.ok("POST", f"/tables/{tid}/records", 201, json={"priority": "High"})
    low = await admin.ok("POST", f"/tables/{tid}/records", 201, json={"priority": "Low"})

    assert high["status"] == "Escalated"
    assert not low.get("status")


async def test_an_update_only_or_disabled_binding_does_not_fire_on_create(admin: Api, app, people):
    tid = people["id"]
    upd = await _default_rule(admin, app, tid, [{"field": "status", "value": "UpdateOnly"}])
    off = await _default_rule(admin, app, tid, [{"field": "priority", "value": "Muted"}])
    bindings = f"/apps/{app['id']}/rule-bindings"
    await admin.ok("POST", bindings, 201, json={
        "rule_id": upd["id"], "scope": "table", "scope_id": tid, "fire_on": "update"})
    await admin.ok("POST", bindings, 201, json={
        "rule_id": off["id"], "scope": "table", "scope_id": tid, "disabled": True})

    rec = await admin.ok("POST", f"/tables/{tid}/records", 201, json={})

    assert not rec.get("status"), "an update-only binding fired on create"
    assert not rec.get("priority"), "a disabled binding fired"


async def test_a_column_name_binding_does_not_leak_to_another_table(admin: Api, app, people):
    other = await admin.ok("POST", f"/apps/{app['id']}/tables", 201,
                           json={"name": unique("other"), "display_name": "Other"})
    await _field(admin, other["id"], "status")
    rule = await admin.ok("POST", f"/apps/{app['id']}/rules", 201, json={
        "name": unique("OtherStatus"), "kind": "default", "table_id": other["id"],
        "default_value_template": "Theirs",
    })
    await admin.ok("POST", f"/apps/{app['id']}/rule-bindings", 201, json={
        "rule_id": rule["id"], "scope": "grid_column", "scope_id": "status"})

    mine = await admin.ok("POST", f"/tables/{people['id']}/records", 201, json={})
    theirs = await admin.ok("POST", f"/tables/{other['id']}/records", 201, json={})

    assert not mine.get("status"), "a rule for another table filled this one"
    assert theirs["status"] == "Theirs"


# ── Forms ─────────────────────────────────────────────────────────────────────


@pytest.fixture
async def people_form(admin: Api, app, people) -> dict:
    form = await admin.ok("POST", f"/apps/{app['id']}/forms", 201,
                          json={"name": unique("People"), "table_id": people["id"]})
    ffs = {}
    for order, name in enumerate(("status", "user_id", "user_name", "user_email")):
        ffs[name] = await admin.ok("POST", f"/forms/{form['id']}/fields", 201, json={
            "field_id": people["fields"][name]["id"], "display_order": order,
            "is_required": name == "user_id",
        })
    return {**form, "ff": ffs}


async def test_a_form_submit_gets_the_user_without_any_browser_prefill(admin: Api, people, people_form):
    """The original bug: forms created records with no user at all."""
    await _make_user_field(admin, people)

    rec = await admin.ok("POST", f"/forms/{people_form['id']}/submit", 201, json={
        "data": {people_form["ff"]["status"]["id"]: "New"},
    })

    assert rec["user_id"] == admin.user_id, "a required, server-defaulted field was not filled"
    assert rec["user_name"] == admin.user["full_name"]
    assert rec["user_email"] == admin.user["email"]
    assert rec["created_by"] == admin.user_id


async def test_a_literal_token_from_the_browser_is_replaced(admin: Api, people, people_form):
    await _make_user_field(admin, people)

    rec = await admin.ok("POST", f"/forms/{people_form['id']}/submit", 201, json={
        "data": {people_form["ff"]["user_id"]["id"]: "{{current_user}}"},
    })

    assert rec["user_id"] == admin.user_id


async def test_the_form_defaults_endpoint_matches_what_the_server_writes(
    admin: Api, app, people, people_form,
):
    await _make_user_field(admin, people)
    await _default_rule(admin, app, people["id"], [{"field": "status", "value": "Open"}])
    url = f"/forms/{people_form['id']}/default-rules"

    legacy = await admin.ok("GET", url)
    detailed = await admin.ok("GET", url, params={"detailed": "true"})

    assert {"field": "status", "value": "Open"} in legacy
    assert all(set(e) == {"field", "value"} for e in legacy), "legacy shape changed"
    sources = {(e["field"], e["source"]) for e in detailed}
    assert ("status", "rule") in sources
    assert ("user_id", "field") in sources


# ── Imports ───────────────────────────────────────────────────────────────────


async def test_bulk_import_applies_defaults_unless_told_not_to(admin: Api, app, people):
    await _make_user_field(admin, people)
    url = f"/tables/{people['id']}/records/bulk"

    filled = await admin.ok("POST", url, 201, json=[{"status": "a"}])
    raw = await admin.ok("POST", url, 201, params={"apply_defaults": "false"}, json=[{"status": "b"}])

    got = await admin.ok("GET", f"/tables/{people['id']}/records/{filled[0]['id']}")
    assert got["user_email"] == admin.user["email"]
    got_raw = await admin.ok("GET", f"/tables/{people['id']}/records/{raw[0]['id']}")
    assert not got_raw.get("user_id")


# ── Rules are app-level; field settings are table-level ──────────────────────


async def test_a_rule_from_another_app_does_not_fire(admin: Api, org, app, people):
    """Tables are shared by every app in the org; rules are not. A default rule
    authored in app B must not touch records written through app A — while
    field-level settings (defaults, auto-fill) apply in both."""
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("Other")})
    await _default_rule(admin, other_app, people["id"], [{"field": "status", "value": "FromOtherApp"}])
    await _make_user_field(admin, people)

    mine = await admin.ok(
        "POST", f"/tables/{people['id']}/records", 201, json={},
        headers={"X-Pike-App-Id": app["id"]},
    )
    theirs = await admin.ok(
        "POST", f"/tables/{people['id']}/records", 201, json={},
        headers={"X-Pike-App-Id": other_app["id"]},
    )

    assert not mine.get("status"), "another app's rule fired here"
    assert theirs["status"] == "FromOtherApp"
    assert mine["user_email"] == theirs["user_email"] == admin.user["email"], (
        "field-level auto-fill should behave the same in every app"
    )


async def test_an_app_only_member_is_shown_and_pickable(admin: Api, org, app):
    """A user who belongs to an app but not the org is still a person in the
    org: their own requests default to them, and the UI must be able to show
    them (profile) and pick them (search) — this used to 404, so a defaulted
    Requested By looked empty."""
    import uuid as _uuid

    from .conftest import _register_and_login

    email = f"apponly_{_uuid.uuid4().hex[:8]}@example.com"
    user = await _register_and_login(admin.client, email, "Member1234!", "App Only")
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    role = next(r for r in roles if r["name"] == "Contributor")
    await admin.ok("POST", f"/apps/{app['id']}/members", 201,
                   json={"user_id": user.user_id, "role_id": role["id"]})

    profile = await admin.ok("GET", f"/orgs/{org['id']}/members/{user.user_id}/profile")
    found = await admin.ok("GET", f"/orgs/{org['id']}/members/search", params={"q": "App Only"})

    assert profile["email"] == email
    assert any(u["id"] == user.user_id for u in found)


# ── Form saves follow the role's record + field permissions ──────────────────


async def _custom_role_user(admin: Api, org, app, people, *, readonly_fields=()) -> Api:
    """A user whose custom role may view + create records in `people`, may only
    VIEW forms (no 'run'), and has `readonly_fields` locked."""
    import uuid as _uuid

    from .conftest import _register_and_login

    role = await admin.ok("POST", f"/apps/{app['id']}/roles", 201, json={"name": unique("QEP")})
    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": [
        {"resource_type": "record", "resource_id": people["id"], "action": "view", "allowed": True},
        {"resource_type": "record", "resource_id": people["id"], "action": "create", "allowed": True},
        {"resource_type": "form", "resource_id": None, "action": "view", "allowed": True},
    ]})
    if readonly_fields:
        await admin.ok("PUT", f"/roles/{role['id']}/field-permissions", json={"permissions": [
            {"field_id": people["fields"][n]["id"], "is_readonly": True} for n in readonly_fields
        ]})
    user = await _register_and_login(admin.client, f"qep_{_uuid.uuid4().hex[:8]}@example.com", "Member1234!", "Qep User")
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201, json={"user_id": user.user_id, "role": "member"})
    await admin.ok("POST", f"/apps/{app['id']}/members", 201, json={"user_id": user.user_id, "role_id": role["id"]})
    return user


async def test_a_role_that_can_create_records_can_save_through_the_form(admin: Api, org, app, people, people_form):
    """No 'run' on the form, but create on its table: the form is just a screen
    for that table, so the save goes through (it used to 403)."""
    await _make_user_field(admin, people)
    qep = await _custom_role_user(admin, org, app, people)

    rec = await qep.ok("POST", f"/forms/{people_form['id']}/submit", 201, json={
        "data": {people_form["ff"]["status"]["id"]: "New"},
    })

    assert rec["user_id"] == qep.user_id
    assert rec["user_email"] == qep.user["email"]


async def test_a_column_locked_for_the_role_is_ignored_in_a_form_save(admin: Api, org, app, people, people_form):
    """Requested By is read-only for QEP: whatever the form sends, the server
    default (the submitter) wins — same as the grid."""
    await _make_user_field(admin, people)
    qep = await _custom_role_user(admin, org, app, people, readonly_fields=("user_id",))

    rec = await qep.ok("POST", f"/forms/{people_form['id']}/submit", 201, json={
        "data": {people_form["ff"]["user_id"]["id"]: admin.user_id},
    })

    assert rec["user_id"] == qep.user_id, "a locked column was written through the form"


async def test_a_role_without_create_still_cannot_save_through_the_form(admin: Api, org, app, people, people_form):
    import uuid as _uuid

    from .conftest import _register_and_login

    role = await admin.ok("POST", f"/apps/{app['id']}/roles", 201, json={"name": unique("ReadOnly")})
    await admin.ok("PUT", f"/roles/{role['id']}/grants", json={"grants": [
        {"resource_type": "record", "resource_id": people["id"], "action": "view", "allowed": True},
        {"resource_type": "record", "resource_id": people["id"], "action": "create", "allowed": False},
    ]})
    user = await _register_and_login(admin.client, f"ro_{_uuid.uuid4().hex[:8]}@example.com", "Member1234!", "RO")
    await admin.ok("POST", f"/orgs/{org['id']}/members", 201, json={"user_id": user.user_id, "role": "member"})
    await admin.ok("POST", f"/apps/{app['id']}/members", 201, json={"user_id": user.user_id, "role_id": role["id"]})

    r = await user.post(f"/forms/{people_form['id']}/submit", json={"data": {people_form["ff"]["status"]["id"]: "x"}})
    assert r.status_code == 403, r.text


async def test_a_readonly_type_override_becomes_the_readonly_flag(admin: Api, people_form):
    """'readonly' isn't a field type — storing it as one broke User / Lookup /
    Relation fields on forms (they drew as plain text boxes)."""
    ff = people_form["ff"]["user_id"]
    body = await admin.ok("PATCH", f"/form-fields/{ff['id']}", json={"field_type_override": "readonly"})
    assert body["is_readonly"] is True
    assert body["field_type_override"] is None
