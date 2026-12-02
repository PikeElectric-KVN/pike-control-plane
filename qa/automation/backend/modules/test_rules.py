"""Module: `app/api/routes/rules.py` — the rules engine and its bindings.

A rule is a reusable predicate; a *binding* attaches it to one place (a form
field, a grid column, a workflow step, a whole table). The split is the point:
one "amount must not exceed the approved limit" rule can guard a form, a grid
and a workflow without being written three times.

Four `kind`s share the router and each has its own save-time contract —
`validation` wants a predicate, `default` a value template, `visibility` a
`predicate_json`, `formula` an expression or a linked view — so the create
tests run through all four rather than treating `kind` as a free string.

What else this suite guards:

* **predicates are SELECT-only** — they are evaluated against live data, so the
  save-time keyword screen is a security control, not a nicety;
* **bindings cannot cross apps** — the binding routes take an app in the path
  and a rule id in the body, which is exactly the shape that leaks tenants if
  the two are never compared;
* **`/violators` is the dry run** — it finds rows that *already* break a rule
  before you bind it and start blocking saves on data that predates it.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def rules_url(app) -> str:
    return f"/apps/{app['id']}/rules"


@pytest.fixture
def bindings_url(app) -> str:
    return f"/apps/{app['id']}/rule-bindings"


@pytest.fixture
def cols(table_with_fields) -> dict:
    return table_with_fields["field_names"]


@pytest.fixture
async def rule(admin: Api, rules_url, table_with_fields, cols) -> dict:
    """A validation rule: the number column must not exceed 100."""
    return await admin.ok("POST", rules_url, 201, json={
        "name": unique("Cap"),
        "description": "amount must stay under the cap",
        "kind": "validation",
        "severity": "error",
        "table_id": table_with_fields["id"],
        "structured_predicate_json": {
            "all": [{"field_id": cols["number"], "operator": "gt", "value": 100}]
        },
        "error_message_template": "Amount is over the cap.",
    })


@pytest.fixture
async def binding(admin: Api, bindings_url, rule, table_with_fields) -> dict:
    return await admin.ok("POST", bindings_url, 201, json={
        "rule_id": rule["id"], "scope": "table", "scope_id": table_with_fields["id"],
    })


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── Creating rules, one kind at a time ────────────────────────────────────────


async def test_create_a_validation_rule(admin: Api, rules_url, app, rule):
    assert rule["app_id"] == app["id"]
    assert rule["kind"] == "validation"
    assert rule["severity"] == "error"
    assert rule["binding_count"] == 0, "a brand-new rule reports bindings"


async def test_create_a_default_rule(admin: Api, rules_url, table_with_fields, cols):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Stamp"), "kind": "default",
        "default_value_template": "{{today}}",
        "default_set_json": [{"field": cols["date"], "value": "{{today}}"}],
        "table_id": table_with_fields["id"],
    })
    assert body["kind"] == "default"
    assert body["default_value_template"] == "{{today}}"


async def test_an_empty_default_rule_is_saved_as_a_draft(admin: Api, rules_url):
    """The Rules page creates the rule first and fills it in the editor; an
    empty default rule writes nothing until it has a value."""
    body = await admin.ok("POST", rules_url, 201, json={"name": unique("Bare"), "kind": "default"})
    assert body["default_value_template"] is None


async def test_a_set_only_default_rule_is_accepted(admin: Api, rules_url, table_with_fields, cols):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Owner"), "kind": "default",
        "default_set_json": [{"field": cols["text"], "value": "{{current_user.email}}"}],
        "table_id": table_with_fields["id"],
    })
    assert body["default_set_json"][0]["value"] == "{{current_user.email}}"


async def test_a_default_rule_with_an_unknown_token_is_rejected(admin: Api, rules_url):
    r = await admin.post(rules_url, json={
        "name": unique("Bad"), "kind": "default", "default_value_template": "{{logged_in_person}}",
    })
    assert r.status_code == 422, r.text
    err = _error(r)
    assert err["code"] == "UNKNOWN_TOKEN", r.text
    assert "{{current_user}}" in err["message"], "the error should list the valid tokens"


async def test_a_default_rule_naming_a_missing_column_is_rejected(admin: Api, rules_url, table_with_fields):
    r = await admin.post(rules_url, json={
        "name": unique("Ghost"), "kind": "default",
        "default_set_json": [{"field": "no_such_column", "value": "x"}],
        "table_id": table_with_fields["id"],
    })
    assert r.status_code == 422, r.text
    assert "no_such_column" in _error(r)["message"], r.text


async def test_create_a_visibility_rule(admin: Api, rules_url, cols):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("ShowIf"), "kind": "visibility",
        "predicate_json": {"field_id": cols["bool"], "operator": "eq", "value": "true"},
    })
    assert body["kind"] == "visibility"
    assert body["predicate_json"]["operator"] == "eq"


async def test_a_visibility_rule_needs_an_operator(admin: Api, rules_url):
    r = await admin.post(rules_url, json={
        "name": unique("ShowIf"), "kind": "visibility", "predicate_json": {"field_id": "x"},
    })
    assert r.status_code == 422, r.text
    assert "predicate_json" in _error(r)["message"], r.text


async def test_create_a_formula_rule(admin: Api, rules_url, table_with_fields, cols):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Total"), "kind": "formula",
        "formula_expression": f"{{{cols['number']}}} * 2",
        "table_id": table_with_fields["id"],
    })
    assert body["kind"] == "formula"


async def test_a_formula_rule_needs_a_source(admin: Api, rules_url):
    """Expression, per-field set, or a linked view — one of the three."""
    r = await admin.post(rules_url, json={"name": unique("Empty"), "kind": "formula"})
    assert r.status_code == 422, r.text
    assert "formula_expression" in _error(r)["message"], r.text


async def test_an_unknown_kind_is_rejected(admin: Api, rules_url):
    r = await admin.post(rules_url, json={"name": unique("Odd"), "kind": "telepathy"})
    assert r.status_code == 422, r.text
    assert "Invalid rule kind" in _error(r)["message"], r.text


async def test_an_unknown_severity_is_rejected(admin: Api, rules_url):
    r = await admin.post(rules_url, json={"name": unique("Odd"), "severity": "catastrophic"})
    assert r.status_code == 422, r.text
    assert "Invalid severity" in _error(r)["message"], r.text


async def test_rule_names_are_unique_within_an_app(admin: Api, rules_url, rule):
    r = await admin.post(rules_url, json={"name": rule["name"]})
    assert r.status_code == 422, r.text
    assert "already exists" in _error(r)["message"], r.text


async def test_the_same_rule_name_may_be_used_in_another_app(admin: Api, org, rule):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    body = await admin.ok("POST", f"/apps/{other['id']}/rules", 201, json={"name": rule["name"]})
    assert body["name"] == rule["name"]


async def test_the_rule_name_is_trimmed(admin: Api, rules_url):
    name = unique("Padded")
    body = await admin.ok("POST", rules_url, 201, json={"name": f"  {name}  "})
    assert body["name"] == name


# ── Predicate SQL is SELECT-only ──────────────────────────────────────────────


@pytest.mark.parametrize("statement", [
    "SELECT 1; DROP TABLE users",
    "UPDATE users SET is_active = false",
    "DELETE FROM records",
    "DROP TABLE records",
    "CREATE TABLE evil (id int)",
    "TRUNCATE records",
    "GRANT ALL ON records TO public",
])
async def test_a_predicate_may_not_mutate(admin: Api, rules_url, statement):
    """The predicate runs against live data, so the screen is a control."""
    r = await admin.post(rules_url, json={"name": unique("Evil"), "predicate_sql": statement})
    assert r.status_code == 422, f"{statement!r} was accepted: {r.text[:300]}"


async def test_a_comment_mentioning_a_keyword_is_not_a_false_positive(admin: Api, rules_url):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Commented"),
        "predicate_sql": "SELECT 1 WHERE false -- we do not delete anything here",
    })
    assert body["id"]


async def test_a_single_trailing_semicolon_is_allowed(admin: Api, rules_url):
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Trailing"), "predicate_sql": "SELECT 1 WHERE false;",
    })
    assert body["id"]


async def test_a_default_kind_rule_skips_predicate_screening(admin: Api, rules_url):
    """Defaults never run SQL, so the predicate field is not screened.

    Documented rather than judged: the column is unused on this kind, but a
    future change that starts executing it would need this test rewritten,
    which is the point of pinning it.
    """
    body = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Odd"), "kind": "default", "default_value_template": "x",
        "predicate_sql": "DELETE FROM records",
    })
    assert body["kind"] == "default"


# ── Read, update, delete ──────────────────────────────────────────────────────


async def test_list_rules(admin: Api, rules_url, rule):
    assert_contains(await admin.ok("GET", rules_url), rule["id"], "rule")


async def test_listing_is_scoped_to_the_app(admin: Api, org, rule):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(await admin.ok("GET", f"/apps/{other['id']}/rules"), rule["id"], "rule")


async def test_get_rule(admin: Api, rule):
    body = await admin.ok("GET", f"/rules/{rule['id']}")
    assert body["id"] == rule["id"]
    assert body["error_message_template"] == "Amount is over the cap."


async def test_the_binding_count_tracks_bindings(admin: Api, rule, binding):
    body = await admin.ok("GET", f"/rules/{rule['id']}")
    assert body["binding_count"] == 1

    await admin.ok("DELETE", f"/rule-bindings/{binding['id']}", 204)
    body = await admin.ok("GET", f"/rules/{rule['id']}")
    assert body["binding_count"] == 0


async def test_update_rule(admin: Api, rule):
    renamed = unique("Renamed")
    body = await admin.ok("PUT", f"/rules/{rule['id']}", json={
        "name": renamed, "severity": "warning", "description": "softened",
    })
    assert body["name"] == renamed
    assert body["severity"] == "warning"
    assert body["structured_predicate_json"] == rule["structured_predicate_json"], (
        "an unrelated edit dropped the predicate"
    )


async def test_an_update_cannot_smuggle_in_a_mutating_predicate(admin: Api, rule):
    r = await admin.put(f"/rules/{rule['id']}", json={"predicate_sql": "DROP TABLE records"})
    assert r.status_code == 422, r.text


async def test_an_update_cannot_set_an_unknown_severity(admin: Api, rule):
    r = await admin.put(f"/rules/{rule['id']}", json={"severity": "nuclear"})
    assert r.status_code == 422, r.text


async def test_delete_rule(admin: Api, rules_url, rule):
    await admin.ok("DELETE", f"/rules/{rule['id']}", 204)
    assert_excludes(await admin.ok("GET", rules_url), rule["id"], "rule")
    assert (await admin.get(f"/rules/{rule['id']}")).status_code == 404


async def test_deleting_a_rule_takes_its_bindings_with_it(admin: Api, rule, binding, bindings_url, table_with_fields):
    await admin.ok("DELETE", f"/rules/{rule['id']}", 204)

    listed = await admin.ok("GET", bindings_url, params={
        "scope": "table", "scope_id": table_with_fields["id"]},
    )
    assert_excludes(listed, binding["id"], "binding")


async def test_an_unknown_rule_is_not_found(admin: Api):
    missing = uuid.uuid4()
    for method, url in (
        ("GET", f"/rules/{missing}"),
        ("PUT", f"/rules/{missing}"),
        ("DELETE", f"/rules/{missing}"),
        ("GET", f"/rules/{missing}/bindings"),
        ("POST", f"/rules/{missing}/preview"),
    ):
        r = await admin.request(method, url, json={})
        assert r.status_code == 404, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


# ── Preview ───────────────────────────────────────────────────────────────────


async def test_preview_against_an_inline_record_that_fails(admin: Api, rule, cols):
    """A structured predicate describes the *bad* state: true means fail."""
    body = await admin.ok("POST", f"/rules/{rule['id']}/preview", json={
        "record": {cols["number"]: 150},
    })
    assert body["fails"] is True
    assert body["rendered_message"] == "Amount is over the cap."


async def test_preview_against_an_inline_record_that_passes(admin: Api, rule, cols):
    body = await admin.ok("POST", f"/rules/{rule['id']}/preview", json={
        "record": {cols["number"]: 50},
    })
    assert body["fails"] is False


async def test_preview_against_a_stored_record(admin: Api, rule, table_with_fields, cols):
    """Preferred over an inline record: the row is loaded server-side, so the
    caller cannot preview a rule against values the row does not hold."""
    rec = await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["number"]: 500},
    )
    body = await admin.ok("POST", f"/rules/{rule['id']}/preview", json={"record_id": rec["id"]})
    assert body["fails"] is True


async def test_a_predicate_override_needs_edit_rights(admin: Api, org, app, rule):
    """Previewing the saved rule is reading it; previewing SQL from the request
    body is authoring, and a Viewer used to be able to run any SQL that way."""
    viewer = await app_user(admin, org, app, "Viewer")
    assert (await viewer.post(f"/rules/{rule['id']}/preview", json={"record": {}})).status_code == 200
    r = await viewer.post(f"/rules/{rule['id']}/preview", json={"predicate_sql": "SELECT 1"})
    assert r.status_code == 403, r.text


async def test_a_predicate_override_is_validated_like_a_saved_one(
    admin: Api, rule, table_with_fields, cols,
):
    """The override skipped the SELECT-only check the save path runs, so a
    preview could execute — and the request commit — a DELETE."""
    await admin.ok("POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["number"]: 1})
    r = await admin.post(f"/rules/{rule['id']}/preview", json={
        "predicate_sql": f"DELETE FROM {{{table_with_fields['name']}}}",
    })
    assert r.status_code == 422, r.text
    rows = await admin.ok("GET", f"/tables/{table_with_fields['id']}/records")
    assert rows["total"] == 1


async def test_preview_explains_an_empty_rule(admin: Api, rules_url):
    """A rule with neither predicate form should say so rather than pass."""
    bare = await admin.ok("POST", rules_url, 201, json={"name": unique("Bare")})
    body = await admin.ok("POST", f"/rules/{bare['id']}/preview", json={"record": {}})

    assert body["fails"] is False
    assert body["debug"] and "No predicate" in body["debug"]["reason"], body


async def test_preview_can_override_the_predicate_before_saving(admin: Api, rule, cols):
    """The rule editor's "test before save" path."""
    body = await admin.ok("POST", f"/rules/{rule['id']}/preview", json={
        "record": {cols["number"]: 5},
        "structured_predicate_json": {
            "all": [{"field_id": cols["number"], "operator": "lt", "value": 10}]
        },
    })
    assert body["fails"] is True, "the override was ignored in favour of the saved predicate"

    unchanged = await admin.ok("GET", f"/rules/{rule['id']}")
    assert unchanged["structured_predicate_json"] == rule["structured_predicate_json"], (
        "previewing an override persisted it"
    )


