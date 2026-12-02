"""Module: `app/api/routes/workflows.py` — workflow CRUD, graph, manual run, runs, triggers.

A workflow that stores its graph correctly but never executes is worthless, so
the centre of this file is a real round trip: save a `create_record` graph, run
it, and go look for the row in the target table.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def workflow(admin: Api, app, table_with_fields):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={
            "name": unique("Flow"),
            "description": "fixture workflow",
            "table_id": table_with_fields["id"],
            "trigger_type": "manual",
        },
    )


def _create_record_graph(table_id: str, column: str, value: str) -> dict:
    """A one-action graph: insert `{column: value}` into `table_id`."""
    node_id = "n1"
    return {
        "nodes": [
            {
                "id": node_id,
                "node_type": "action",
                "label": "Insert a row",
                "action_type": "create_record",
                "action_config": {"table_id": table_id, "fields": {column: value}},
                "position_x": 100.0,
                "position_y": 100.0,
            }
        ],
        "flow_graph": {"nodes": [{"id": node_id}], "edges": []},
    }


def _action_steps(steps: list[dict]) -> list[dict]:
    """Drop the `trigger` entry point `save_graph` injects ahead of the actions.

    Saving a graph that contains no trigger node gets one synthesised and wired
    to the first action, so a one-action graph legitimately persists two steps.
    Only the action steps are this suite's business.
    """
    return [s for s in steps if s["action_type"] is not None]


# ── POST /apps/{app_id}/workflows ─────────────────────────────────────────────


async def test_create_workflow(admin: Api, app, table_with_fields):
    name = unique("Nightly")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={
            "name": name,
            "table_id": table_with_fields["id"],
            "trigger_type": "schedule",
            "trigger_config": {"tz": "UTC"},
        },
    )
    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["table_id"] == table_with_fields["id"]
    assert body["trigger_type"] == "schedule"
    assert body["trigger_config"] == {"tz": "UTC"}
    assert body["is_active"] is True, "workflows are created active by default"


async def test_create_workflow_honours_the_cron_expression(admin: Api, app):
    """Regression: `create_workflow` used to drop `cron_expression` and
    `runtime_id` on the way to the repository, so a one-call scheduled workflow
    came back with no schedule — and `sync_workflow()` was handed that cron-less
    row, leaving it unregistered with the scheduler until someone PATCHed it."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={
            "name": unique("Scheduled"),
            "trigger_type": "schedule",
            "cron_expression": "0 2 * * *",
        },
    )
    assert body["cron_expression"] == "0 2 * * *"


async def test_a_cron_expression_can_be_set_by_patch(admin: Api, app):
    """The workaround for the create-path gap above — PATCH does persist it."""
    created = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201,
        json={"name": unique("Patched"), "trigger_type": "schedule"},
    )
    body = await admin.ok(
        "PATCH", f"/workflows/{created['id']}", json={"cron_expression": "0 2 * * *"}
    )
    assert body["cron_expression"] == "0 2 * * *"


async def test_create_workflow_requires_a_name(admin: Api, app):
    assert (await admin.post(f"/apps/{app['id']}/workflows", json={})).status_code == 422


async def test_create_workflow_forbidden_for_non_member(member: Api, app):
    assert (
        await member.post(f"/apps/{app['id']}/workflows", json={"name": "Trespass"})
    ).status_code == 403


# ── GET /apps/{app_id}/workflows ──────────────────────────────────────────────


async def test_list_workflows(admin: Api, app, workflow):
    assert_contains(
        await admin.ok("GET", f"/apps/{app['id']}/workflows"), workflow["id"], "workflow"
    )


async def test_list_workflows_paginates(admin: Api, app, workflow):
    body = await admin.ok("GET", f"/apps/{app['id']}/workflows", params={"limit": 1})
    assert len(body["items"]) <= 1
    assert body["total"] >= 1


