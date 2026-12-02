"""Module: `app/api/routes/ai.py` — every model-backed assistant in the product.

Sixteen routes: the data chat (query / chat / execute and its history), the
code assistants (Python generation, inline edit, validation SQL), the formula
helper, voice form-fill, and the App Builder's model picker.

What a route suite can honestly assert here, and what it cannot:

* **the model is out of scope** — `resolve_llm` reads the *app's* AI Provider
  integration, not an env var, so an app nobody has configured cannot reach a
  model. That is the state these tests run in deliberately: a suite that called
  Anthropic would be neither hermetic nor free, and the prompt-shaping half of
  each route belongs to its service's own tests. What is verified instead is
  everything that happens *around* the call: the permission gate in front of
  it, the contract when no provider is configured, and the handling of whatever
  comes back;
* **the gate is the test** — these endpoints spend real money on the app's
  account, so "who may call this" is a budget control as much as a security
  one. The gates are deliberately varied (`ai:run`, `workflow:edit`,
  `tool:edit`, `form:run`), and three routes have none at all, which is pinned;
* **two routes need no model and are tested in full** — `validate-formula` is
  pure, and `ai/execute` takes SQL straight from the request body. The latter
  is the sharpest surface in the file: it executes caller-supplied SQL, so its
  refusals are all that stand between a Contributor and the control database.

The builder-model tests are the one place a provider *is* configured, with a
fake key. Nothing there reaches the network: `resolve_llm` only constructs a
client object, and no builder-model code path ever calls it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

# The real constants, not copies of them. Model ids are retired and replaced
# every few months, and a hardcoded list here goes stale silently — it keeps
# asserting a contract the product no longer has.
from app.llm.builder_model import ANTHROPIC_CHOICES
from app.system_tools.builder_tool_seeds import (
    SYSTEM_APP_BUILDER_AGENT_MODEL as BUILDER_DEFAULT,
)

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio

# Any offered model that is not the default, to prove an override is honoured
# and then cleared. Picked from the live list so retiring a model can't leave
# this pointing at something `get_override` silently discards.
AN_OVERRIDE = next(m for m in ANTHROPIC_CHOICES if m != BUILDER_DEFAULT)


@pytest.fixture
def ai_url(app) -> str:
    return f"/apps/{app['id']}/ai"


@pytest.fixture
async def ai_configured(admin: Api, app) -> dict:
    """Wire an Anthropic provider onto the app with a key that is never used.

    `resolve_llm` constructs `anthropic.AsyncAnthropic(api_key=...)` and returns
    it; nothing in the builder-model routes then calls the client. The key is
    therefore a placeholder for "this app has a provider", which is the only
    thing those routes read.
    """
    await admin.ok("PUT", f"/apps/{app['id']}/integrations/anthropic", json={
        "value": "sk-ant-not-a-real-key", "metadata": {"provider": "anthropic"},
    })
    return app


@pytest.fixture
async def foundry_configured(admin: Api, app) -> dict:
    """The same app on Azure AI Foundry, where models are deployment names."""
    await admin.ok("PUT", f"/apps/{app['id']}/integrations/anthropic", json={
        "value": "fake-foundry-key",
        "metadata": {
            "provider": "azure",
            "endpoint": "https://fake.services.ai.azure.com",
            "deployment": "gpt-main",
            "deployment_fast": "gpt-mini",
            "api_version": "2024-10-21",
            "deployments": ["gpt-extra"],
        },
    })
    return app


@pytest.fixture
def seed_ai_chat():
    """Write AI Chat turns straight to the table.

    A turn is only ever produced by a model call, which this suite never makes.
    The rows are written in the shape `process_message` persists them so the
    history, session and flush routes meet realistic data.
    """
    from ..conftest import TestSessionLocal

    async def _seed(
        app_id: str, user_id: str, *, message: str = "how many customers?",
        session_id: str | None = None, seconds_ago: int = 0,
    ) -> str:
        row_id = str(uuid.uuid4())
        async with TestSessionLocal() as session:
            await session.execute(
                text(
                    "INSERT INTO ai_chat_history "
                    "(id, app_id, user_id, user_message, ai_response, session_id, created_at) "
                    "VALUES (:id, :app_id, :user_id, :user_message, "
                    "CAST(:ai_response AS json), :session_id, :created_at)"
                ),
                {
                    "id": row_id, "app_id": app_id, "user_id": user_id,
                    "user_message": message,
                    "ai_response": '{"intent": "text", "response_text": "ok"}',
                    "session_id": session_id,
                    "created_at": datetime.utcnow() - timedelta(seconds=seconds_ago),
                },
            )
            await session.commit()
        return row_id

    return _seed


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── No provider configured ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "route, payload",
    [
        ("/query", {"question": "how many customers?"}),
        ("/chat", {"message": "how many customers?"}),
        ("/generate-python-code", {"prompt": "sum the totals"}),
        ("/generate-validation-sql", {"prompt": "flag blank emails"}),
        ("/generate-formula", {"prompt": "total cost"}),
        ("/validation-sql-chat", {"messages": [{"role": "user", "content": "tighten it"}]}),
        ("/parse-voice-transcript", {"transcript": "name is Ada", "fields": [
            {"field_id": "f1", "label": "Name", "field_type": "text"}]}),
        ("/inline-python", {"prompt": "add a guard", "full_code": "x = 1",
                            "selection_start": 0, "selection_end": 0}),
    ],
)
async def test_every_model_backed_route_refuses_without_a_provider(
    admin: Api, ai_url, route, payload
):
    """One contract, eight routes: `AI_NOT_CONFIGURED` / 503.

    503 rather than 500 is the right shape — the request was fine, the service
    is unavailable until someone configures it — and it is what the frontend
    keys on to show "connect an AI provider" instead of a generic failure.
    """
    r = await admin.post(f"{ai_url}{route}", json=payload)
    assert r.status_code == 503, f"{route} -> {r.status_code}: {r.text[:300]}"
    assert _error(r)["code"] == "AI_NOT_CONFIGURED"


async def test_the_refusal_does_not_leak_provider_internals(admin: Api, ai_url):
    message = _error(await admin.post(f"{ai_url}/query", json={"question": "x"}))["message"]
    assert "api_key" not in message.lower()
    assert "anthropic" not in message.lower(), (
        "the message names the vendor; it is shown to end users who only need "
        f"to be told the app has no AI provider: {message!r}"
    )


# ── Formula validation (no model involved) ────────────────────────────────────

FIELDS = [{"name": "qty", "field_type": "number"}, {"name": "label", "field_type": "text"}]


async def test_a_valid_formula_is_previewed(admin: Api, ai_url):
    """The preview is the point: it runs the expression against a sample row so
    the designer sees a value, not just a green tick."""
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{qty} * 2", "table_fields": FIELDS,
    })
    assert body["valid"] is True
    assert body["error"] is None
    assert body["sample_result"] == 4, "the sample row gives numbers the value 2"


async def test_text_fields_sample_as_text(admin: Api, ai_url):
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": '{label} + "!"', "table_fields": FIELDS,
    })
    assert body["valid"] is True
    assert body["sample_result"] == "Sample!"


async def test_an_unknown_column_is_rejected(admin: Api, ai_url):
    """The commonest authoring mistake, and the one that would otherwise fail
    silently at row-write time on every record."""
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{nonexistent} * 2", "table_fields": FIELDS,
    })
    assert body["valid"] is False
    assert body["error"]
    assert "nonexistent" in body["error"]


async def test_a_syntax_error_is_rejected(admin: Api, ai_url):
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{qty} *", "table_fields": FIELDS,
    })
    assert body["valid"] is False and body["error"]


async def test_an_expression_that_blows_up_on_the_sample_row_is_rejected(admin: Api, ai_url):
    """Syntax and references can both check out and the formula still be wrong.
    Evaluating it once is what catches that, and `valid: false` is the honest
    answer — saving it would break every row in the table.
    """
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{qty} / 0", "table_fields": FIELDS,
    })
    assert body["valid"] is False and body["error"]


async def test_an_unlisted_function_is_rejected(admin: Api, ai_url):
    """The function list is an allow-list; the evaluator is not a Python eval."""
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "__import__('os').system('id')", "table_fields": FIELDS,
    })
    assert body["valid"] is False and body["error"]


async def test_the_expression_is_echoed_back(admin: Api, ai_url):
    """The editor matches the response to the field being edited."""
    body = await admin.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{qty} + 1", "table_fields": FIELDS,
    })
    assert body["expression"] == "{qty} + 1"


async def test_a_viewer_may_validate_a_formula(admin: Api, org, app, ai_url):
    """No gate beyond membership, and rightly so — it spends nothing and
    touches no data."""
    viewer = await app_user(admin, org, app, "Viewer")
    body = await viewer.ok("POST", f"{ai_url}/validate-formula", json={
        "expression": "{qty} * 2", "table_fields": FIELDS,
    })
    assert body["valid"] is True


# ── Executing a confirmed write ───────────────────────────────────────────────


@pytest.fixture
async def record(admin: Api, table_with_fields) -> dict:
    return await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201,
        json={table_with_fields["field_names"]["text"]: "before"},
    )


async def test_a_confirmed_write_is_executed(admin: Api, ai_url, table_with_fields, record):
    """The whole point of the confirm step: the SQL the user approved runs."""
    column = table_with_fields["field_names"]["text"]
    body = await admin.ok("POST", f"{ai_url}/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} "
               f"SET {column} = 'after' WHERE id = '{record['id']}'",
        "action_type": "update",
    })
    assert body["rows_affected"] == 1
    assert body["error"] is None

    fresh = await admin.ok("GET", f"/tables/{table_with_fields['id']}/records/{record['id']}")
    assert fresh[column] == "after"


async def test_a_select_cannot_be_run_as_a_write(admin: Api, ai_url, table_with_fields):
    """Reads go through the query path, which applies row-level security. A
    SELECT smuggled in here would bypass it.
    """
    r = await admin.post(f"{ai_url}/execute", json={
        "sql": f"SELECT * FROM {table_with_fields['physical_table_name']}",
        "action_type": "update",
    })
    assert r.status_code == 422, r.text
    assert _error(r)["code"] == "AI_INVALID_ACTION"


@pytest.mark.parametrize("statement", [
    "DROP TABLE {phys}",
    "TRUNCATE {phys}",
    "ALTER TABLE {phys} ADD COLUMN sneaky text",
    "CREATE TABLE evil (id int)",
])
async def test_ddl_is_rejected(admin: Api, ai_url, table_with_fields, statement):
    """Schema is the designer's to change, through routes that version and
    audit it. A chat turn must not be able to drop a table."""
    r = await admin.post(f"{ai_url}/execute", json={
        "sql": statement.format(phys=table_with_fields["physical_table_name"]),
        "action_type": "delete",
    })
    assert r.status_code == 422, r.text
    assert _error(r)["code"] == "AI_UNSAFE_ACTION"


async def test_the_ddl_filter_is_a_keyword_scan(admin: Api, ai_url, table_with_fields, record):
    """Pinned as observed: the check is `\\b(create|drop|alter|truncate)\\b`
    over the whole statement, so a perfectly safe UPDATE that stores the word
    "drop" as a *value* is refused too.

    That is the right trade — a parser that could tell the two apart is a far
    larger thing to get right than a keyword scan, and the cost of a false
    positive is one rejected chat turn, while the cost of a false negative is a
    dropped table. Asserting it keeps the behaviour deliberate rather than
    accidental, and documents why a user might see a baffling refusal.
    """
    column = table_with_fields["field_names"]["text"]
    r = await admin.post(f"{ai_url}/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} "
               f"SET {column} = 'drop off at reception' WHERE id = '{record['id']}'",
        "action_type": "update",
    })
    assert r.status_code == 422, r.text
    assert _error(r)["code"] == "AI_UNSAFE_ACTION"


async def test_another_orgs_table_is_out_of_scope(admin: Api, ai_url):
    """Physical names are schema-qualified and schemas are per-org, so a
    qualified name from another org is the clearest possible tenant breach."""
    r = await admin.post(f"{ai_url}/execute", json={
        "sql": "UPDATE org_someoneelse_ab12cd.customers SET name = 'x'",
        "action_type": "update",
    })
    assert r.status_code == 403, r.text
    assert _error(r)["code"] == "AI_SCOPE_VIOLATION"


async def test_a_sibling_app_in_the_same_org_is_in_scope(
    admin: Api, org, app, ai_url, table_with_fields, record
):
    """Apps in one org share a schema and may reference each other's tables —
    the guard is an org boundary, not an app boundary. Authorization is still
    per-app and was already checked before this point.
    """
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    column = table_with_fields["field_names"]["text"]

    body = await admin.ok("POST", f"/apps/{sibling['id']}/ai/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} "
               f"SET {column} = 'sibling' WHERE id = '{record['id']}'",
        "action_type": "update",
    })
    assert body["rows_affected"] == 1 and body["error"] is None


async def test_a_failing_statement_is_reported_not_raised(admin: Api, ai_url, table_with_fields):
    """A write the database refuses is a normal outcome of a chat turn — the
    user sees the message and rephrases. A 500 would read as a platform fault.
    """
    body = await admin.ok("POST", f"{ai_url}/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} "
               f"SET no_such_column = 'x' WHERE id = '{uuid.uuid4()}'",
        "action_type": "update",
    })
    assert body["rows_affected"] == 0
    assert body["error"], "a failed statement reported success"


async def test_a_write_that_matches_nothing_affects_nothing(
    admin: Api, ai_url, table_with_fields
):
    column = table_with_fields["field_names"]["text"]
    body = await admin.ok("POST", f"{ai_url}/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} "
               f"SET {column} = 'x' WHERE id = '{uuid.uuid4()}'",
        "action_type": "update",
    })
    assert body["rows_affected"] == 0 and body["error"] is None


@pytest.mark.parametrize("action_type, role", [("insert", "Viewer"), ("delete", "Viewer")])
async def test_the_write_is_gated_on_the_matching_record_permission(
    admin: Api, org, app, ai_url, table_with_fields, action_type, role
):
    """`ai:run` buys a conversation, not a write. Each action type re-checks the
    record permission it corresponds to, so a read-only user cannot talk the
    assistant into writing on their behalf.
    """
    viewer = await app_user(admin, org, app, role)
    r = await viewer.post(f"{ai_url}/execute", json={
        "sql": f"UPDATE {table_with_fields['physical_table_name']} SET x = 1",
        "action_type": action_type,
    })
    assert r.status_code == 403, r.text


async def test_an_unqualified_platform_table_is_out_of_scope(
    admin: Api, org, app, ai_url
):
    """The execute endpoint runs SQL straight from the request body, so its org-scope guard
    is the only thing standing between a Contributor and the control database.
    Regression: the guard matched table names by SHAPE and ignored anything that did not
    look physical, so an unqualified `users` left the referenced set empty and passed
    the check vacuously — resolving, on a session whose search_path is `public`, to the
    platform's own users table.
    """
    contributor = await app_user(admin, org, app, "Contributor")

    # Self-targeted and harmless: the only row touched is this throwaway user's
    # own, so the proof costs nothing even while the hole is open.
    r = await contributor.post(f"{ai_url}/execute", json={
        "sql": f"UPDATE users SET full_name = 'escaped' WHERE id = '{contributor.user_id}'",
        "action_type": "update",
    })

    # The outcome is asserted before the status code deliberately: what makes
    # this a hole is that the row actually changed, not that a 403 was missing.
    after = await contributor.ok("GET", "/users/me")
    assert after["full_name"] != "escaped", (
        "SQL from the request body wrote to the platform's `users` table "
        f"(HTTP {r.status_code}, rows_affected="
        f"{r.json().get('rows_affected') if r.status_code == 200 else 'n/a'})"
    )
    assert r.status_code == 403, r.text
    assert _error(r)["code"] == "AI_SCOPE_VIOLATION"


# ── Chat history ──────────────────────────────────────────────────────────────


async def test_a_fresh_session_has_no_history(admin: Api, ai_url):
    assert await admin.ok("GET", f"{ai_url}/chat-history",
                          params={"session_id": str(uuid.uuid4())}) == []


async def test_history_is_newest_first(admin: Api, app, ai_url, seed_ai_chat):
    """The reverse of the agent chat, and deliberately so — the UI's
    `historyToMessages` flips it back, and this is the shape it was built on."""
    session_id = str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="asked first",
                       session_id=session_id, seconds_ago=60)
    await seed_ai_chat(app["id"], admin.user_id, message="asked second",
                       session_id=session_id, seconds_ago=10)

    entries = await admin.ok("GET", f"{ai_url}/chat-history", params={"session_id": session_id})
    assert [e["user_message"] for e in entries] == ["asked second", "asked first"]


async def test_history_is_scoped_to_one_session(admin: Api, app, ai_url, seed_ai_chat):
    mine, other = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="in session", session_id=mine)
    await seed_ai_chat(app["id"], admin.user_id, message="elsewhere", session_id=other)

    entries = await admin.ok("GET", f"{ai_url}/chat-history", params={"session_id": mine})
    assert [e["user_message"] for e in entries] == ["in session"]


async def test_history_is_private_to_its_author(admin: Api, org, app, ai_url, seed_ai_chat):
    """AI Chat is always per-user — unlike the App Builder's transcript, a
    question about your own data is nobody else's business."""
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="my question", session_id=session_id)

    assert await contributor.ok("GET", f"{ai_url}/chat-history",
                                params={"session_id": session_id}) == []