async def test_a_non_numeric_value_does_not_match_a_numeric_comparison(admin: Api, rule, cols):
    """SQL three-valued logic: an uncomparable value is unknown, not a match."""
    body = await admin.ok("POST", f"/rules/{rule['id']}/preview", json={
        "record": {cols["number"]: None},
    })
    assert body["fails"] is False


# ── Bindings ──────────────────────────────────────────────────────────────────


async def test_create_a_binding(admin: Api, bindings_url, rule, table_with_fields):
    body = await admin.ok("POST", bindings_url, 201, json={
        "rule_id": rule["id"], "scope": "table", "scope_id": table_with_fields["id"],
        "sort_order": 3,
    })
    assert body["rule_id"] == rule["id"]
    assert body["rule_name"] == rule["name"], "the binding did not resolve its rule"
    assert body["rule_severity"] == "error"
    assert body["scope"] == "table"
    assert body["sort_order"] == 3
    assert body["fire_on"] == "always"
    assert body["disabled"] is False


@pytest.mark.parametrize("scope", ["form_field", "grid_column", "workflow_step", "table"])
async def test_every_documented_scope_is_accepted(admin: Api, bindings_url, rule, scope):
    body = await admin.ok("POST", bindings_url, 201, json={
        "rule_id": rule["id"], "scope": scope, "scope_id": str(uuid.uuid4()),
    })
    assert body["scope"] == scope


