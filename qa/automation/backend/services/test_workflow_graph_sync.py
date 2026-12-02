"""A workflow's canvas drawing follows its steps — `app/workflow/flow_graph.py`.

The builder UI renders only `workflows.flow_graph`, and its Save deletes every
step and rebuilds them from that drawing. The App Builder's step tools edited
`workflow_steps` without redrawing, so a user who opened an AI-edited workflow
and pressed Save got the workflow back as it was first drawn — the AI's step
changes gone, steps it had deleted back again.

Each test makes a change the way the App Builder does, then saves the way the
editor does: load (GET, which repairs a stale drawing) → rebuild steps from
the drawing → save_graph. The change must survive.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401 — registers every @register handler
from app.models.org import Org
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStep
from app.schemas.app import AppCreate
from app.schemas.workflow import WorkflowNodeIn
from app.services.app_service import AppService
from app.services.workflow_service import WorkflowService
from app.system_tools import registry
from app.workflow.flow_graph import HASH_KEY, steps_fingerprint

WF = "Process Pending Invoices"


@pytest.fixture
async def seeded(db_session: AsyncSession) -> tuple[str, str]:
    uid = uuid.uuid4().hex[:8]
    org = Org(id=str(uuid.uuid4()), name=f"Graph Org {uid}", slug=f"graph-{uid}")
    user = User(id=str(uuid.uuid4()), email=f"graph-{uid}@example.com",
                hashed_password="x", full_name="Graph User")
    db_session.add_all([org, user])
    await db_session.flush()
    app_row = await AppService(db_session).create_app(
        org.id, AppCreate(name=f"Graph App {uid}"), creator_user_id=user.id
    )
    return app_row.id, user.id


async def _call(db, tool, app_id, actor_id, **input_data):
    return await registry.dispatch(tool_name=f"ai_builder.{tool}", db=db, app_id=app_id,
                                   actor_id=actor_id, input_data=input_data)


async def _workflow(db, app_id) -> Workflow:
    wf = (await db.execute(select(Workflow).where(Workflow.app_id == app_id))).scalar_one()
    await db.refresh(wf)
    return wf


async def _steps(db, wf_id) -> dict[str, WorkflowStep]:
    rows = (await db.execute(select(WorkflowStep).where(WorkflowStep.workflow_id == wf_id))).scalars().all()
    return {s.label: s for s in rows if s.node_type != "trigger"}


async def _create(db, app_id, actor_id) -> Workflow:
    await _call(db, "create_workflow", app_id, actor_id, name=WF, trigger_type="manual", nodes=[
        {"id": "n1", "node_type": "action", "action_type": "python", "label": "Fetch",
         "action_config": {"code": "context['rows'] = 1"}, "next_step_id": "n2"},
        {"id": "n2", "node_type": "action", "action_type": "python", "label": "Insert",
         "action_config": {"code": "print('into dbo.InvoiceDetails')"}},
    ])
    return await _workflow(db, app_id)


async def _editor_save(db, wf: Workflow) -> None:
    """What the builder page does: GET the workflow (drawing repaired if stale),
    turn the drawing's nodes and edges back into steps, PUT /graph."""
    svc = WorkflowService(db)
    wf = await svc.ensure_flow_graph_current(wf)
    graph = {k: v for k, v in wf.flow_graph.items() if k != HASH_KEY}
    nxt = {e["source"]: e["target"] for e in graph["edges"]
           if e["source"] != "__start__" and not e.get("sourceHandle")}
    nodes = [
        WorkflowNodeIn(
            id=n["id"], node_type=n["data"]["nodeType"], label=n["data"]["label"],
            action_type=n["data"]["actionType"], action_config=n["data"]["actionConfig"],
            next_step_id=nxt.get(n["id"]), branches=n["data"]["branches"],
            loop_config=n["data"]["loopConfig"],
            position_x=n["position"]["x"], position_y=n["position"]["y"],
        )
        for n in graph["nodes"] if n["id"] != "__start__"
    ]
    await svc.save_graph(wf.id, nodes, graph)
    await db.commit()


async def test_a_step_edit_survives_an_editor_save(db_session, seeded):
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    await _call(db_session, "update_workflow_step", app_id, actor_id, workflow_name=WF,
                step_label="Insert",
                action_config={"code": "print('into Fleetwave_Stg.dbo.ODC_DETAIL_FW')"},
                replace_action_config=True)

    # The tool redraws at once — not only when the editor next loads it.
    drawn = await _workflow(db_session, app_id)
    insert_node = next(n for n in drawn.flow_graph["nodes"] if n.get("data", {}).get("label") == "Insert")
    assert "ODC_DETAIL_FW" in insert_node["data"]["actionConfig"]["code"]
    rows = (await db_session.execute(select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id))).scalars().all()
    assert drawn.flow_graph[HASH_KEY] == steps_fingerprint(rows)

    await _editor_save(db_session, drawn)

    steps = await _steps(db_session, wf.id)
    assert "ODC_DETAIL_FW" in steps["Insert"].action_config["code"], \
        "the editor save put the old step back"


