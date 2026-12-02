"""Module: `app/api/routes/tools.py` — agent tools and their test harness.

A tool is a named block of Python an agent may call. The trust model is
explicit in `tool_executor`: there is no sandbox, so tool code runs with
service-user privilege. Everything interesting here follows from that:

* **authoring and running are the same privilege** — `POST /tools/{id}/test`
  requires `tool:edit`, not `tool:view`, because being able to run arbitrary
  code is indistinguishable from being able to write it;
* **system tools are platform property** — `app_id IS NULL, is_system = true`
  rows are readable from every app (an agent in any tenant may attach one) but
  cannot be edited, deleted, or test-run through this API;
* **a test either runs here or is handed to a runtime** — with no `runtime_id`
  the code executes in-process and answers synchronously; with one it becomes a
  queued job the caller polls.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def tools_url(app) -> str:
    return f"/apps/{app['id']}/tools"


@pytest.fixture
async def tool(admin: Api, tools_url) -> dict:
    return await admin.ok("POST", tools_url, 201, json={
        "name": unique("greet"),
        "description": "says hello",
        "code": "result = {'greeting': f\"hello {input['who']}\"}",
        "input_schema": {"type": "object", "properties": {"who": {"type": "string"}}},
    })


@pytest.fixture
async def system_tool(admin: Api, tools_url, seeded_system_tools) -> dict:
    """One of the platform tools, read back through the API as a caller sees it."""
    listed = await admin.ok("GET", tools_url, params={"limit": 500})
    system = [t for t in listed["items"] if t["is_system"]]
    assert system, "the system tool seeds did not land"
    return system[0]


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── Authoring ─────────────────────────────────────────────────────────────────


async def test_create_tool(admin: Api, tool, app):
    assert tool["app_id"] == app["id"]
    assert tool["description"] == "says hello"
    assert tool["is_system"] is False
    assert tool["input_schema"]["properties"]["who"]["type"] == "string"


async def test_a_tool_may_start_empty(admin: Api, tools_url):
    """The designer creates the row first and fills in the body afterwards."""
    body = await admin.ok("POST", tools_url, 201, json={"name": unique("blank")})
    assert body["code"] == ""
    assert body["input_schema"] is None


async def test_a_name_is_required(admin: Api, tools_url):
    r = await admin.post(tools_url, json={"code": "result = 1"})
    assert r.status_code == 422, r.text


async def test_get_tool(admin: Api, tool):
    body = await admin.ok("GET", f"/tools/{tool['id']}")
    assert body["id"] == tool["id"]
    assert body["code"] == tool["code"]


async def test_update_tool(admin: Api, tool):
    body = await admin.ok("PATCH", f"/tools/{tool['id']}", json={
        "code": "result = 42", "description": "now answers everything",
    })
    assert body["code"] == "result = 42"
    assert body["description"] == "now answers everything"
    assert body["name"] == tool["name"], "an unrelated field changed"


async def test_an_omitted_field_is_left_alone(admin: Api, tool):
    """`exclude_unset`, so a partial PATCH from a form that only edits the code
    does not silently blank the description."""
    body = await admin.ok("PATCH", f"/tools/{tool['id']}", json={"code": "result = 0"})
    assert body["description"] == "says hello"
    assert body["input_schema"] == tool["input_schema"]


async def test_a_field_can_be_cleared_explicitly(admin: Api, tool):
    """Sending null is different from omitting — one clears, the other keeps."""
    body = await admin.ok("PATCH", f"/tools/{tool['id']}", json={"input_schema": None})
    assert body["input_schema"] is None


async def test_delete_tool(admin: Api, tools_url, tool):
    await admin.ok("DELETE", f"/tools/{tool['id']}", 204)

    assert (await admin.get(f"/tools/{tool['id']}")).status_code == 404
    assert_excludes(await admin.ok("GET", tools_url, params={"limit": 500}), tool["id"], "tool")


async def test_an_unknown_tool_is_not_found(admin: Api):
    for method in ("GET", "PATCH", "DELETE"):
        r = await admin.request(method, f"/tools/{uuid.uuid4()}", json={"code": "x"})
        assert r.status_code == 404, f"{method} -> {r.status_code}: {r.text[:300]}"


# ── Listing ───────────────────────────────────────────────────────────────────


async def test_list_tools_is_paginated(admin: Api, tools_url, tool):
    body = await admin.ok("GET", tools_url, params={"limit": 500})
    assert set(body) >= {"items", "total", "offset", "limit"}
    assert_contains(body, tool["id"], "tool")


async def test_an_apps_own_tools_come_before_the_platforms(admin: Api, tools_url, tool):
    """Deliberate ordering: 60+ system tools would otherwise bury the two tools
    this app actually defines."""
    items = (await admin.ok("GET", tools_url, params={"limit": 500}))["items"]
    flags = [t["is_system"] for t in items]
    assert flags == sorted(flags), "system tools are interleaved with the app's own"


async def test_a_users_tool_is_private_to_its_app(admin: Api, org, tool):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{other['id']}/tools", params={"limit": 500}),
        tool["id"], "tool",
    )


async def test_a_system_tool_is_visible_from_every_app(admin: Api, org, system_tool):
    """They carry no `app_id`, so any agent in any tenant can attach one."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_contains(
        await admin.ok("GET", f"/apps/{other['id']}/tools", params={"limit": 500}),
        system_tool["id"], "system tool",
    )