async def test_an_unknown_scope_is_rejected(admin: Api, bindings_url, rule):
    r = await admin.post(bindings_url, json={
        "rule_id": rule["id"], "scope": "telepathy", "scope_id": "x",
    })
    assert r.status_code == 422, r.text
    assert "Invalid scope" in _error(r)["message"], r.text


async def test_a_rule_cannot_be_bound_from_another_app(admin: Api, org, rule, table_with_fields):
    """The app is in the path and the rule in the body — they must agree."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    r = await admin.post(f"/apps/{other['id']}/rule-bindings", json={
        "rule_id": rule["id"], "scope": "table", "scope_id": table_with_fields["id"],
    })
    assert r.status_code == 403, r.text
    assert "does not belong" in _error(r)["message"], r.text


async def test_binding_an_unknown_rule_is_refused(admin: Api, bindings_url):
    r = await admin.post(bindings_url, json={
        "rule_id": str(uuid.uuid4()), "scope": "table", "scope_id": "x",
    })
    assert r.status_code in (403, 404), r.text


async def test_list_bindings_for_a_scope(admin: Api, bindings_url, binding, table_with_fields):
    listed = await admin.ok("GET", bindings_url, params={
        "scope": "table", "scope_id": table_with_fields["id"]},
    )
    assert_contains(listed, binding["id"], "binding")


async def test_listing_a_different_scope_finds_nothing(admin: Api, bindings_url, binding):
    listed = await admin.ok("GET", bindings_url, params={
        "scope": "table", "scope_id": str(uuid.uuid4())},
    )
    assert_excludes(listed, binding["id"], "binding")


async def test_list_bindings_for_a_rule_resolves_a_human_label(
    admin: Api, rule, binding, table_with_fields
):
    """The builder's Rules panel shows where a rule is attached, by name."""
    listed = await admin.ok("GET", f"/rules/{rule['id']}/bindings")
    found = next(b for b in listed if b["id"] == binding["id"])

    assert found["scope_label"] == table_with_fields["display_name"]
    assert found["resource_id"] == table_with_fields["id"]
    assert found["rule_name"] == rule["name"]