async def test_list_workflows_rejects_a_bad_page_size(admin: Api, app):
    assert (
        await admin.get(f"/apps/{app['id']}/workflows", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/apps/{app['id']}/workflows", params={"limit": 501})
    ).status_code == 422


# ── GET/PATCH/DELETE /workflows/{workflow_id} ─────────────────────────────────


async def test_get_workflow(admin: Api, workflow):
    assert (await admin.ok("GET", f"/workflows/{workflow['id']}"))["id"] == workflow["id"]


async def test_get_unknown_workflow_is_not_found(admin: Api):
    assert (await admin.get(f"/workflows/{uuid.uuid4()}")).status_code in (403, 404)


async def test_update_workflow(admin: Api, workflow):
    body = await admin.ok(
        "PATCH", f"/workflows/{workflow['id']}",
        json={"name": "Renamed Flow", "description": "d", "cron_expression": "*/5 * * * *"},
    )
    assert body["name"] == "Renamed Flow"
    assert body["cron_expression"] == "*/5 * * * *"


async def test_toggle_flips_active_state(admin: Api, workflow):
    assert workflow["is_active"] is True

    off = await admin.ok("POST", f"/workflows/{workflow['id']}/toggle")
    assert off["is_active"] is False

    on = await admin.ok("POST", f"/workflows/{workflow['id']}/toggle")
    assert on["is_active"] is True

    assert (await admin.ok("GET", f"/workflows/{workflow['id']}"))["is_active"] is True


async def test_delete_workflow(admin: Api, app, workflow):
    await admin.ok("DELETE", f"/workflows/{workflow['id']}", 204)
    listed = await admin.ok("GET", f"/apps/{app['id']}/workflows")
    assert workflow["id"] not in [w["id"] for w in listed["items"]]


# ── PUT /workflows/{workflow_id}/graph ────────────────────────────────────────


async def test_save_graph_creates_steps(admin: Api, workflow, table_with_fields):
    cols = table_with_fields["field_names"]
    graph = _create_record_graph(table_with_fields["id"], cols["text"], "hello")

    body = await admin.ok("PUT", f"/workflows/{workflow['id']}/graph", json=graph)

    steps = _action_steps(await admin.ok("GET", f"/workflows/{workflow['id']}/steps"))
    assert len(steps) == 1
    assert steps[0]["action_type"] == "create_record"
    assert steps[0]["label"] == "Insert a row"
    assert steps[0]["action_config"]["fields"][cols["text"]] == "hello"

    # Client node ids are not persisted verbatim — the service mints a real
    # step id per node. `flow_graph` must be rewritten to match, or the saved
    # canvas would point at ids that no longer exist.
    saved_ids = {n["id"] for n in body["flow_graph"]["nodes"]}
    assert saved_ids >= {s["id"] for s in steps}, (
        f"flow_graph references ids that are not steps: {body['flow_graph']}"
    )
    assert "n1" not in saved_ids, "the client-supplied node id leaked into storage"


async def test_saving_a_graph_replaces_the_previous_steps(
    admin: Api, workflow, table_with_fields
):
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(tid, cols["text"], "first"),
    )
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(tid, cols["text"], "second"),
    )

    steps = _action_steps(await admin.ok("GET", f"/workflows/{workflow['id']}/steps"))
    assert len(steps) == 1, f"the second save appended instead of replacing: {steps}"
    assert steps[0]["action_config"]["fields"][cols["text"]] == "second"


async def test_saving_an_empty_graph_clears_the_steps(admin: Api, workflow, table_with_fields):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(table_with_fields["id"], cols["text"], "x"),
    )
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph", json={"nodes": [], "flow_graph": {}}
    )
    assert await admin.ok("GET", f"/workflows/{workflow['id']}/steps") == []


async def test_save_graph_requires_both_nodes_and_flow_graph(admin: Api, workflow):
    assert (
        await admin.put(f"/workflows/{workflow['id']}/graph", json={"nodes": []})
    ).status_code == 422


# ── POST /workflows/{workflow_id}/run ─────────────────────────────────────────