async def test_a_deleted_step_stays_deleted_after_an_editor_save(db_session, seeded):
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    await _call(db_session, "delete_workflow_step", app_id, actor_id, workflow_name=WF, step_label="Insert")
    drawn = await _workflow(db_session, app_id)
    assert [n["data"]["label"] for n in drawn.flow_graph["nodes"] if n["id"] != "__start__"] == ["Fetch"]

    await _editor_save(db_session, drawn)

    assert set(await _steps(db_session, wf.id)) == {"Fetch"}


async def test_an_added_step_survives_and_existing_nodes_keep_their_place(db_session, seeded):
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    # The user had arranged the canvas.
    graph = dict(wf.flow_graph)
    graph["nodes"] = [
        {**n, "position": {"x": 700.0, "y": 90.0}} if n.get("data", {}).get("label") == "Fetch" else n
        for n in graph["nodes"]
    ]
    wf.flow_graph = graph
    await db_session.commit()

    await _call(db_session, "add_workflow_step", app_id, actor_id, workflow_name=WF,
                after_step_label="Fetch", label="Prepare invoice list",
                node_type="action", action_type="python",
                action_config={"code": "context['invoices'] = []"})
    wf = await _workflow(db_session, app_id)
    fetch_node = next(n for n in wf.flow_graph["nodes"] if n.get("data", {}).get("label") == "Fetch")
    assert fetch_node["position"] == {"x": 700.0, "y": 90.0}, "redrawing moved the user's node"

    await _editor_save(db_session, wf)
    assert set(await _steps(db_session, wf.id)) == {"Fetch", "Prepare invoice list", "Insert"}


async def test_python_code_set_by_the_builder_survives_an_editor_save(db_session, seeded):
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    await _call(db_session, "update_workflow_python_code", app_id, actor_id, workflow_name=WF,
                step_label="Fetch", code="context['rows'] = 23")
    await _editor_save(db_session, await _workflow(db_session, app_id))
    assert (await _steps(db_session, wf.id))["Fetch"].action_config["code"] == "context['rows'] = 23"


async def test_a_stale_drawing_from_before_this_fix_is_repaired_on_load(db_session, seeded):
    """Workflows already out of step (edited by the builder before this fix)
    have an unstamped drawing; loading one must redraw it before a Save can
    write it back."""
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    stale = {k: v for k, v in wf.flow_graph.items() if k != HASH_KEY}
    step = (await _steps(db_session, wf.id))["Insert"]
    step.action_config = {"code": "print('into Fleetwave_Stg.dbo.ODC_DETAIL_FW')"}  # changed, not redrawn
    wf.flow_graph = stale
    await db_session.commit()

    await _editor_save(db_session, await _workflow(db_session, app_id))
    assert "ODC_DETAIL_FW" in (await _steps(db_session, wf.id))["Insert"].action_config["code"]


async def test_an_unstamped_drawing_that_still_matches_is_kept_and_stamped(db_session, seeded):
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    drawn = {k: v for k, v in wf.flow_graph.items() if k != HASH_KEY}
    wf.flow_graph = drawn
    await db_session.commit()

    wf = await WorkflowService(db_session).ensure_flow_graph_current(await _workflow(db_session, app_id))
    rows = (await db_session.execute(select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id))).scalars().all()
    assert wf.flow_graph["nodes"] == drawn["nodes"] and wf.flow_graph["edges"] == drawn["edges"]
    assert wf.flow_graph[HASH_KEY] == steps_fingerprint(rows)


async def test_update_workflow_step_stores_a_text_condition_as_a_condition(db_session, seeded):
    """create_workflow normalized text conditions; update_workflow_step stored
    them as written, which the engine later crashed on."""
    app_id, actor_id = seeded
    wf = await _create(db_session, app_id, actor_id)
    await _call(db_session, "add_workflow_step", app_id, actor_id, workflow_name=WF,
                after_step_label="Fetch", label="Attachment found?", node_type="if_else")
    steps = await _steps(db_session, wf.id)
    await _call(db_session, "update_workflow_step", app_id, actor_id, workflow_name=WF,
                step_label="Attachment found?",
                branches='[{"label": "yes", "condition": "{{context.attachment.found}} == true", '
                         f'"next_step_id": "{steps["Insert"].id}"}}, {{"label": "no", "condition": ""}}]')
    check = (await _steps(db_session, wf.id))["Attachment found?"]
    assert check.branches[0]["condition"] == {
        "field": "{{context.attachment.found}}", "op": "eq", "value": "true",
    }
    assert "condition" not in check.branches[1]
