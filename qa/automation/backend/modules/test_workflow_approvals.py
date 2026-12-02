"""Module: `app/api/routes/workflow_approvals.py` — human gates in a workflow.

An approval is the one data-plane row whose URL carries no parent to resolve
it from, so every route here has to find the shard by asking which one holds
the id and then authorise *afterwards*. That shape is what the tests push on:

* **visibility** — `/my-approvals` fans out over every shard and merges, so the
  list must contain an approval you are named on, contain one from an app you
  belong to, and exclude everyone else's;
* **authority** — `GET`/`approve`/`reject` share `_authorize_approval`, which
  admits the named approver or any member of the approval's app and nobody
  else;
* **effect** — a decision is terminal. It records who decided and when, resumes
  the paused run, and cannot be taken twice.

Approvals cannot be created through the API: the only producer is the
`approval` workflow action, so every fixture here runs a real workflow and
lets the engine pause it.
"""
from __future__ import annotations

import uuid

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, ids_of, unique

pytestmark = pytest.mark.asyncio


def _approval_graph(approver_email: str, title: str = "Needs sign-off") -> dict:
    """A two-step graph: pause for approval, then a trivial step after it.

    The trailing step matters — `remaining_step_ids` is what the resume path
    replays, so a one-node graph would not prove the run actually continues.
    """
    return {
        "nodes": [
            {
                "id": "n1", "node_type": "action", "label": "Approve",
                "action_type": "approval",
                "action_config": {
                    "title": title,
                    "message": "Please review this record.",
                    "approver_email": approver_email,
                },
                "position_x": 0.0, "position_y": 0.0,
            },
            {
                "id": "n2", "node_type": "action", "label": "After",
                "action_type": "python",
                "action_config": {"code": "result = {'ran': True}"},
                "position_x": 100.0, "position_y": 0.0,
            },
        ],
        "flow_graph": {
            "nodes": [{"id": "n1"}, {"id": "n2"}],
            "edges": [{"source": "n1", "target": "n2"}],
        },
    }


@pytest.fixture
async def approver(admin: Api, org, app) -> Api:
    """The named approver — a real app member, so their inbox is reachable."""
    return await app_user(admin, org, app, "Contributor")


@pytest.fixture
async def colleague(admin: Api, org, app) -> Api:
    """An app member who is *not* named on the approval.

    `_authorize_approval` admits them on purpose: approvals are an app-level
    queue, not a personal one, so cover can be provided.
    """
    return await app_user(admin, org, app, "Viewer")


@pytest.fixture
async def pause(admin: Api, app, approver):
    """Factory: run an approval workflow and return the approval it created."""

    async def _pause(title: str = "Needs sign-off") -> dict:
        wf = await admin.ok(
            "POST", f"/apps/{app['id']}/workflows", 201,
            json={"name": unique("approval_wf"), "trigger_type": "manual"},
        )
        await admin.ok(
            "PUT", f"/workflows/{wf['id']}/graph",
            json=_approval_graph(approver.user["email"], title),
        )
        run = await admin.ok("POST", f"/workflows/{wf['id']}/run", json={"record": {}})
        assert run["status"] == "pending_approval", (
            f"the approval step did not pause the run: {run}"
        )

        mine = await approver.ok("GET", "/my-approvals")
        match = [a for a in mine if a["run_id"] == run["run_id"]]
        assert len(match) == 1, f"run {run['run_id']} produced {len(match)} approvals: {mine}"
        match[0]["_workflow_id"] = wf["id"]
        return match[0]

    return _pause


@pytest.fixture
async def approval(pause) -> dict:
    return await pause()


# ── Creation, via the engine ──────────────────────────────────────────────────


async def test_an_approval_step_pauses_the_run(admin: Api, approval):
    assert approval["status"] == "pending"
    assert approval["decided_by"] is None
    assert approval["decided_at"] is None


async def test_the_approval_records_its_origin(approval, app):
    assert approval["app_id"] == app["id"]
    assert approval["workflow_id"] == approval["_workflow_id"]
    assert approval["run_id"], "the approval is not tied back to a run"
    assert approval["step_id"], "the approval does not name the step that paused"