async def test_history_is_scoped_to_the_app(admin: Api, org, app, ai_url, seed_ai_chat):
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    session_id = str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="app one", session_id=session_id)

    assert await admin.ok("GET", f"/apps/{other_app['id']}/ai/chat-history",
                          params={"session_id": session_id}) == []


async def test_sessions_are_listed_newest_first_with_titles(
    admin: Api, app, ai_url, seed_ai_chat
):
    older, newer = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="older topic",
                       session_id=older, seconds_ago=600)
    await seed_ai_chat(app["id"], admin.user_id, message="newer topic",
                       session_id=newer, seconds_ago=5)

    sessions = (await admin.ok("GET", f"{ai_url}/chat-sessions"))["sessions"]
    by_id = {s["session_id"]: s for s in sessions}
    assert by_id[newer]["title"] == "newer topic"
    assert by_id[older]["message_count"] == 1
    order = [s["session_id"] for s in sessions]
    assert order.index(newer) < order.index(older), f"not newest-first: {order}"


async def test_a_long_question_is_truncated_for_the_title(admin: Api, app, ai_url, seed_ai_chat):
    session_id = str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="q" * 200, session_id=session_id)

    session = next(
        s for s in (await admin.ok("GET", f"{ai_url}/chat-sessions"))["sessions"]
        if s["session_id"] == session_id
    )
    assert len(session["title"]) == 80


