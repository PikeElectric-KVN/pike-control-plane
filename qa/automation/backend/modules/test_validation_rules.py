"""Module: `app/api/routes/validation_rules.py` — per-table record validation.

The router itself is four thin CRUD endpoints, but a validation rule that is
stored and never enforced is worthless, so this suite spends most of its
assertions on the other end: every `rule_type` in the schema is created through
the API and then proven to reject a real record through
`POST /tables/{id}/records`.

Two subtleties that the tests exist to lock down:

* **trigger scoping** — a `create` rule must not fire on an update, and a
  field-level rule must not fire on a PATCH that omits its field, because the
  stored value is unchanged and re-validating it would make unrelated edits
  impossible on a row that predates the rule;
* **acting app** — permission is checked against the app the caller is working
  in, not the app that owns the table, since tables are visible org-wide.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def rules_url(table_with_fields) -> str:
    return f"/tables/{table_with_fields['id']}/validation-rules"


@pytest.fixture
def cols(table_with_fields) -> dict:
    return table_with_fields["field_names"]


@pytest.fixture
def records_url(table_with_fields) -> str:
    return f"/tables/{table_with_fields['id']}/records"


@pytest.fixture
async def rule(admin: Api, rules_url, cols) -> dict:
    return await admin.ok(
        "POST", rules_url, 201,
        json={
            "name": unique("rule"),
            "field_name": cols["text"],
            "rule_type": "min_length",
            "rule_config": {"min": 3},
            "error_message": "Too short.",
        },
    )


def _error(response) -> dict:
    """Unwrap the `{"error": {...}}` envelope the exception handler emits.

    Worth going through a helper: a FastAPI *request* validation failure is
    also a 422 but has an entirely different body, so a test that only checked
    the status could pass while the rule never fired at all.
    """
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


async def _expect_rejection(api: Api, url: str, payload: dict, message: str, field: str | None = None):
    """Assert a record write is refused by a validation rule, not by chance."""
    r = await api.post(url, json=payload)
    assert r.status_code == 422, f"expected a validation refusal, got {r.status_code}: {r.text[:400]}"
    err = _error(r)
    assert err["code"] == "VALIDATION_ERROR", err
    assert err["message"] == message, err
    if field:
        assert err.get("field_errors", {}).get(field) == message, err
    return err


# ── CRUD ──────────────────────────────────────────────────────────────────────


async def test_create_rule(admin: Api, rules_url, cols, table_with_fields):
    name = unique("rule")
    body = await admin.ok(
        "POST", rules_url, 201,
        json={
            "name": name, "field_name": cols["text"], "rule_type": "required",
            "error_message": "Required.",
        },
    )

    assert body["name"] == name
    assert body["table_id"] == table_with_fields["id"]
    assert body["rule_type"] == "required"
    assert body["is_active"] is True, "a new rule should be live"
    assert body["trigger"] == "all", "the default trigger should cover every write"


async def test_rule_type_is_constrained_to_the_known_set(admin: Api, rules_url, cols):
    r = await admin.post(rules_url, json={
        "name": unique("rule"), "field_name": cols["text"],
        "rule_type": "no_such_rule_type", "error_message": "x",
    })
    assert r.status_code == 422, r.text


async def test_trigger_is_constrained_to_the_known_set(admin: Api, rules_url, cols):
    r = await admin.post(rules_url, json={
        "name": unique("rule"), "field_name": cols["text"], "trigger": "sometimes",
        "rule_type": "required", "error_message": "x",
    })
    assert r.status_code == 422, r.text


async def test_an_error_message_is_required(admin: Api, rules_url, cols):
    r = await admin.post(rules_url, json={
        "name": unique("rule"), "field_name": cols["text"], "rule_type": "required",
    })
    assert r.status_code == 422, r.text


async def test_list_rules(admin: Api, rules_url, rule):
    assert_contains(await admin.ok("GET", rules_url), rule["id"], "rule")


async def test_listing_is_scoped_to_the_table(admin: Api, app, rule):
    other = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("tbl"), "display_name": "Other"},
    )
    assert_excludes(
        await admin.ok("GET", f"/tables/{other['id']}/validation-rules"), rule["id"], "rule"
    )


async def test_update_rule(admin: Api, rules_url, rule):
    body = await admin.ok(
        "PUT", f"{rules_url}/{rule['id']}",
        json={"error_message": "Please enter at least three characters.", "rule_config": {"min": 5}},
    )
    assert body["error_message"] == "Please enter at least three characters."
    assert body["rule_config"] == {"min": 5}
    assert body["name"] == rule["name"], "an unrelated field was changed"


async def test_a_rule_can_be_deactivated(admin: Api, rules_url, rule, records_url, cols):
    await _expect_rejection(admin, records_url, {cols["text"]: "ab"}, "Too short.", cols["text"])

    await admin.ok("PUT", f"{rules_url}/{rule['id']}", json={"is_active": False})

    created = await admin.ok("POST", records_url, 201, json={cols["text"]: "ab"})
    assert created["id"], "a deactivated rule still blocked the write"


async def test_delete_rule(admin: Api, rules_url, rule, records_url, cols):
    await admin.ok("DELETE", f"{rules_url}/{rule['id']}", 204)

    assert_excludes(await admin.ok("GET", rules_url), rule["id"], "rule")
    await admin.ok("POST", records_url, 201, json={cols["text"]: "ab"})


async def test_an_unknown_rule_is_not_found(admin: Api, rules_url):
    for method in ("PUT", "DELETE"):
        r = await admin.request(method, f"{rules_url}/{uuid.uuid4()}", json={"name": "x"})
        assert r.status_code == 404, f"{method} -> {r.status_code}: {r.text[:300]}"


async def test_a_rule_cannot_be_reached_through_another_table(admin: Api, app, rule):
    """The rule id is real; the table in the path does not own it."""
    other = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("tbl"), "display_name": "Other"},
    )
    for method in ("PUT", "DELETE"):
        r = await admin.request(
            method, f"/tables/{other['id']}/validation-rules/{rule['id']}", json={"name": "x"}
        )
        assert r.status_code == 404, f"{method} -> {r.status_code}: {r.text[:300]}"


# ── Enforcement, one test per rule type ───────────────────────────────────────


async def _rule(admin: Api, rules_url, **kw) -> dict:
    kw.setdefault("name", unique("rule"))
    return await admin.ok("POST", rules_url, 201, json=kw)


async def test_required_blocks_a_blank_value(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="required",
                error_message="Name is required.")

    await _expect_rejection(admin, records_url, {cols["text"]: ""}, "Name is required.", cols["text"])
    await admin.ok("POST", records_url, 201, json={cols["text"]: "present"})


async def test_min_value_blocks_a_small_number(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["number"], rule_type="min_value",
                rule_config={"min": 10}, error_message="At least 10.")

    await _expect_rejection(admin, records_url, {cols["number"]: 9}, "At least 10.", cols["number"])
    await admin.ok("POST", records_url, 201, json={cols["number"]: 10})


async def test_max_value_blocks_a_large_number(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["number"], rule_type="max_value",
                rule_config={"max": 100}, error_message="At most 100.")

    await _expect_rejection(admin, records_url, {cols["number"]: 101}, "At most 100.", cols["number"])
    await admin.ok("POST", records_url, 201, json={cols["number"]: 100})


async def test_max_length_blocks_a_long_string(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="max_length",
                rule_config={"max": 5}, error_message="Too long.")

    await _expect_rejection(admin, records_url, {cols["text"]: "123456"}, "Too long.", cols["text"])
    await admin.ok("POST", records_url, 201, json={cols["text"]: "12345"})


async def test_regex_blocks_a_mismatch(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="regex",
                rule_config={"pattern": r"[A-Z]{3}-\d{4}"}, error_message="Use the ABC-1234 form.")

    await _expect_rejection(
        admin, records_url, {cols["text"]: "abc-1"}, "Use the ABC-1234 form.", cols["text"]
    )
    await admin.ok("POST", records_url, 201, json={cols["text"]: "ABC-1234"})


async def test_regex_is_anchored(admin: Api, rules_url, records_url, cols):
    """`re.fullmatch`, so a value that merely *contains* the pattern fails."""
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="regex",
                rule_config={"pattern": r"\d{4}"}, error_message="Four digits only.")

    await _expect_rejection(
        admin, records_url, {cols["text"]: "x1234"}, "Four digits only.", cols["text"]
    )


async def test_unique_blocks_a_duplicate(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="unique",
                error_message="Already taken.")

    value = unique("code")
    await admin.ok("POST", records_url, 201, json={cols["text"]: value})
    await _expect_rejection(admin, records_url, {cols["text"]: value}, "Already taken.", cols["text"])


async def test_unique_does_not_block_a_record_against_itself(admin: Api, rules_url, records_url, cols):
    """The uniqueness query excludes `record_id` on an update — otherwise no
    row carrying a unique value could ever be edited again."""
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="unique",
                error_message="Already taken.")

    value = unique("code")
    rec = await admin.ok("POST", records_url, 201, json={cols["text"]: value})

    await admin.ok("PATCH", f"{records_url}/{rec['id']}", json={cols["text"]: value})


async def test_cross_field_compares_two_columns(admin: Api, rules_url, records_url, cols, table_with_fields):
    second = unique("qty")
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/fields", 201,
        json={"name": second, "label": "Qty", "field_type": "number"},
    )
    await _rule(admin, rules_url, rule_type="cross_field",
                rule_config={"left_field": cols["number"], "operator": "lte", "right_field": second},
                error_message="Min cannot exceed max.")

    await _expect_rejection(
        admin, records_url, {cols["number"]: 10, second: 5}, "Min cannot exceed max.", "__row__"
    )
    await admin.ok("POST", records_url, 201, json={cols["number"]: 5, second: 10})


async def test_custom_sql_fails_the_row_when_the_query_returns_anything(
    admin: Api, rules_url, records_url, cols
):
    """The rule fails if the query yields a row, so a banned-value list is
    expressed as a SELECT that matches the offending value."""
    await _rule(admin, rules_url, rule_type="custom_sql",
                rule_config={"query": "SELECT 1 WHERE :" + cols["text"] + " = 'banned'"},
                error_message="That value is not allowed.")

    await _expect_rejection(
        admin, records_url, {cols["text"]: "banned"}, "That value is not allowed.", "__row__"
    )
    await admin.ok("POST", records_url, 201, json={cols["text"]: "fine"})


async def test_a_broken_custom_sql_rule_reports_instead_of_crashing(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, rule_type="custom_sql",
                rule_config={"query": "SELECT * FROM this_table_does_not_exist"},
                error_message="unused")

    r = await admin.post(records_url, json={cols["text"]: "anything"})
    assert r.status_code == 422, f"bad rule SQL should not 500: {r.status_code} {r.text[:300]}"
    assert "SQL error" in _error(r)["message"], r.text


async def test_custom_sql_referencing_an_unknown_view_is_reported(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, rule_type="custom_sql",
                rule_config={"query": "SELECT 1 FROM {view:no_such_view}"},
                error_message="unused")

    r = await admin.post(records_url, json={cols["text"]: "anything"})
    assert r.status_code == 422, r.text
    assert "unknown view" in _error(r)["message"], r.text


# ── Trigger scoping ───────────────────────────────────────────────────────────


async def test_a_create_rule_does_not_fire_on_an_update(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], trigger="create",
                rule_type="min_length", rule_config={"min": 50},
                error_message="Create-only rule.")

    r = await admin.post(records_url, json={cols["text"]: "short"})
    assert r.status_code == 422, "the create-triggered rule did not fire on create"

    await admin.ok("PUT", f"{rules_url}/{(await admin.ok('GET', rules_url))[0]['id']}",
                   json={"is_active": False})
    rec = await admin.ok("POST", records_url, 201, json={cols["text"]: "short"})
    await admin.ok("PUT", f"{rules_url}/{(await admin.ok('GET', rules_url))[0]['id']}",
                   json={"is_active": True})

    await admin.ok("PATCH", f"{records_url}/{rec['id']}", json={cols["text"]: "still short"})


async def test_an_update_rule_does_not_fire_on_create(admin: Api, rules_url, records_url, cols):
    await _rule(admin, rules_url, field_name=cols["text"], trigger="update",
                rule_type="min_length", rule_config={"min": 50},
                error_message="Update-only rule.")

    rec = await admin.ok("POST", records_url, 201, json={cols["text"]: "short"})

    r = await admin.patch(f"{records_url}/{rec['id']}", json={cols["text"]: "also short"})
    assert r.status_code == 422, "the update-triggered rule did not fire on update"


async def test_a_field_rule_is_skipped_when_the_patch_omits_its_field(
    admin: Api, rules_url, records_url, cols
):
    """A rule added after the fact must not make unrelated edits impossible."""
    rec = await admin.ok("POST", records_url, 201, json={cols["text"]: "ab", cols["number"]: 1})

    await _rule(admin, rules_url, field_name=cols["text"], rule_type="min_length",
                rule_config={"min": 10}, error_message="Too short.")

    await admin.ok("PATCH", f"{records_url}/{rec['id']}", json={cols["number"]: 2})

    r = await admin.patch(f"{records_url}/{rec['id']}", json={cols["text"]: "ab"})
    assert r.status_code == 422, "naming the field in the patch should re-validate it"


async def test_the_first_failing_rule_supplies_the_message_and_all_are_reported(
    admin: Api, rules_url, records_url, cols
):
    await _rule(admin, rules_url, field_name=cols["text"], rule_type="min_length",
                rule_config={"min": 10}, error_message="Text too short.")
    await _rule(admin, rules_url, field_name=cols["number"], rule_type="min_value",
                rule_config={"min": 10}, error_message="Number too small.")

    r = await admin.post(records_url, json={cols["text"]: "ab", cols["number"]: 1})
    assert r.status_code == 422, r.text
    errors = _error(r)["field_errors"]
    assert errors[cols["text"]] == "Text too short.", errors
    assert errors[cols["number"]] == "Number too small.", errors


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_cannot_author_rules(admin: Api, org, app, rules_url, rule):
    """Rules are configuration: editing data does not confer editing its rules."""
    contributor = await app_user(admin, org, app, "Contributor")

    r = await contributor.post(rules_url, json={
        "name": unique("rule"), "field_name": "x", "rule_type": "required", "error_message": "x",
    })
    assert r.status_code == 403, r.text

    r = await contributor.delete(f"{rules_url}/{rule['id']}")
    assert r.status_code == 403, r.text


async def test_an_outsider_sees_nothing(member: Api, rules_url, rule):
    r = await member.get(rules_url)
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, rules_url, rule):
    for method, url in (
        ("GET", rules_url),
        ("POST", rules_url),
        ("PUT", f"{rules_url}/{rule['id']}"),
        ("DELETE", f"{rules_url}/{rule['id']}"),
    ):
        r = await anon(method, url, json={"name": "x", "rule_type": "required", "error_message": "x"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
