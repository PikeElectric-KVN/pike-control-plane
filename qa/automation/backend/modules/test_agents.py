"""Module: `app/api/routes/agents.py` — agent definitions, wiring and chat.

An agent is a prompt plus a set of capabilities (tools, MCP servers) that the
platform will execute on a user's behalf. Four properties shape these tests:

* **attaching a capability is a privilege grant** — `PUT /tools` decides what
  code an agent may run, so it validates that every tool belongs to this app
  (or is a platform system tool) before writing. `PUT /mcp-servers` performs no
  such check, which is pinned below;
* **system agents are platform property** — the App Builder is one row
  (`app_id IS NULL, is_system = true`) serving every app. It is readable by any
  authenticated user and modifiable by none, including super admins;
* **chat history is private unless the agent is shared** — ordinary agents key
  history on (agent, user); the App Builder keys it on (agent, app) so the
  transcript is the team's record. That is why flushing a shared agent's
  history needs `agent:delete` while chatting needs only `agent:run`;
* **a conversation is scoped to a session and an app** — one fixed system agent
  serves every app, so without the `app_id` filter one tenant's conversation
  would surface in another's chat panel.

The invoke routes are covered for authorization and for their not-configured
contract. `qa/pyproject.toml` configures no AI provider, and a test suite that
called a real model would be neither hermetic nor free; the model-facing half
of the loop belongs to `agent_loop_service`'s own tests, not to a route suite.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from .conftest import Api, app_user, assert_contains, assert_excludes, ids_of, unique

pytestmark = pytest.mark.asyncio

BUILDER_ID = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def agents_url(app) -> str:
    return f"/apps/{app['id']}/agents"


@pytest.fixture
async def agent(admin: Api, agents_url) -> dict:
    return await admin.ok("POST", agents_url, 201, json={
        "name": unique("Support"),
        "description": "answers support questions",
        "system_prompt": "You are helpful.",
    })


@pytest.fixture
async def tool(admin: Api, app) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/tools", 201, json={
        "name": unique("lookup"), "description": "a tool", "code": "result = 1",
    })


@pytest.fixture
async def mcp_server(admin: Api, app) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/mcp-servers", 201, json={
        "name": unique("docs").replace("_", "-"), "url": "https://mcp.example.com/sse",
    })


@pytest.fixture
def seed_chat():
    """Write chat turns straight to the table.

    A real transcript is only ever produced by a model call, which this suite
    deliberately never makes. The rows below are written in exactly the shape
    `_persist_turn` writes them, so the read/flush routes are exercised against
    the data they will actually meet rather than against an empty table.
    """
    from ..conftest import TestSessionLocal

    async def _seed(
        agent_id: str, user_id: str, app_id: str | None, *,
        role: str = "user", content: str = "hello", session_id: str | None = None,
        visibility: str = "private", seconds_ago: int = 0,
    ) -> str:
        message_id = str(uuid.uuid4())
        async with TestSessionLocal() as session:
            await session.execute(
                text(
                    "INSERT INTO agent_chat_messages "
                    "(id, agent_id, user_id, app_id, role, content, session_id, "
                    " visibility, created_at) "
                    "VALUES (:id, :agent_id, :user_id, :app_id, :role, :content, "
                    ":session_id, :visibility, :created_at)"
                ),
                {
                    "id": message_id, "agent_id": agent_id, "user_id": user_id,
                    "app_id": app_id, "role": role, "content": content,
                    "session_id": session_id, "visibility": visibility,
                    "created_at": datetime.utcnow() - timedelta(seconds=seconds_ago),
                },
            )
            await session.commit()
        return message_id

    return _seed


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── Create ────────────────────────────────────────────────────────────────────


async def test_create_agent(agent, app):
    assert agent["app_id"] == app["id"]
    assert agent["description"] == "answers support questions"
    assert agent["system_prompt"] == "You are helpful."
    assert agent["tools"] == [], "a new agent starts with no capabilities"
    assert agent["is_system"] is False


async def test_a_new_agent_gets_the_platform_defaults(admin: Api, agents_url):
    """Defaults live in `AgentCreate`, so an agent created from a bare name is
    immediately usable rather than half-configured."""
    body = await admin.ok("POST", agents_url, 201, json={"name": unique("Bare")})
    assert body["model"] == "claude-haiku-4-5-20251001"
    assert body["max_tokens"] == 2048
    assert body["description"] is None and body["system_prompt"] is None


async def test_the_model_and_token_ceiling_are_caller_chosen(admin: Api, agents_url):
    body = await admin.ok("POST", agents_url, 201, json={
        "name": unique("Big"), "model": "claude-sonnet-4-6", "max_tokens": 32000,
    })
    assert body["model"] == "claude-sonnet-4-6"
    assert body["max_tokens"] == 32000


async def test_a_name_is_required(admin: Api, agents_url):
    r = await admin.post(agents_url, json={"description": "nameless"})
    assert r.status_code == 422, r.text


# ── Read ──────────────────────────────────────────────────────────────────────


async def test_get_agent(admin: Api, agent):
    body = await admin.ok("GET", f"/agents/{agent['id']}")
    assert body["id"] == agent["id"]
    assert body["name"] == agent["name"]


async def test_an_unknown_agent_is_not_found(admin: Api):
    r = await admin.get(f"/agents/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_list_agents(admin: Api, agents_url, agent):
    body = await admin.ok("GET", agents_url)
    assert set(body) >= {"items", "total", "offset", "limit"}
    assert_contains(body, agent["id"], "agent")


async def test_listing_is_scoped_to_the_app(admin: Api, org, agent):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{other['id']}/agents"), agent["id"], "agent"
    )


async def test_pagination_offsets(admin: Api, agents_url):
    first = await admin.ok("POST", agents_url, 201, json={"name": unique("Page")})
    second = await admin.ok("POST", agents_url, 201, json={"name": unique("Page")})

    page = await admin.ok("GET", agents_url, params={"limit": 1, "offset": 0})
    assert len(page["items"]) == 1
    assert page["total"] >= 2

    seen = set()
    for offset in range(0, page["total"]):
        seen.update(ids_of(await admin.ok("GET", agents_url, params={"limit": 1, "offset": offset})))
    assert {first["id"], second["id"]} <= seen


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 501}, {"offset": -1}])
async def test_pagination_bounds_are_enforced(admin: Api, agents_url, params):
    r = await admin.get(agents_url, params=params)
    assert r.status_code == 422, f"{params} was accepted: {r.text[:300]}"


# ── Update and delete ─────────────────────────────────────────────────────────


async def test_update_agent(admin: Api, agent):
    body = await admin.ok("PATCH", f"/agents/{agent['id']}", json={
        "name": "Renamed", "max_tokens": 4096,
    })
    assert body["name"] == "Renamed"
    assert body["max_tokens"] == 4096
    assert body["system_prompt"] == agent["system_prompt"], "an unrelated field changed"


async def test_an_omitted_field_is_left_alone(admin: Api, agent):
    """`exclude_unset` — a PATCH that mentions only the prompt must not reset
    the model to the schema default."""
    body = await admin.ok("PATCH", f"/agents/{agent['id']}", json={"system_prompt": "Be terse."})
    assert body["system_prompt"] == "Be terse."
    assert body["model"] == agent["model"]


async def test_an_explicit_null_clears_a_field(admin: Api, agent):
    body = await admin.ok("PATCH", f"/agents/{agent['id']}", json={"description": None})
    assert body["description"] is None


async def test_delete_agent(admin: Api, agents_url, agent):
    await admin.ok("DELETE", f"/agents/{agent['id']}", 204)
    assert_excludes(await admin.ok("GET", agents_url), agent["id"], "agent")

    r = await admin.get(f"/agents/{agent['id']}")
    assert r.status_code == 404, r.text


async def test_deleting_an_unknown_agent_is_not_found(admin: Api):
    r = await admin.delete(f"/agents/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_updating_an_unknown_agent_is_not_found(admin: Api):
    r = await admin.patch(f"/agents/{uuid.uuid4()}", json={"name": "x"})
    assert r.status_code == 404, r.text


# ── The platform's own agent ──────────────────────────────────────────────────


async def test_the_platform_agent_is_visible_from_every_app(admin: Api, agents_url, seeded_system_agent):
    assert_contains(
        await admin.ok("GET", agents_url, params={"limit": 500}), BUILDER_ID, "system agent"
    )


async def test_an_apps_own_agents_are_listed_before_the_platforms(
    admin: Api, agents_url, agent, seeded_system_agent
):
    """Ordering is `is_system ASC` so an app's own agents are not buried under
    platform ones in a picker."""
    items = (await admin.ok("GET", agents_url, params={"limit": 500}))["items"]
    flags = [a["is_system"] for a in items]
    assert flags == sorted(flags), f"system agents were interleaved: {flags}"


async def test_the_platform_agent_is_readable_by_any_authenticated_user(
    member: Api, seeded_system_agent
):
    """`get_agent` skips the permission check for system agents on purpose:
    they are platform metadata, and the chat widget renders the name and
    description before any app is in scope."""
    body = await member.ok("GET", f"/agents/{BUILDER_ID}")
    assert body["name"] == seeded_system_agent["name"]
    assert body["is_system"] is True
    assert body["app_id"] is None


async def test_the_platform_agent_carries_its_platform_tools(admin: Api, seeded_system_agent):
    body = await admin.ok("GET", f"/agents/{BUILDER_ID}")
    assert body["tools"], "the App Builder was served with no tools attached"
    assert all(t["is_system"] for t in body["tools"])


@pytest.mark.parametrize(
    "method, suffix, payload",
    [
        ("PATCH", "", {"name": "Hijacked"}),
        ("DELETE", "", None),
        ("PUT", "/tools", {"tool_ids": []}),
        ("PUT", "/mcp-servers", {"mcp_server_ids": []}),
    ],
)
async def test_the_platform_agent_cannot_be_modified(
    admin: Api, seeded_system_agent, method, suffix, payload
):
    """Even for a super admin. Its prompt and tool set are code, shipped by a
    migration — an edit here would be silently reverted on the next deploy and,
    worse, would change the behaviour of every tenant at once.
    """
    r = await admin.request(
        method, f"/agents/{BUILDER_ID}{suffix}", **({"json": payload} if payload else {})
    )
    assert r.status_code == 403, r.text
    assert "system agent" in _error(r)["message"]


async def test_the_platform_agent_survives_the_attempts(admin: Api, seeded_system_agent):
    body = await admin.ok("GET", f"/agents/{BUILDER_ID}")
    assert body["name"] == seeded_system_agent["name"]
    assert body["model"] == seeded_system_agent["model"]


# ── Tool attachment ───────────────────────────────────────────────────────────


async def test_attach_a_tool(admin: Api, agent, tool):
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204, json={"tool_ids": [tool["id"]]})
    body = await admin.ok("GET", f"/agents/{agent['id']}")
    assert [t["id"] for t in body["tools"]] == [tool["id"]]


async def test_setting_tools_replaces_rather_than_appends(admin: Api, app, agent, tool):
    second = await admin.ok("POST", f"/apps/{app['id']}/tools", 201, json={
        "name": unique("other"), "code": "result = 2",
    })
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204, json={"tool_ids": [tool["id"]]})
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204, json={"tool_ids": [second["id"]]})

    body = await admin.ok("GET", f"/agents/{agent['id']}")
    assert [t["id"] for t in body["tools"]] == [second["id"]]


async def test_tools_can_be_detached(admin: Api, agent, tool):
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204, json={"tool_ids": [tool["id"]]})
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204, json={"tool_ids": []})

    assert (await admin.ok("GET", f"/agents/{agent['id']}"))["tools"] == []


async def test_an_unknown_tool_is_refused(admin: Api, agent):
    missing = str(uuid.uuid4())
    r = await admin.put(f"/agents/{agent['id']}/tools", json={"tool_ids": [missing]})
    assert r.status_code == 404, r.text
    assert missing in _error(r)["message"]


async def test_a_tool_from_another_app_is_refused(admin: Api, org, agent):
    """The load-bearing check of this route. Attaching a tool is granting the
    agent the right to run that code; honouring an id from another app would
    let an admin of one tenant borrow another tenant's logic.
    """
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    foreign = await admin.ok("POST", f"/apps/{other_app['id']}/tools", 201, json={
        "name": unique("foreign"), "code": "result = 'theirs'",
    })

    r = await admin.put(f"/agents/{agent['id']}/tools", json={"tool_ids": [foreign["id"]]})
    assert r.status_code == 422, r.text
    assert _error(r)["code"] == "TOOL_APP_MISMATCH"


async def test_a_platform_tool_may_be_attached_to_any_agent(admin: Api, agent, seeded_system_tools):
    """System tools are the deliberate exception: they belong to no app, so the
    same-app rule would make them unusable everywhere."""
    system_tool_id = seeded_system_tools[0]["id"]
    await admin.ok("PUT", f"/agents/{agent['id']}/tools", 204,
                   json={"tool_ids": [system_tool_id]})

    body = await admin.ok("GET", f"/agents/{agent['id']}")
    assert [t["id"] for t in body["tools"]] == [system_tool_id]


# ── MCP server attachment ─────────────────────────────────────────────────────


async def test_an_agent_starts_with_no_mcp_servers(admin: Api, agent):
    assert await admin.ok("GET", f"/agents/{agent['id']}/mcp-servers") == []


async def test_attach_an_mcp_server(admin: Api, agent, mcp_server):
    await admin.ok("PUT", f"/agents/{agent['id']}/mcp-servers", 204,
                   json={"mcp_server_ids": [mcp_server["id"]]})

    listed = await admin.ok("GET", f"/agents/{agent['id']}/mcp-servers")
    assert [s["id"] for s in listed] == [mcp_server["id"]]


async def test_mcp_servers_can_be_detached(admin: Api, agent, mcp_server):
    await admin.ok("PUT", f"/agents/{agent['id']}/mcp-servers", 204,
                   json={"mcp_server_ids": [mcp_server["id"]]})
    await admin.ok("PUT", f"/agents/{agent['id']}/mcp-servers", 204, json={"mcp_server_ids": []})

    assert await admin.ok("GET", f"/agents/{agent['id']}/mcp-servers") == []


async def test_an_unknown_mcp_server_is_refused(admin: Api, agent):
    """Regression: `set_for_agent` wrote the join rows with no validation at all, so an
    unknown id reached the `agent_mcp_servers` foreign key and the caller got a 500
    where `PUT /agents/{id}/tools` returns 404 for the same mistake.
    """
    missing = str(uuid.uuid4())
    r = await admin.put(f"/agents/{agent['id']}/mcp-servers", json={"mcp_server_ids": [missing]})
    assert r.status_code == 404, r.text
    assert missing in _error(r)["message"]


async def test_an_mcp_server_from_another_app_is_refused(admin: Api, org, agent):
    """Regression: `set_for_agent` had no app-scope check, so an admin of app A could
    attach app B's MCP server by id and read its URL, description and credential name
    back through the listing — a cross-tenant configuration read.
    """
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    foreign = await admin.ok("POST", f"/apps/{other_app['id']}/mcp-servers", 201, json={
        "name": unique("theirs").replace("_", "-"), "url": "https://private.example.com/sse",
    })

    r = await admin.put(f"/agents/{agent['id']}/mcp-servers",
                        json={"mcp_server_ids": [foreign["id"]]})
    assert r.status_code == 422, r.text

    listed = await admin.ok("GET", f"/agents/{agent['id']}/mcp-servers")
    assert foreign["id"] not in [s["id"] for s in listed], (
        "another app's MCP server reads back through this agent"
    )


# ── Chat history ──────────────────────────────────────────────────────────────


async def test_a_fresh_session_has_no_history(admin: Api, app, agent):
    body = await admin.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat",
        params={"session_id": str(uuid.uuid4())},
    )
    assert body["messages"] == []


async def test_history_is_chronological(admin: Api, app, agent, seed_chat):
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], role="user",
                    content="second question", session_id=session_id, seconds_ago=10)
    await seed_chat(agent["id"], admin.user_id, app["id"], role="user",
                    content="first question", session_id=session_id, seconds_ago=30)

    messages = (await admin.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat",
        params={"session_id": session_id},
    ))["messages"]
    assert [m["content"] for m in messages] == ["first question", "second question"]


async def test_history_is_scoped_to_one_session(admin: Api, app, agent, seed_chat):
    """Opening a new chat must start empty rather than replaying yesterday's."""
    mine, theirs = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="in session",
                    session_id=mine)
    await seed_chat(agent["id"], admin.user_id, app["id"], content="other session",
                    session_id=theirs)

    messages = (await admin.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat", params={"session_id": mine},
    ))["messages"]
    assert [m["content"] for m in messages] == ["in session"]