async def test_clearing_history_removes_only_that_session(
    admin: Api, app, ai_url, seed_ai_chat
):
    doomed, kept = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="forget", session_id=doomed)
    await seed_ai_chat(app["id"], admin.user_id, message="keep", session_id=kept)

    await admin.ok("DELETE", f"{ai_url}/chat-history", 204, params={"session_id": doomed})

    assert await admin.ok("GET", f"{ai_url}/chat-history", params={"session_id": doomed}) == []
    assert await admin.ok("GET", f"{ai_url}/chat-history", params={"session_id": kept})


async def test_clearing_history_does_not_reach_another_user(
    admin: Api, org, app, ai_url, seed_ai_chat
):
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_ai_chat(app["id"], admin.user_id, message="mine", session_id=session_id)
    await seed_ai_chat(app["id"], contributor.user_id, message="theirs", session_id=session_id)

    await contributor.ok("DELETE", f"{ai_url}/chat-history", 204, params={"session_id": session_id})

    mine = await admin.ok("GET", f"{ai_url}/chat-history", params={"session_id": session_id})
    assert [e["user_message"] for e in mine] == ["mine"]


# ── Legacy build history ──────────────────────────────────────────────────────


async def test_build_history_is_empty_for_a_new_app(admin: Api, ai_url):
    """Nothing writes `ai_build_logs` any more — the route survives to serve
    rows from before the App Builder agent replaced the old builder."""
    assert await admin.ok("GET", f"{ai_url}/build-history") == []