async def test_a_grid_column_binding_labels_itself_with_the_column(
    admin: Api, bindings_url, rule, cols
):
    await admin.ok("POST", bindings_url, 201, json={
        "rule_id": rule["id"], "scope": "grid_column", "scope_id": cols["number"],
    })
    listed = await admin.ok("GET", f"/rules/{rule['id']}/bindings")
    found = next(b for b in listed if b["scope"] == "grid_column")
    assert found["scope_label"] == cols["number"]


async def test_bindings_for_a_rule_come_back_in_sort_order(admin: Api, bindings_url, rule):
    for order in (2, 0, 1):
        await admin.ok("POST", bindings_url, 201, json={
            "rule_id": rule["id"], "scope": "table", "scope_id": f"scope-{order}",
            "sort_order": order,
        })
    listed = await admin.ok("GET", f"/rules/{rule['id']}/bindings")
    orders = [b["sort_order"] for b in listed]
    assert orders == sorted(orders), f"bindings are not sort-ordered: {orders}"


async def test_a_binding_can_be_muted_without_detaching_it(admin: Api, rule, binding):
    body = await admin.ok("PATCH", f"/rule-bindings/{binding['id']}", json={"disabled": True})
    assert body["disabled"] is True

    assert (await admin.ok("GET", f"/rules/{rule['id']}"))["binding_count"] == 1, (
        "muting a binding detached it"
    )