async def test_pagination_offsets(admin: Api, tools_url, tool):
    await admin.ok("POST", tools_url, 201, json={"name": unique("second")})

    first = await admin.ok("GET", tools_url, params={"limit": 1, "offset": 0})
    second = await admin.ok("GET", tools_url, params={"limit": 1, "offset": 1})

    assert len(first["items"]) == 1 and len(second["items"]) == 1
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert first["total"] == second["total"]


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
async def test_pagination_bounds_are_enforced(admin: Api, tools_url, params):
    r = await admin.get(tools_url, params=params)
    assert r.status_code == 422, f"{params} was accepted: {r.text[:300]}"


# ── System tools are read-only ────────────────────────────────────────────────


async def test_a_system_tool_is_readable_by_any_authenticated_user(member: Api, system_tool):
    """Platform metadata, not tenant data — deliberately not behind a
    membership check, so a tool picker renders for anyone."""
    body = await member.ok("GET", f"/tools/{system_tool['id']}")
    assert body["is_system"] is True
    assert body["app_id"] is None


@pytest.mark.parametrize("method,payload", [
    ("PATCH", {"code": "result = 'hijacked'"}),
    ("DELETE", None),
])
async def test_a_system_tool_cannot_be_rewritten(admin: Api, system_tool, method, payload):
    """The sharp edge: system tool code is dispatched by name inside the agent
    loop, so a writable one would be a platform-wide code injection."""
    r = await admin.request(
        method, f"/tools/{system_tool['id']}", **({"json": payload} if payload else {})
    )
    assert r.status_code == 403, f"{method} -> {r.status_code}: {r.text[:300]}"
    assert "system tool" in _error(r)["message"].lower()


async def test_a_system_tool_cannot_be_test_run(admin: Api, system_tool):
    """Same gate, and for the same reason — `test` accepts a `code` override,
    so allowing it would be an arbitrary-execution hole with extra steps."""
    r = await admin.post(f"/tools/{system_tool['id']}/test", json={"input": {}})
    assert r.status_code == 403, r.text


async def test_a_system_tool_survives_an_attempt(admin: Api, system_tool):
    await admin.patch(f"/tools/{system_tool['id']}", json={"code": "result = 'hijacked'"})
    assert (await admin.ok("GET", f"/tools/{system_tool['id']}"))["code"] == system_tool["code"]


# ── Running a tool in-process ─────────────────────────────────────────────────


async def test_a_tool_runs_and_returns_its_result(admin: Api, tool):
    body = await admin.ok("POST", f"/tools/{tool['id']}/test", json={"input": {"who": "world"}})

    assert body["mode"] == "in_process"
    assert body["status"] == "done"
    assert body["result"] == {"greeting": "hello world"}
    assert body["duration_ms"] >= 0


async def test_print_output_is_captured(admin: Api, tools_url):
    """The log buffer is the only window a tool author has into a run."""
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("chatty"), "code": "print('step one')\nprint('step two')\nresult = None",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})

    assert body["status"] == "done"
    assert "step one" in body["logs"] and "step two" in body["logs"]


async def test_a_failing_tool_reports_rather_than_crashes(admin: Api, tools_url):
    """A broken tool is the normal case while authoring one, so the route
    converts the exception into a result instead of a 500."""
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("broken"), "code": "raise ValueError('deliberate')",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})

    assert body["status"] == "failed"
    assert "deliberate" in body["error"]