async def test_build_history_needs_membership(member: Api, ai_url):
    r = await member.get(f"{ai_url}/build-history")
    assert r.status_code in (403, 404), r.text


# ── The App Builder's model ───────────────────────────────────────────────────


async def test_the_model_picker_offers_the_anthropic_models(admin: Api, ai_configured, ai_url):
    body = await admin.ok("GET", f"{ai_url}/builder-model")
    assert body["provider"] == "anthropic"
    assert set(ANTHROPIC_CHOICES) <= set(body["choices"])


async def test_with_no_choice_made_the_seeded_model_is_what_gets_sent(
    admin: Api, ai_configured, ai_url
):
    """`current` is resolved through the same `model_for` call the agent loop
    makes, not read off the agent row — so it is the string that will really be
    sent. With no override that is the App Builder's seeded model, and it is in
    the offered list, so the dropdown opens on the value it is showing.
    """
    body = await admin.ok("GET", f"{ai_url}/builder-model")
    assert body["current"] == BUILDER_DEFAULT
    assert body["is_override"] is False
    assert BUILDER_DEFAULT in body["choices"]


async def test_choosing_a_model(admin: Api, ai_configured, ai_url):
    body = await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": AN_OVERRIDE})
    assert body["current"] == AN_OVERRIDE
    assert body["is_override"] is True

    assert (await admin.ok("GET", f"{ai_url}/builder-model"))["current"] == AN_OVERRIDE