async def test_running_a_workflow_actually_writes_the_record(
    admin: Api, workflow, table_with_fields
):
    """The end-to-end check: graph → run → row in the target table."""
    tid = table_with_fields["id"]
    cols = table_with_fields["field_names"]
    marker = unique("from-workflow")

    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(tid, cols["text"], marker),
    )

    result = await admin.ok("POST", f"/workflows/{workflow['id']}/run", json={"record": {}})
    assert result["error"] is None, f"the run reported an error: {result['error']}"
    assert result["status"] == "success", result
    assert result["steps_total"] == 1
    assert result["steps_succeeded"] == 1

    rows = await admin.ok("GET", f"/tables/{tid}/records")
    assert any(r[cols["text"]] == marker for r in rows["items"]), (
        f"the run claimed success but wrote nothing: {rows['items']}"
    )


async def test_a_failing_step_is_reported_not_swallowed(admin: Api, workflow):
    """`create_record` with no `table_id` raises — the run must say so."""
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json={
            "nodes": [
                {
                    "id": "n1",
                    "node_type": "action",
                    "action_type": "create_record",
                    "action_config": {},
                }
            ],
            "flow_graph": {},
        },
    )
    result = await admin.ok("POST", f"/workflows/{workflow['id']}/run", json={"record": {}})
    assert result["status"] != "success", f"a broken step reported success: {result}"
    assert result["error"], "a failed run must carry an error message"
    assert result["steps_succeeded"] == 0


async def test_a_run_is_recorded_in_the_run_history(admin: Api, workflow, table_with_fields):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(table_with_fields["id"], cols["text"], "logged"),
    )
    result = await admin.ok("POST", f"/workflows/{workflow['id']}/run", json={"record": {}})

    runs = await admin.ok("GET", f"/workflows/{workflow['id']}/runs")
    assert runs, "a completed run left no history"
    assert result["run_id"] in [r["id"] for r in runs]


async def test_app_run_history_spans_every_workflow(
    admin: Api, app, workflow, table_with_fields
):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(table_with_fields["id"], cols["text"], "app-wide"),
    )
    result = await admin.ok("POST", f"/workflows/{workflow['id']}/run", json={"record": {}})

    runs = await admin.ok("GET", f"/apps/{app['id']}/workflow-runs")
    mine = next(r for r in runs if r["id"] == result["run_id"])
    assert mine["workflow_name"] == workflow["name"], (
        "the app-wide run list must name the workflow each run came from"
    )


async def test_run_history_rejects_a_bad_page_size(admin: Api, workflow):
    assert (
        await admin.get(f"/workflows/{workflow['id']}/runs", params={"limit": 0})
    ).status_code == 422
    assert (
        await admin.get(f"/workflows/{workflow['id']}/runs", params={"limit": 201})
    ).status_code == 422


async def test_run_forbidden_for_non_member(member: Api, workflow):
    r = await member.post(f"/workflows/{workflow['id']}/run", json={"record": {}})
    assert r.status_code in (403, 404)


# ── Queue ─────────────────────────────────────────────────────────────────────


async def test_queue_items_are_empty_for_an_idle_workflow(admin: Api, workflow):
    """A synchronous manual run never parks in the queue."""
    assert await admin.ok("GET", f"/workflows/{workflow['id']}/queue-items") == []


# ── Triggers ──────────────────────────────────────────────────────────────────


async def test_create_trigger(admin: Api, workflow, table_with_fields):
    body = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201,
        json={
            "name": "On insert",
            "trigger_type": "record_created",
            "table_id": table_with_fields["id"],
            "trigger_config": {"debounce": 5},
        },
    )
    assert body["workflow_id"] == workflow["id"]
    assert body["trigger_type"] == "record_created"
    assert body["table_id"] == table_with_fields["id"]
    assert body["trigger_config"] == {"debounce": 5}


async def test_trigger_defaults(admin: Api, workflow):
    body = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201,
        json={"trigger_type": "manual"},
    )
    assert body["is_active"] is True
    assert body["concurrency_policy"] == "allow"


async def test_create_trigger_requires_a_type(admin: Api, workflow):
    assert (
        await admin.post(f"/workflows/{workflow['id']}/triggers", json={"name": "No Type"})
    ).status_code == 422