async def test_an_ordinary_agents_history_is_private_to_its_author(
    admin: Api, org, app, agent, seed_chat
):
    """A support or HR chat is personal; a teammate with the same permissions
    must not be able to read it."""
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="my private question",
                    session_id=session_id)

    messages = (await contributor.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat", params={"session_id": session_id},
    ))["messages"]
    assert messages == []


async def test_a_shared_agents_history_is_visible_to_the_whole_team(
    admin: Api, org, app, seed_chat, seeded_system_agent
):
    """The App Builder's transcript is the record of how the app was built, so
    it is app-scoped rather than per-user — and each turn is attributed."""
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_chat(BUILDER_ID, admin.user_id, app["id"], content="add a customers table",
                    session_id=session_id, visibility="shared")

    messages = (await contributor.ok(
        "GET", f"/apps/{app['id']}/agents/{BUILDER_ID}/chat", params={"session_id": session_id},
    ))["messages"]
    assert [m["content"] for m in messages] == ["add a customers table"]
    assert messages[0]["author_name"] == "Super Admin", (
        "a teammate's turn was served unattributed"
    )


async def test_a_shared_agents_history_does_not_cross_apps(
    admin: Api, org, app, seed_chat, seeded_system_agent
):
    """One fixed system agent serves every app, so `app_id` is the only thing
    keeping one tenant's build conversation out of another's panel."""
    other_app = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    session_id = str(uuid.uuid4())
    await seed_chat(BUILDER_ID, admin.user_id, app["id"], content="belongs to app one",
                    session_id=session_id, visibility="shared")

    messages = (await admin.ok(
        "GET", f"/apps/{other_app['id']}/agents/{BUILDER_ID}/chat",
        params={"session_id": session_id},
    ))["messages"]
    assert messages == []