async def test_clearing_the_choice_restores_the_default(admin: Api, ai_configured, ai_url):
    await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": AN_OVERRIDE})
    body = await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": None})

    assert body["current"] == BUILDER_DEFAULT
    assert body["is_override"] is False


async def test_a_blank_choice_clears_rather_than_stores(admin: Api, ai_configured, ai_url):
    await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": AN_OVERRIDE})
    body = await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": "   "})
    assert body["is_override"] is False


async def test_an_unoffered_model_is_refused(admin: Api, ai_configured, ai_url):
    """Storing one would mean every build turn 404s at the provider, far from
    the setting that caused it."""
    r = await admin.put(f"{ai_url}/builder-model", json={"model": "gpt-4o"})
    assert r.status_code == 400, r.text
    assert _error(r)["code"] == "INVALID_MODEL"


async def test_the_choice_is_the_apps_not_the_members(
    admin: Api, org, app, ai_configured, ai_url
):
    """It spends the app's AI budget and every builder sees the result, so it
    is app configuration — the same guard as the provider it depends on.

    Regression: setting the App Builder's model once needed only app-config access, so
    any non-portal member could retarget it.
    """
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.put(f"{ai_url}/builder-model", json={"model": AN_OVERRIDE})
    assert r.status_code == 403, (
        f"a Contributor repointed the whole app's App Builder: {r.status_code} {r.text[:200]}"
    )