@pytest.mark.parametrize("fire_on", ["create", "update", "delete", "always"])
async def test_a_binding_can_be_scoped_to_a_lifecycle_event(admin: Api, binding, fire_on):
    body = await admin.ok("PATCH", f"/rule-bindings/{binding['id']}", json={"fire_on": fire_on})
    assert body["fire_on"] == fire_on


async def test_an_unknown_fire_on_is_rejected(admin: Api, binding):
    r = await admin.patch(f"/rule-bindings/{binding['id']}", json={"fire_on": "whenever"})
    assert r.status_code == 422, r.text


async def test_binding_params_and_sort_order_can_be_edited(admin: Api, binding):
    body = await admin.ok("PATCH", f"/rule-bindings/{binding['id']}", json={
        "params": {"limit": 250}, "sort_order": 9, "only_on_change": True,
    })
    assert body["params"] == {"limit": 250}
    assert body["sort_order"] == 9
    assert body["only_on_change"] is True


async def test_delete_a_binding(admin: Api, rule, binding, bindings_url, table_with_fields):
    await admin.ok("DELETE", f"/rule-bindings/{binding['id']}", 204)

    listed = await admin.ok("GET", bindings_url, params={
        "scope": "table", "scope_id": table_with_fields["id"]},
    )
    assert_excludes(listed, binding["id"], "binding")

    assert (await admin.ok("GET", f"/rules/{rule['id']}"))["binding_count"] == 0