# ── Sessions ──────────────────────────────────────────────────────────────────


async def test_sessions_are_listed_newest_first_with_a_title(
    admin: Api, app, agent, seed_chat
):
    older, newer = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="older topic",
                    session_id=older, seconds_ago=600)
    await seed_chat(agent["id"], admin.user_id, app["id"], content="newer topic",
                    session_id=newer, seconds_ago=5)

    sessions = (await admin.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/sessions"
    ))["sessions"]
    by_id = {s["session_id"]: s for s in sessions}
    assert by_id[newer]["title"] == "newer topic"
    assert by_id[older]["title"] == "older topic"
    order = [s["session_id"] for s in sessions]
    assert order.index(newer) < order.index(older), f"not newest-first: {order}"


async def test_a_session_counts_its_messages_and_names_its_starter(
    admin: Api, app, agent, seed_chat
):
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], role="user",
                    content="how do I export?", session_id=session_id, seconds_ago=20)
    await seed_chat(agent["id"], admin.user_id, app["id"], role="assistant",
                    content="use the export button", session_id=session_id, seconds_ago=10)

    session = next(
        s for s in (await admin.ok(
            "GET", f"/apps/{app['id']}/agents/{agent['id']}/sessions"))["sessions"]
        if s["session_id"] == session_id
    )
    assert session["message_count"] == 2
    assert session["title"] == "how do I export?", "the title is the opening question"
    assert session["started_by"] == admin.user_id
    assert session["started_by_name"] == "Super Admin"