async def test_on_foundry_the_choices_are_the_configured_deployments(
    admin: Api, foundry_configured, ai_url
):
    """Foundry routes by deployment, not model id, and exposes no API that
    reliably lists a resource's deployments — so the list is what the operator
    declared on the integration."""
    body = await admin.ok("GET", f"{ai_url}/builder-model")
    assert body["provider"] == "azure"
    assert body["choices"][0] == "gpt-main", "the main deployment must read as the default"
    assert set(body["choices"]) >= {"gpt-main", "gpt-mini", "gpt-extra"}
    assert body["current"] == "gpt-main", (
        "with no choice made, the App Builder uses the app's main deployment"
    )


async def test_every_picker_lists_the_foundry_deployments(admin: Api, foundry_configured, ai_url):
    """Agents and workflow steps pick from the same list as the App Builder:
    the configured deployments, with the default and fast ones labelled."""
    body = await admin.ok("GET", f"{ai_url}/models")
    assert body["provider"] == "azure" and body["source"] == "configured"
    assert [c["value"] for c in body["choices"]] == ["gpt-main", "gpt-mini", "gpt-extra"]
    assert body["default"] == "gpt-main" and body["fast_default"] == "gpt-mini"
    labels = {c["value"]: c["label"] for c in body["choices"]}
    assert "default" in labels["gpt-main"] and "fast" in labels["gpt-mini"]