async def test_list_triggers_for_a_workflow(admin: Api, workflow):
    created = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201, json={"trigger_type": "manual"}
    )
    listed = await admin.ok("GET", f"/workflows/{workflow['id']}/triggers")
    assert created["id"] in [t["id"] for t in listed]


async def test_list_triggers_for_an_app(admin: Api, app, workflow):
    created = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201, json={"trigger_type": "manual"}
    )
    listed = await admin.ok("GET", f"/apps/{app['id']}/triggers")
    assert created["id"] in [t["id"] for t in listed]


async def test_update_trigger(admin: Api, workflow):
    created = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201, json={"trigger_type": "manual"}
    )
    body = await admin.ok(
        "PATCH", f"/workflows/{workflow['id']}/triggers/{created['id']}",
        json={
            "name": "Renamed Trigger",
            "is_active": False,
            "concurrency_policy": "skip",
            "timeout_minutes": 15,
        },
    )
    assert body["name"] == "Renamed Trigger"
    assert body["is_active"] is False
    assert body["concurrency_policy"] == "skip"
    assert body["timeout_minutes"] == 15


async def test_delete_trigger(admin: Api, workflow):
    created = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201, json={"trigger_type": "manual"}
    )
    await admin.ok("DELETE", f"/workflows/{workflow['id']}/triggers/{created['id']}", 204)

    listed = await admin.ok("GET", f"/workflows/{workflow['id']}/triggers")
    assert created["id"] not in [t["id"] for t in listed]


async def test_a_trigger_cannot_be_deleted_through_another_workflow(
    admin: Api, app, workflow, table_with_fields
):
    """The DELETE is scoped by `workflow_id`, so a mismatched pair is a no-op.

    It answers 204 either way — idempotent, like record delete — so the thing
    worth asserting is the trigger's survival, not the status code.
    """
    other = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows", 201, json={"name": unique("Other")}
    )
    created = await admin.ok(
        "POST", f"/workflows/{workflow['id']}/triggers", 201, json={"trigger_type": "manual"}
    )

    await admin.delete(f"/workflows/{other['id']}/triggers/{created['id']}")

    survivors = await admin.ok("GET", f"/workflows/{workflow['id']}/triggers")
    assert created["id"] in [t["id"] for t in survivors], (
        "a trigger was deleted through an unrelated workflow"
    )


# ── Export / import ───────────────────────────────────────────────────────────


async def test_export_then_import_round_trips(admin: Api, app, workflow, table_with_fields):
    cols = table_with_fields["field_names"]
    await admin.ok(
        "PUT", f"/workflows/{workflow['id']}/graph",
        json=_create_record_graph(table_with_fields["id"], cols["text"], "exported"),
    )

    bundle = await admin.ok("GET", f"/workflows/{workflow['id']}/export")
    imported = await admin.ok(
        "POST", f"/apps/{app['id']}/workflows/import", (200, 201), json=bundle
    )

    new_id = imported.get("workflow_id") or imported.get("id")
    assert new_id and new_id != workflow["id"], "import must mint a fresh workflow id"

    steps = _action_steps(await admin.ok("GET", f"/workflows/{new_id}/steps"))
    assert [s["action_type"] for s in steps] == ["create_record"], (
        "the imported workflow lost its graph"
    )
    assert steps[0]["action_config"]["fields"][cols["text"]] == "exported"


async def test_import_rejects_a_document_without_the_format_marker(admin: Api, app):
    r = await admin.post(
        f"/apps/{app['id']}/workflows/import", json={"workflow": {"name": "Smuggled"}}
    )
    assert r.status_code in (400, 422)


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_workflow_routes_require_authentication(anon, app, workflow):
    assert (await anon("GET", f"/apps/{app['id']}/workflows")).status_code == 401
    assert (await anon("GET", f"/workflows/{workflow['id']}")).status_code == 401
    assert (await anon("POST", f"/workflows/{workflow['id']}/run", json={})).status_code == 401
    assert (await anon("DELETE", f"/workflows/{workflow['id']}")).status_code == 401