async def test_the_named_approver_is_resolved_from_the_email(approval, approver):
    assert approval["approver_user_id"] == approver.user_id


async def test_the_approver_is_notified(approver, approval):
    """The action writes an inbox entry alongside the approval row."""
    inbox = await approver.ok("GET", "/notifications")
    items = inbox["items"] if isinstance(inbox, dict) else inbox
    assert any(approval["id"] in (n.get("message") or "") for n in items), (
        f"no notification references approval {approval['id']}: {items[:5]}"
    )


# ── /my-approvals ─────────────────────────────────────────────────────────────


async def test_the_approver_sees_their_approval(approver, approval):
    assert_contains(await approver.ok("GET", "/my-approvals"), approval["id"], "approval")


async def test_an_app_member_sees_the_apps_approvals(colleague, approval):
    """The queue is shared across the app, not private to the approver."""
    assert_contains(await colleague.ok("GET", "/my-approvals"), approval["id"], "approval")


async def test_an_outsider_sees_no_approvals(member: Api, approval):
    assert_excludes(await member.ok("GET", "/my-approvals"), approval["id"], "approval")


async def test_the_listing_defaults_to_pending(approver, approval):
    statuses = {a["status"] for a in await approver.ok("GET", "/my-approvals")}
    assert statuses <= {"pending"}, f"non-pending rows in the default listing: {statuses}"


async def test_the_listing_can_be_filtered_by_status(approver, approval):
    await approver.ok("POST", f"/workflow-approvals/{approval['id']}/approve", json={})

    assert_excludes(await approver.ok("GET", "/my-approvals"), approval["id"], "approval")
    assert_contains(
        await approver.ok("GET", "/my-approvals", params={"status": "approved"}),
        approval["id"], "approval",
    )


async def test_the_listing_is_newest_first(approver, pause):
    first = await pause("older")
    second = await pause("newer")

    listed = ids_of(await approver.ok("GET", "/my-approvals"))
    assert listed.index(second["id"]) < listed.index(first["id"]), (
        "approvals are not ordered newest-first across the shard fan-out"
    )


async def test_each_approval_appears_once(approver, approval):
    """The fan-out asks every shard; a row must not be merged in twice."""
    listed = ids_of(await approver.ok("GET", "/my-approvals"))
    assert listed.count(approval["id"]) == 1, f"duplicated across shards: {listed}"


async def test_my_approvals_requires_a_caller(anon):
    r = await anon("GET", "/my-approvals")
    assert r.status_code in (401, 403), r.status_code


# ── Reading one ───────────────────────────────────────────────────────────────


async def test_the_approver_can_read_the_approval(approver, approval):
    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["id"] == approval["id"]
    assert body["status"] == "pending"


async def test_an_app_member_can_read_the_approval(colleague, approval):
    body = await colleague.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["id"] == approval["id"]


async def test_an_outsider_cannot_read_the_approval(member: Api, approval):
    r = await member.get(f"/workflow-approvals/{approval['id']}")
    assert r.status_code == 403, r.text