async def test_a_syntax_error_is_reported_the_same_way(admin: Api, tools_url):
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("unparseable"), "code": "def oops(:\n    pass",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert body["status"] == "failed"


async def test_a_tool_that_sets_no_result_returns_null(admin: Api, tools_url):
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("silent"), "code": "x = 1",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert body["status"] == "done" and body["result"] is None


async def test_unsaved_code_can_be_run_without_saving_it(admin: Api, tool):
    """The designer's Run button executes the editor buffer, so a draft can be
    tried before it is committed — and must not overwrite the saved body."""
    body = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {}, "code": "result = 'draft'",
    })
    assert body["result"] == "draft"
    assert (await admin.ok("GET", f"/tools/{tool['id']}"))["code"] == tool["code"]


async def test_an_app_secret_is_available_to_tool_code(admin: Api, app, tools_url):
    """Secrets reach tool code as a read-only bag rather than as literals in
    the source, which is what keeps credentials out of exports and diffs."""
    name = unique("API_KEY")
    await admin.ok("POST", f"/apps/{app['id']}/workflow-secrets", 201,
                   json={"name": name, "value": "s3cr3t-value"})
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("reader"), "code": f"result = secrets.get({name!r})",
    })

    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert body["result"] == "s3cr3t-value"


async def test_printing_the_secret_bag_shows_only_names(admin: Api, app, tools_url):
    """`_SecretsBag.__repr__` masks values so a debugging `print(secrets)` does
    not dump credentials into a log the whole team can read."""
    name = unique("API_KEY")
    await admin.ok("POST", f"/apps/{app['id']}/workflow-secrets", 201,
                   json={"name": name, "value": "s3cr3t-value"})
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("leaky"), "code": "print(secrets)\nresult = None",
    })

    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert name in body["logs"]
    assert "s3cr3t-value" not in body["logs"], f"the secret leaked into logs: {body['logs']}"