async def test_on_anthropic_the_list_includes_the_defaults(admin: Api, ai_configured, ai_url):
    # The test key can't reach Anthropic's Models API, so this is the fallback list.
    body = await admin.ok("GET", f"{ai_url}/models")
    assert body["provider"] == "anthropic"
    values = [c["value"] for c in body["choices"]]
    assert body["default"] in values and body["fast_default"] in values


async def test_the_model_list_without_a_provider_says_so(admin: Api, ai_url):
    body = await admin.ok("GET", f"{ai_url}/models")
    assert body["provider"] is None and body["choices"] == [] and body["source"] == "unconfigured"


async def test_a_choice_that_is_no_longer_offered_falls_back_silently(
    admin: Api, app, ai_configured, ai_url
):
    """A deployment gets renamed, or a model is retired. Sending the stale
    string would 404 mid-build; treating it as absent degrades to the provider
    default instead, which is the recoverable failure.
    """
    await admin.ok("PUT", f"{ai_url}/builder-model", json={"model": AN_OVERRIDE})

    await admin.ok("PUT", f"/apps/{app['id']}/integrations/anthropic", json={
        "value": "fake-foundry-key",
        "metadata": {"provider": "azure", "endpoint": "https://fake.services.ai.azure.com",
                     "deployment": "gpt-main", "api_version": "2024-10-21"},
    })

    body = await admin.ok("GET", f"{ai_url}/builder-model")
    assert body["is_override"] is False
    assert body["current"] == "gpt-main"


async def test_the_model_picker_needs_a_provider(admin: Api, ai_url):
    """It reports what the provider will be sent, so with no provider there is
    nothing truthful to report."""
    r = await admin.get(f"{ai_url}/builder-model")
    assert r.status_code == 503, r.text
    assert _error(r)["code"] == "AI_NOT_CONFIGURED"


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_viewer_cannot_spend_the_apps_ai_budget(admin: Api, org, app, ai_url):
    """Viewer holds no `ai` grant at all — it is the one built-in role with no
    AI access, because every turn costs the app money."""
    viewer = await app_user(admin, org, app, "Viewer")

    for route, payload in (
        ("/query", {"question": "how many?"}),
        ("/chat", {"message": "how many?"}),
        ("/execute", {"sql": "UPDATE x SET y = 1", "action_type": "update"}),
    ):
        r = await viewer.post(f"{ai_url}{route}", json=payload)
        assert r.status_code == 403, f"{route} -> {r.status_code}: {r.text[:200]}"