async def test_an_unknown_approval_is_not_found(approver):
    r = await approver.get(f"/workflow-approvals/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_a_super_admin_can_read_an_approval_in_their_own_app(admin: Api, approval):
    """Passes because `create_app` seeds the creator a *real* Admin membership.

    Worth stating explicitly: the authorisation below is satisfied by that row,
    not by the caller being a super admin. The next test removes the row and
    shows the difference.
    """
    body = await admin.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["id"] == approval["id"]


async def test_an_implicit_admin_can_act_on_an_approval(admin: Api, app, approval):
    """Regression: both the queue and the detail route once read literal app_memberships
    rows only, so an implicit admin could neither see nor act on an approval.
    """
    """Drop the super admin's app membership; platform access should remain."""
    await admin.ok("DELETE", f"/apps/{app['id']}/members/{admin.user_id}", (200, 204))

    assert_contains(await admin.ok("GET", "/my-approvals"), approval["id"], "approval")
    body = await admin.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["id"] == approval["id"]


# ── Deciding ──────────────────────────────────────────────────────────────────


async def test_approving_records_the_decision(approver, approval):
    result = await approver.ok(
        "POST", f"/workflow-approvals/{approval['id']}/approve", json={"note": "looks fine"}
    )
    assert result["decision"] == "approved"

    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "approved"
    assert body["decided_by"] == approver.user_id
    assert body["decided_at"] is not None
    assert body["decision_note"] == "looks fine"


async def test_rejecting_records_the_decision(approver, approval):
    result = await approver.ok(
        "POST", f"/workflow-approvals/{approval['id']}/reject", json={"note": "no"}
    )
    assert result["decision"] == "rejected"

    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "rejected"
    assert body["decision_note"] == "no"


async def test_the_note_is_optional(approver, approval):
    await approver.ok("POST", f"/workflow-approvals/{approval['id']}/approve", json={})
    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "approved"
    assert body["decision_note"] is None


async def test_approving_resumes_the_paused_run(approver, admin: Api, approval, app):
    """The step after the gate only runs once the decision lands."""
    before = await admin.ok("GET", f"/apps/{app['id']}/workflow-runs")
    paused = next(r for r in before if r["id"] == approval["run_id"])
    assert paused["status"] == "pending_approval"

    await approver.ok("POST", f"/workflow-approvals/{approval['id']}/approve", json={})

    after = await admin.ok("GET", f"/apps/{app['id']}/workflow-runs")
    resumed = next(r for r in after if r["id"] == approval["run_id"])
    assert resumed["status"] != "pending_approval", (
        f"the run is still paused after the approval: {resumed}"
    )


async def test_rejecting_also_releases_the_run(approver, admin: Api, approval, app):
    await approver.ok("POST", f"/workflow-approvals/{approval['id']}/reject", json={})

    runs = await admin.ok("GET", f"/apps/{app['id']}/workflow-runs")
    run = next(r for r in runs if r["id"] == approval["run_id"])
    assert run["status"] != "pending_approval", f"a rejection left the run paused: {run}"


async def test_an_app_member_may_decide_on_the_approvers_behalf(colleague, approver, approval):
    await colleague.ok("POST", f"/workflow-approvals/{approval['id']}/approve", json={})

    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "approved"
    assert body["decided_by"] == colleague.user_id, "the decision is attributed to the wrong user"


async def test_a_decision_cannot_be_taken_twice(approver, approval):
    """The second call answers 200 with an error payload, not a 4xx.

    Worth pinning as-is: the status code is a wart, but what must never change
    is that the original decision stands and the run is not replayed.
    """
    await approver.ok("POST", f"/workflow-approvals/{approval['id']}/approve", json={})
    second = await approver.ok("POST", f"/workflow-approvals/{approval['id']}/reject", json={})

    assert second["status"] == "error", f"a second decision was accepted: {second}"
    assert "already" in second["error"].lower(), second

    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "approved", "the second decision overwrote the first"


async def test_an_outsider_cannot_decide(member: Api, approver, approval):
    for verb in ("approve", "reject"):
        r = await member.post(f"/workflow-approvals/{approval['id']}/{verb}", json={})
        assert r.status_code == 403, f"{verb} -> {r.status_code}: {r.text[:300]}"

    body = await approver.ok("GET", f"/workflow-approvals/{approval['id']}")
    assert body["status"] == "pending", "an outsider changed the approval anyway"


async def test_deciding_an_unknown_approval_is_not_found(approver):
    r = await approver.post(f"/workflow-approvals/{uuid.uuid4()}/approve", json={})
    assert r.status_code == 404, r.text


async def test_anonymous_callers_cannot_decide(anon, approval):
    for verb in ("approve", "reject"):
        r = await anon("POST", f"/workflow-approvals/{approval['id']}/{verb}", json={})
        assert r.status_code in (401, 403), f"{verb} -> {r.status_code}"


async def test_one_approval_decision_does_not_touch_another(approver, pause):
    first = await pause("first")
    second = await pause("second")

    await approver.ok("POST", f"/workflow-approvals/{first['id']}/approve", json={})

    still = await approver.ok("GET", f"/workflow-approvals/{second['id']}")
    assert still["status"] == "pending", "deciding one approval decided its sibling"