async def test_a_session_with_no_user_turn_still_has_a_title(
    admin: Api, app, agent, seed_chat
):
    """The panel renders a list; a blank row would be unclickable."""
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], role="assistant",
                    content="I could not reach the model", session_id=session_id)

    session = next(
        s for s in (await admin.ok(
            "GET", f"/apps/{app['id']}/agents/{agent['id']}/sessions"))["sessions"]
        if s["session_id"] == session_id
    )
    assert session["title"] == "Untitled conversation"


async def test_a_long_opening_question_is_truncated_for_the_title(
    admin: Api, app, agent, seed_chat
):
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="q" * 200,
                    session_id=session_id)

    session = next(
        s for s in (await admin.ok(
            "GET", f"/apps/{app['id']}/agents/{agent['id']}/sessions"))["sessions"]
        if s["session_id"] == session_id
    )
    assert len(session["title"]) == 80


# ── Flush ─────────────────────────────────────────────────────────────────────


async def test_flush_clears_one_session(admin: Api, app, agent, seed_chat):
    doomed, kept = str(uuid.uuid4()), str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="forget this",
                    session_id=doomed)
    await seed_chat(agent["id"], admin.user_id, app["id"], content="keep this",
                    session_id=kept)

    await admin.ok("DELETE", f"/apps/{app['id']}/agents/{agent['id']}/chat", 204,
                   params={"session_id": doomed})

    chat_url = f"/apps/{app['id']}/agents/{agent['id']}/chat"
    assert (await admin.ok("GET", chat_url, params={"session_id": doomed}))["messages"] == []
    assert (await admin.ok("GET", chat_url, params={"session_id": kept}))["messages"]