async def test_an_unknown_binding_is_not_found(admin: Api):
    missing = uuid.uuid4()
    for method in ("PATCH", "DELETE"):
        r = await admin.request(method, f"/rule-bindings/{missing}", json={"disabled": True})
        assert r.status_code == 404, f"{method} -> {r.status_code}: {r.text[:300]}"


# ── Violators: the dry run ────────────────────────────────────────────────────


async def test_violators_finds_rows_that_already_break_the_rule(
    admin: Api, rule, table_with_fields, cols
):
    records_url = f"/tables/{table_with_fields['id']}/records"
    for amount in (10, 500, 20, 900):
        await admin.ok("POST", records_url, 201, json={cols["number"]: amount})

    body = await admin.ok("POST", f"/rules/{rule['id']}/violators", json={})

    assert body["table_id"] == table_with_fields["id"]
    assert body["scanned"] == 4
    assert body["violator_count"] == 2, f"expected the two over-cap rows: {body}"
    assert len(body["sampled"]) == 2
    assert body["capped"] is False


async def test_violators_can_be_capped(admin: Api, rule, table_with_fields, cols):
    records_url = f"/tables/{table_with_fields['id']}/records"
    for amount in (500, 600, 700):
        await admin.ok("POST", records_url, 201, json={cols["number"]: amount})

    body = await admin.ok("POST", f"/rules/{rule['id']}/violators", json={"limit": 2})
    assert body["scanned"] == 2
    assert body["capped"] is True, "the scan hit the limit but did not say so"


async def test_violators_reports_nothing_on_clean_data(admin: Api, rule, table_with_fields, cols):
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["number"]: 1},
    )
    body = await admin.ok("POST", f"/rules/{rule['id']}/violators", json={})
    assert body["violator_count"] == 0
    assert body["sampled"] == []


async def test_violators_can_target_a_table_by_name(admin: Api, rule, table_with_fields, cols):
    await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201, json={cols["number"]: 999},
    )
    body = await admin.ok(
        "POST", f"/rules/{rule['id']}/violators", json={"table_name": table_with_fields["name"]},
    )
    assert body["table_id"] == table_with_fields["id"]
    assert body["violator_count"] == 1


async def test_violators_refuses_a_non_validation_rule(admin: Api, rules_url, table_with_fields):
    non_validation = await admin.ok("POST", rules_url, 201, json={
        "name": unique("Stamp"), "kind": "default", "default_value_template": "{{today}}",
        "table_id": table_with_fields["id"],
    })
    r = await admin.post(f"/rules/{non_validation['id']}/violators", json={})
    assert r.status_code == 422, r.text
    assert "validation-kind" in _error(r)["message"], r.text


async def test_violators_reports_an_unresolvable_table(admin: Api, rules_url):
    """A rule with no `table_id` and no `table_name` in the body."""
    unscoped = await admin.ok("POST", rules_url, 201, json={"name": unique("Floating")})
    r = await admin.post(f"/rules/{unscoped['id']}/violators", json={})
    assert r.status_code == 422, r.text
    assert "Cannot resolve a table" in _error(r)["message"], r.text


# ── Form-facing projections ───────────────────────────────────────────────────


@pytest.fixture
async def form(admin: Api, app, table_with_fields) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/forms", 201, json={
        "name": unique("Form"), "table_id": table_with_fields["id"],
    })