async def test_a_contributor_may_chat_but_not_write_code(admin: Api, org, app, ai_url):
    """The code assistants are gated on the permission to edit the thing they
    write — `workflow:edit` for a workflow step, `tool:edit` for a tool — on the
    same reasoning as the tools module: generating code you may then run is
    indistinguishable from authoring it.
    """
    contributor = await app_user(admin, org, app, "Contributor")

    chat = await contributor.post(f"{ai_url}/chat", json={"message": "how many?"})
    assert chat.status_code == 503, "a Contributor should reach the provider"

    for route, payload in (
        ("/generate-python-code", {"prompt": "sum the totals"}),
        ("/inline-python", {"prompt": "add a guard", "full_code": "x = 1",
                            "selection_start": 0, "selection_end": 0}),
        ("/inline-python", {"prompt": "add a guard", "full_code": "x = 1",
                            "selection_start": 0, "selection_end": 0, "context": "tool"}),
    ):
        r = await contributor.post(f"{ai_url}{route}", json=payload)
        assert r.status_code == 403, f"{route} -> {r.status_code}: {r.text[:200]}"


async def test_an_unrecognised_inline_context_falls_back_to_the_stricter_gate(
    admin: Api, org, app, ai_url
):
    """`context` comes from the client, so an unknown value must not skip the
    check. It is coerced to "workflow", which still requires `workflow:edit`.
    """
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.post(f"{ai_url}/inline-python", json={
        "prompt": "x", "full_code": "x = 1", "selection_start": 0, "selection_end": 0,
        "context": "nonsense",
    })
    assert r.status_code == 403, r.text


async def test_voice_fill_is_gated_like_submitting_a_form(admin: Api, org, app, ai_url):
    """It is a step in filling a form, so it rides on `form:run` — a Viewer,
    who cannot submit, cannot dictate either."""
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(f"{ai_url}/parse-voice-transcript", json={
        "transcript": "name is Ada", "fields": [
            {"field_id": "f1", "label": "Name", "field_type": "text"}],
    })
    assert r.status_code == 403, r.text


@pytest.mark.parametrize("route, payload", [
    ("/generate-formula", {"prompt": "total cost"}),
    ("/generate-validation-sql", {"prompt": "flag blank emails"}),
    ("/validation-sql-chat", {"messages": [{"role": "user", "content": "tighten it"}]}),
])
async def test_the_designer_helpers_are_gated(admin: Api, org, app, ai_url, route, payload):
    """Regression: the three designer helpers once checked app membership only, so a Viewer
    with no 'ai' grant could spend model budget.
    """
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(f"{ai_url}{route}", json=payload)
    assert r.status_code == 403, (
        f"{route} let a read-only Viewer through to the provider: {r.status_code}"
    )


async def test_an_outsider_is_refused(member: Api, ai_url):
    for method, route in (
        ("POST", "/query"), ("POST", "/chat"), ("POST", "/execute"),
        ("GET", "/chat-history"), ("GET", "/chat-sessions"), ("GET", "/build-history"),
        ("GET", "/builder-model"),
    ):
        r = await member.request(method, f"{ai_url}{route}", json={
            "question": "x", "message": "x", "sql": "UPDATE x SET y = 1",
            "action_type": "update",
        })
        assert r.status_code in (403, 404), f"{method} {route} -> {r.status_code}"


async def test_anonymous_callers_are_rejected(anon, ai_url):
    for method, route in (
        ("POST", "/query"), ("POST", "/chat"), ("POST", "/execute"),
        ("POST", "/validate-formula"), ("POST", "/generate-formula"),
        ("POST", "/generate-python-code"), ("POST", "/inline-python"),
        ("POST", "/generate-validation-sql"), ("POST", "/validation-sql-chat"),
        ("POST", "/parse-voice-transcript"),
        ("GET", "/chat-history"), ("DELETE", "/chat-history"),
        ("GET", "/chat-sessions"), ("GET", "/build-history"),
        ("GET", "/builder-model"), ("PUT", "/builder-model"),
    ):
        r = await anon(method, f"{ai_url}{route}", json={
            "question": "x", "message": "x", "prompt": "x", "expression": "1",
            "sql": "UPDATE x SET y = 1", "action_type": "update",
            "transcript": "x", "fields": [], "messages": [],
            "full_code": "", "selection_start": 0, "selection_end": 0,
        })
        assert r.status_code in (401, 403), f"{method} {route} -> {r.status_code}"