async def test_flush_does_not_reach_another_users_conversation(
    admin: Api, org, app, agent, seed_chat
):
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], admin.user_id, app["id"], content="mine", session_id=session_id)
    await seed_chat(agent["id"], contributor.user_id, app["id"], content="theirs",
                    session_id=session_id)

    await contributor.ok("DELETE", f"/apps/{app['id']}/agents/{agent['id']}/chat", 204,
                         params={"session_id": session_id})

    mine = (await admin.ok("GET", f"/apps/{app['id']}/agents/{agent['id']}/chat",
                           params={"session_id": session_id}))["messages"]
    assert [m["content"] for m in mine] == ["mine"]


async def test_flushing_a_shared_history_needs_more_than_the_right_to_chat(
    admin: Api, org, app, seed_chat, seeded_system_agent
):
    """A Contributor may talk to the App Builder, but wiping its history
    destroys the whole team's record of how the app was built — so that action
    is gated on `agent:delete` rather than the `agent:run` chatting needs.
    """
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_chat(BUILDER_ID, admin.user_id, app["id"], content="the team's record",
                    session_id=session_id, visibility="shared")
    chat_url = f"/apps/{app['id']}/agents/{BUILDER_ID}/chat"

    assert (await contributor.ok("GET", chat_url, params={"session_id": session_id}))["messages"]

    r = await contributor.delete(chat_url, params={"session_id": session_id})
    assert r.status_code == 403, r.text
    assert (await admin.ok("GET", chat_url, params={"session_id": session_id}))["messages"]

    await admin.ok("DELETE", chat_url, 204, params={"session_id": session_id})
    assert (await admin.ok("GET", chat_url, params={"session_id": session_id}))["messages"] == []