async def test_form_visibility_rules_are_grouped_by_field(
    admin: Api, bindings_url, rules_url, form, table_with_fields, cols
):
    fields = await admin.ok("GET", f"/tables/{table_with_fields['id']}/fields")
    target = next(f for f in fields["items"] if f["name"] == cols["text"])
    form_field = await admin.ok("POST", f"/forms/{form['id']}/fields", (200, 201), json={
        "field_id": target["id"], "label": "Text", "sort_order": 0,
    })

    rule = await admin.ok("POST", rules_url, 201, json={
        "name": unique("ShowIf"), "kind": "visibility",
        "predicate_json": {"field_id": cols["bool"], "operator": "eq", "value": "true"},
    })
    await admin.ok("POST", bindings_url, 201, json={
        "rule_id": rule["id"], "scope": "form_field", "scope_id": form_field["id"],
    })

    body = await admin.ok("GET", f"/forms/{form['id']}/visibility-rules")
    assert form_field["id"] in body, body
    assert body[form_field["id"]][0]["predicate_json"]["operator"] == "eq"


async def test_a_form_with_no_rules_returns_an_empty_map(admin: Api, form):
    assert await admin.ok("GET", f"/forms/{form['id']}/visibility-rules") == {}


async def test_form_default_rules_are_flattened(admin: Api, rules_url, form, table_with_fields, cols):
    await admin.ok("POST", rules_url, 201, json={
        "name": unique("Stamp"), "kind": "default", "default_value_template": "{{today}}",
        "default_set_json": [{"field": cols["date"], "value": "{{today}}"}],
        "table_id": table_with_fields["id"],
    })

    entries = await admin.ok("GET", f"/forms/{form['id']}/default-rules")
    assert {"field": cols["date"], "value": "{{today}}"} in entries, entries


async def test_only_default_kind_rules_reach_the_defaults_endpoint(
    admin: Api, form, rule, table_with_fields
):
    """The validation fixture rule is scoped to the same table and must not
    be mistaken for a default."""
    assert await admin.ok("GET", f"/forms/{form['id']}/default-rules") == []


async def test_the_form_projections_reject_an_unknown_form(admin: Api):
    missing = uuid.uuid4()
    for url in (f"/forms/{missing}/visibility-rules", f"/forms/{missing}/default-rules"):
        r = await admin.get(url)
        assert r.status_code == 404, f"{url} -> {r.status_code}: {r.text[:300]}"


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_cannot_author_rules(admin: Api, org, app, rules_url, rule):
    contributor = await app_user(admin, org, app, "Contributor")

    r = await contributor.post(rules_url, json={"name": unique("Sneak")})
    assert r.status_code == 403, r.text

    r = await contributor.put(f"/rules/{rule['id']}", json={"severity": "info"})
    assert r.status_code == 403, r.text

    r = await contributor.delete(f"/rules/{rule['id']}")
    assert r.status_code == 403, r.text


async def test_a_contributor_cannot_bind_rules(admin: Api, org, app, bindings_url, rule, binding):
    contributor = await app_user(admin, org, app, "Contributor")

    r = await contributor.post(bindings_url, json={
        "rule_id": rule["id"], "scope": "table", "scope_id": "x",
    })
    assert r.status_code == 403, r.text

    r = await contributor.delete(f"/rule-bindings/{binding['id']}")
    assert r.status_code == 403, r.text


async def test_an_outsider_sees_nothing(member: Api, rules_url, bindings_url, rule):
    for method, url in (
        ("GET", rules_url),
        ("GET", f"/rules/{rule['id']}"),
        ("GET", f"/rules/{rule['id']}/bindings"),
        ("POST", f"/rules/{rule['id']}/preview"),
        ("POST", f"/rules/{rule['id']}/violators"),
    ):
        r = await member.request(method, url, json={})
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_anonymous_callers_are_rejected(anon, rules_url, rule, binding):
    for method, url in (
        ("GET", rules_url),
        ("POST", rules_url),
        ("GET", f"/rules/{rule['id']}"),
        ("PUT", f"/rules/{rule['id']}"),
        ("DELETE", f"/rules/{rule['id']}"),
        ("POST", f"/rules/{rule['id']}/preview"),
        ("PATCH", f"/rule-bindings/{binding['id']}"),
        ("DELETE", f"/rule-bindings/{binding['id']}"),
    ):
        r = await anon(method, url, json={"name": "x"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