async def test_another_apps_secrets_are_not_in_scope(admin: Api, org, app, tools_url):
    """The bag is loaded per app, so a tool cannot read a sibling's credentials."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    name = unique("OTHER_KEY")
    await admin.ok("POST", f"/apps/{other['id']}/workflow-secrets", 201,
                   json={"name": name, "value": "not-yours"})

    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("peeker"), "code": f"result = secrets.get({name!r}, 'absent')",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert body["result"] == "absent"


async def test_the_secret_bag_is_read_only(admin: Api, tools_url):
    t = await admin.ok("POST", tools_url, 201, json={
        "name": unique("mutator"), "code": "secrets.injected = 'x'\nresult = None",
    })
    body = await admin.ok("POST", f"/tools/{t['id']}/test", json={"input": {}})
    assert body["status"] == "failed"
    assert "read-only" in body["error"]


async def test_testing_an_unknown_tool_is_not_found(admin: Api):
    r = await admin.post(f"/tools/{uuid.uuid4()}/test", json={"input": {}})
    assert r.status_code in (403, 404), r.text


# ── Running a tool on a runtime ───────────────────────────────────────────────


@pytest.fixture
async def online_runtime(admin: Api, org, test_client) -> dict:
    rt = await admin.ok(
        "POST", f"/orgs/{org['id']}/runtimes", 201, json={"name": unique("worker")}
    )
    await test_client.post(
        "/api/v1/runtime/heartbeat", headers={"Authorization": f"Bearer {rt['key']}"}
    )
    return rt


async def test_a_test_queued_to_a_runtime_is_pollable(admin: Api, tool, online_runtime):
    """The asynchronous half: the route hands back a job id instead of a
    result, and the caller polls until the runtime reports back."""
    body = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {"who": "runtime"}, "runtime_id": online_runtime["id"],
    })

    assert body["mode"] == "queued"
    assert body["status"] == "pending"
    assert body["job_id"]

    job = await admin.ok("GET", f"/tool-tests/{body['job_id']}")
    assert job["id"] == body["job_id"]
    assert job["tool_id"] == tool["id"]
    assert job["runtime_id"] == online_runtime["id"]
    assert job["status"] == "pending"
    assert job["finished_at"] is None


async def test_a_runtime_can_claim_and_report_a_queued_test(
    admin: Api, tool, online_runtime, test_client
):
    """End to end over the runtime API: queue, claim, submit, poll."""
    queued = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {"who": "runtime"}, "runtime_id": online_runtime["id"],
    })
    key = {"Authorization": f"Bearer {online_runtime['key']}"}

    claimed = await test_client.get("/api/v1/runtime/tool-tests", headers=key)
    assert queued["job_id"] in [j["id"] for j in claimed.json()["items"]], claimed.text

    submitted = await test_client.post(
        f"/api/v1/runtime/tool-tests/{queued['job_id']}/result",
        headers=key,
        json={"status": "done", "result": {"greeting": "hello runtime"},
              "logs": "ran remotely", "duration_ms": 12},
    )
    assert submitted.status_code == 200, submitted.text

    job = await admin.ok("GET", f"/tool-tests/{queued['job_id']}")
    assert job["status"] == "done"
    assert job["result"] == {"greeting": "hello runtime"}
    assert job["logs"] == "ran remotely"
    assert job["finished_at"] is not None


async def test_an_offline_runtime_is_refused_with_an_explanation(admin: Api, org, tool):
    """Failing fast beats queueing work nobody will ever claim — the job would
    sit pending for ever with no indication why."""
    rt = await admin.ok(
        "POST", f"/orgs/{org['id']}/runtimes", 201, json={"name": unique("idle")}
    )
    body = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {}, "runtime_id": rt["id"],
    })

    assert body["status"] == "failed"
    assert body["job_id"] is None
    assert "offline" in body["error"].lower()
    assert rt["name"] in body["error"], "the message should name the runtime"


async def test_a_deleted_runtime_is_refused_with_an_explanation(admin: Api, org, tool):
    rt = await admin.ok(
        "POST", f"/orgs/{org['id']}/runtimes", 201, json={"name": unique("gone")}
    )
    await admin.ok("DELETE", f"/orgs/{org['id']}/runtimes/{rt['id']}", 204)

    body = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {}, "runtime_id": rt["id"],
    })
    assert body["status"] == "failed"
    assert "no longer exists" in body["error"]


async def test_polling_an_unknown_job_is_not_found(admin: Api):
    r = await admin.get(f"/tool-tests/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_can_see_tools_but_not_change_them(
    admin: Api, org, app, tools_url, tool
):
    contributor = await app_user(admin, org, app, "Contributor")

    assert_contains(
        await contributor.ok("GET", tools_url, params={"limit": 500}), tool["id"], "tool"
    )

    for method, url, payload in (
        ("POST", tools_url, {"name": "sneak", "code": "result = 1"}),
        ("PATCH", f"/tools/{tool['id']}", {"code": "result = 'hijacked'"}),
        ("DELETE", f"/tools/{tool['id']}", None),
    ):
        r = await contributor.request(method, url, **({"json": payload} if payload else {}))
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_a_contributor_cannot_run_arbitrary_code(admin: Api, org, app, tool):
    """`tool:edit`, not `tool:view` — a test run takes a `code` override, so
    permission to run is permission to execute anything on the backend."""
    contributor = await app_user(admin, org, app, "Contributor")

    r = await contributor.post(f"/tools/{tool['id']}/test", json={
        "input": {}, "code": "result = open('/etc/passwd').read()",
    })
    assert r.status_code == 403, r.text


async def test_a_contributor_cannot_poll_someone_elses_job(
    admin: Api, org, app, tool, online_runtime
):
    queued = await admin.ok("POST", f"/tools/{tool['id']}/test", json={
        "input": {}, "runtime_id": online_runtime["id"],
    })
    contributor = await app_user(admin, org, app, "Contributor")

    r = await contributor.get(f"/tool-tests/{queued['job_id']}")
    assert r.status_code == 403, r.text


async def test_an_outsider_sees_no_tools(member: Api, tools_url, tool):
    r = await member.get(tools_url)
    assert r.status_code in (403, 404), r.text

    r = await member.get(f"/tools/{tool['id']}")
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, tools_url, tool):
    for method, url in (
        ("GET", tools_url),
        ("POST", tools_url),
        ("GET", f"/tools/{tool['id']}"),
        ("PATCH", f"/tools/{tool['id']}"),
        ("DELETE", f"/tools/{tool['id']}"),
        ("POST", f"/tools/{tool['id']}/test"),
    ):
        r = await anon(method, url, json={"name": "x", "input": {}})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