async def test_a_contributor_may_clear_their_own_chat_with_an_ordinary_agent(
    admin: Api, org, app, agent, seed_chat
):
    """The escalation above is keyed on the shared-agent id, not on agents in
    general — a personal conversation stays the user's to delete."""
    contributor = await app_user(admin, org, app, "Contributor")
    session_id = str(uuid.uuid4())
    await seed_chat(agent["id"], contributor.user_id, app["id"], content="mine to delete",
                    session_id=session_id)

    await contributor.ok("DELETE", f"/apps/{app['id']}/agents/{agent['id']}/chat", 204,
                         params={"session_id": session_id})
    assert (await contributor.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat",
        params={"session_id": session_id},
    ))["messages"] == []


# ── Invoke ────────────────────────────────────────────────────────────────────


async def test_invoking_without_an_ai_provider_is_refused(admin: Api, app, agent):
    """`resolve_llm` reads the app's AI Provider integration, not an env var, so
    an app nobody has configured cannot invoke anything. The refusal happens in
    `_prepare`, before the loop's try block, which is why nothing is persisted.
    """
    r = await admin.post(f"/apps/{app['id']}/agents/{agent['id']}/invoke",
                         json={"input": "hello"})
    assert r.status_code == 500, r.text
    assert _error(r)["code"] == "ANTHROPIC_NOT_CONFIGURED"


async def test_a_refused_invoke_writes_no_history(admin: Api, app, agent):
    session_id = str(uuid.uuid4())
    await admin.post(f"/apps/{app['id']}/agents/{agent['id']}/invoke",
                     json={"input": "hello", "session_id": session_id})

    assert (await admin.ok(
        "GET", f"/apps/{app['id']}/agents/{agent['id']}/chat",
        params={"session_id": session_id},
    ))["messages"] == [], "a turn that never reached the model was recorded as one"


async def test_the_stream_reports_failure_as_an_event_not_a_status(admin: Api, app, agent):
    """Once an SSE response has begun there is no status code left to change, so
    the stream's contract is that every outcome — including a configuration
    error — arrives as a frame. A client that only watched `response.ok` would
    otherwise hang waiting for a reply that is never coming.
    """
    r = await admin.post(f"/apps/{app['id']}/agents/{agent['id']}/invoke/stream",
                         json={"input": "hello"})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    assert '"type": "error"' in r.text
    assert "ANTHROPIC_NOT_CONFIGURED" in r.text


async def test_an_input_is_required(admin: Api, app, agent):
    r = await admin.post(f"/apps/{app['id']}/agents/{agent['id']}/invoke", json={})
    assert r.status_code == 422, r.text


async def test_invoking_an_unknown_agent_is_not_found(admin: Api, app):
    r = await admin.post(f"/apps/{app['id']}/agents/{uuid.uuid4()}/invoke",
                         json={"input": "hello"})
    assert r.status_code == 404, r.text


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_may_read_agents_but_not_change_them(
    admin: Api, org, app, agents_url, agent
):
    """Built-in Contributor holds view+run on every resource type and nothing
    more — enough to use an agent, not to re-wire one."""
    contributor = await app_user(admin, org, app, "Contributor")

    assert_contains(await contributor.ok("GET", agents_url), agent["id"], "agent")
    await contributor.ok("GET", f"/agents/{agent['id']}")

    for method, url, payload in (
        ("POST", agents_url, {"name": unique("Sneak")}),
        ("PATCH", f"/agents/{agent['id']}", {"name": "Hijacked"}),
        ("DELETE", f"/agents/{agent['id']}", None),
        ("PUT", f"/agents/{agent['id']}/tools", {"tool_ids": []}),
        ("PUT", f"/agents/{agent['id']}/mcp-servers", {"mcp_server_ids": []}),
    ):
        r = await contributor.request(method, url, **({"json": payload} if payload else {}))
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:300]}"


async def test_a_viewer_cannot_run_an_agent(admin: Api, org, app, agent):
    """Viewer is strictly read-only: it may see that an agent exists but not
    spend tokens with it, and the chat routes ride on the same `agent:run`."""
    viewer = await app_user(admin, org, app, "Viewer")

    await viewer.ok("GET", f"/agents/{agent['id']}")

    r = await viewer.post(f"/apps/{app['id']}/agents/{agent['id']}/invoke",
                          json={"input": "hello"})
    assert r.status_code == 403, r.text

    r = await viewer.get(f"/apps/{app['id']}/agents/{agent['id']}/chat")
    assert r.status_code == 403, r.text


async def test_an_outsider_is_refused(member: Api, app, agents_url, agent):
    for method, url in (
        ("GET", agents_url),
        ("GET", f"/agents/{agent['id']}"),
        ("GET", f"/apps/{app['id']}/agents/{agent['id']}/chat"),
        ("GET", f"/apps/{app['id']}/agents/{agent['id']}/sessions"),
    ):
        r = await member.request(method, url)
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}"


async def test_anonymous_callers_are_rejected(anon, app, agents_url, agent):
    for method, url in (
        ("GET", agents_url),
        ("POST", agents_url),
        ("GET", f"/agents/{agent['id']}"),
        ("PATCH", f"/agents/{agent['id']}"),
        ("DELETE", f"/agents/{agent['id']}"),
        ("PUT", f"/agents/{agent['id']}/tools"),
        ("GET", f"/agents/{agent['id']}/mcp-servers"),
        ("POST", f"/apps/{app['id']}/agents/{agent['id']}/invoke"),
        ("GET", f"/apps/{app['id']}/agents/{agent['id']}/chat"),
        ("DELETE", f"/apps/{app['id']}/agents/{agent['id']}/chat"),
    ):
        r = await anon(method, url, json={"name": "x", "input": "x", "tool_ids": []})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"


async def test_the_temporary_sse_diagnostic_is_gone(anon):
    r = await anon("GET", "/_sse_diag")
    assert r.status_code in (401, 403, 404), (
        f"an unauthenticated diagnostic endpoint is still live: {r.status_code}"
    )
