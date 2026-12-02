from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.workflow import (
    GraphSaveRequest,
    WorkflowCreate,
    WorkflowResponse,
    WorkflowRunResponse,
    WorkflowRunWithNameResponse,
    WorkflowStepResponse,
    WorkflowStepRunResponse,
    WorkflowTriggerCreate,
    WorkflowTriggerResponse,
    WorkflowTriggerUpdate,
    WorkflowUpdate,
)
from app.repositories.workflow_repo import WorkflowRunRepository
from app.services.permission_service import PermissionService
from app.services.workflow_service import WorkflowService
from app.workflow.engine import run_workflow_by_id
from app.workflow.scheduler import sync_workflow, remove_workflow

router = APIRouter()


async def _workflow_app_id(workflow_id: str, db: AsyncSession) -> str:
    row = (await db.execute(text("SELECT app_id FROM workflows WHERE id = :id"), {"id": workflow_id})).fetchone()
    return row[0] if row else ""

async def _run_app_id(run_id: str, db: AsyncSession) -> str:
    """The app owning a run — one query per plane, where it used to be a join.

    `workflow_runs` moved to the org's shard (migration d002) and `workflows`
    stayed here, so there is no database in which that join can run. Finding the
    shard needs a scan because a run id is all these URLs carry; the workflow id
    it yields then resolves normally.
    """
    from app.db.routing import data_db_holding

    data = await data_db_holding(db, "workflow_runs", run_id)
    if data is None:
        return ""
    row = (await data.execute(
        text("SELECT workflow_id FROM workflow_runs WHERE id = :id"), {"id": run_id}
    )).fetchone()
    return await _workflow_app_id(row[0], db) if row else ""

async def _require(
    perm: PermissionService,
    user_id: str,
    app_id: str,
    resource: str,
    action: str,
    resource_id: str | None = None,
) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action, resource_id):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


@router.get(
    "/apps/{app_id}/workflows", response_model=PaginatedResponse[WorkflowResponse], tags=["workflows"]
)
async def list_workflows(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[WorkflowResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    service = WorkflowService(db)
    workflows, total = await service.list_workflows_by_app(app_id=app_id, offset=offset, limit=limit)
    return PaginatedResponse(
        items=[WorkflowResponse.model_validate(w) for w in workflows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post(
    "/apps/{app_id}/workflows", response_model=WorkflowResponse, status_code=201, tags=["workflows"]
)
async def create_workflow(
    app_id: str,
    data: WorkflowCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> WorkflowResponse:
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "create")
    service = WorkflowService(db)
    workflow = await service.create_workflow(app_id=app_id, data=data, actor_id=current_user.id)
    sync_workflow(workflow)
    return WorkflowResponse.model_validate(workflow)


@router.get("/workflows/{workflow_id}", response_model=WorkflowResponse, tags=["workflows"])
async def get_workflow(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowResponse:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    service = WorkflowService(db)
    workflow = await service.get_workflow(workflow_id)
    # The editor draws from flow_graph and its Save rebuilds the steps from it,
    # so hand it a drawing that matches the steps it would overwrite.
    workflow = await service.ensure_flow_graph_current(workflow)
    return WorkflowResponse.model_validate(workflow)


@router.patch("/workflows/{workflow_id}", response_model=WorkflowResponse, tags=["workflows"])
async def update_workflow(
    workflow_id: str,
    data: WorkflowUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowResponse:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    service = WorkflowService(db)
    workflow = await service.update_workflow(workflow_id, data, actor_id=current_user.id)
    sync_workflow(workflow)
    return WorkflowResponse.model_validate(workflow)


@router.post("/workflows/{workflow_id}/toggle", response_model=WorkflowResponse, tags=["workflows"])
async def toggle_workflow(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowResponse:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    service = WorkflowService(db)
    workflow = await service.toggle_workflow(workflow_id, actor_id=current_user.id)
    sync_workflow(workflow)
    return WorkflowResponse.model_validate(workflow)


@router.delete("/workflows/{workflow_id}", status_code=204, tags=["workflows"])
async def delete_workflow(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "delete")
    service = WorkflowService(db)
    await service.delete_workflow(workflow_id, actor_id=current_user.id)
    remove_workflow(workflow_id)


@router.put(
    "/workflows/{workflow_id}/graph",
    response_model=WorkflowResponse,
    tags=["workflows"],
)
async def save_workflow_graph(
    workflow_id: str,
    data: GraphSaveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowResponse:
    """Save the full React Flow graph for a workflow. Replaces all existing steps."""
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    service = WorkflowService(db)
    workflow = await service.save_graph(
        workflow_id=workflow_id,
        nodes=data.nodes,
        flow_graph=data.flow_graph,
        actor_id=current_user.id,
    )
    return WorkflowResponse.model_validate(workflow)


@router.get(
    "/workflows/{workflow_id}/steps",
    response_model=list[WorkflowStepResponse],
    tags=["workflows"],
)
async def list_workflow_steps(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[WorkflowStepResponse]:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    service = WorkflowService(db)
    steps = await service.list_steps(workflow_id)
    return [WorkflowStepResponse.model_validate(s) for s in steps]


class ManualRunRequest(BaseModel):
    record: dict[str, Any] = {}


class ManualRunResponse(BaseModel):
    status: str
    steps_total: int
    steps_succeeded: int
    error: str | None = None
    run_id: str | None = None
    outputs: dict[str, Any] = {}


@router.post("/workflows/{workflow_id}/run", response_model=ManualRunResponse, tags=["workflows"])
async def run_workflow_manually(
    workflow_id: str,
    data: ManualRunRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ManualRunResponse:
    """Manually trigger a workflow and return the run result."""
    app_id = await _workflow_app_id(workflow_id, db)
    # Pass the workflow id so a custom role granted run on JUST this workflow
    # (e.g. a portal role for a document-generation button) authorizes the run.
    await _require(
        PermissionService(db), current_user.id, app_id, "workflow", "run",
        resource_id=workflow_id,
    )
    result = await run_workflow_by_id(
        db, workflow_id=workflow_id, record=data.record, actor_id=current_user.id,
    )
    return ManualRunResponse(**result)


@router.get(
    "/apps/{app_id}/workflow-runs",
    response_model=list[WorkflowRunWithNameResponse],
    tags=["workflows"],
)
async def list_app_workflow_runs(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[WorkflowRunWithNameResponse]:
    """All workflow runs across every workflow in an app, newest first."""
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    repo = WorkflowRunRepository(db)
    rows = await repo.list_by_app(app_id, offset=offset, limit=limit)
    result = []
    for run, workflow_name, trigger_name in rows:
        data = WorkflowRunResponse.model_validate(run)
        data.trigger_name = trigger_name
        result.append(WorkflowRunWithNameResponse(**data.model_dump(), workflow_name=workflow_name))
    return result


@router.get(
    "/workflows/{workflow_id}/runs",
    response_model=list[WorkflowRunResponse],
    tags=["workflows"],
)
async def list_workflow_runs(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    trigger_id: str | None = Query(None),
) -> list[WorkflowRunResponse]:
    from sqlalchemy import select
    from app.models.workflow import WorkflowRun, WorkflowTrigger
    from app.db.routing import data_db_for_workflow
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    # Runs on the shard, trigger names in the control database — the outer join
    # this was becomes a query per plane. `trigger_id` filters on the run's own
    # column, so it stays on the shard side.
    q = select(WorkflowRun).where(WorkflowRun.workflow_id == workflow_id)
    if trigger_id:
        q = q.where(WorkflowRun.trigger_id == trigger_id)
    q = q.order_by(WorkflowRun.triggered_at.desc()).offset(offset).limit(limit)
    runs = list((await (await data_db_for_workflow(db, workflow_id)).execute(q)).scalars().all())
    trigger_ids = {r.trigger_id for r in runs if r.trigger_id}
    trigger_names: dict[str, str] = {}
    if trigger_ids:
        trigger_names = dict((await db.execute(
            select(WorkflowTrigger.id, WorkflowTrigger.name)
            .where(WorkflowTrigger.id.in_(list(trigger_ids)))
        )).all())
    result = []
    for run in runs:
        data = WorkflowRunResponse.model_validate(run)
        data.trigger_name = trigger_names.get(run.trigger_id)
        result.append(data)
    return result


@router.get(
    "/workflows/{workflow_id}/queue-items",
    tags=["workflows"],
)
async def list_workflow_queue_items(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[dict]:
    """Return pending/running queue items for a workflow (live status)."""
    from sqlalchemy import select
    from app.models.workflow_queue import WorkflowQueueItem
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    items = (await db.execute(
        select(WorkflowQueueItem)
        .where(
            WorkflowQueueItem.workflow_id == workflow_id,
            WorkflowQueueItem.status.in_(["pending", "running"]),
        )
        .order_by(WorkflowQueueItem.created_at.desc())
        .limit(20)
    )).scalars().all()
    return [
        {
            "id": item.id,
            "status": item.status,
            "trigger_type": item.trigger_type,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "started_at": item.started_at.isoformat() if item.started_at else None,
            "run_id": item.run_id,
        }
        for item in items
    ]


@router.post("/workflow-runs/{run_id}/cancel", status_code=204, tags=["workflows"])
async def cancel_workflow_run(
    run_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Force-cancel a stuck or in-progress workflow run."""
    from sqlalchemy import select, update as sa_update
    from app.models.workflow import WorkflowRun
    from app.db.routing import commit_data_sessions, data_db_for_app
    app_id = await _run_app_id(run_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    data = await data_db_for_app(db, app_id)
    run = (await data.execute(select(WorkflowRun).where(WorkflowRun.id == run_id))).scalar_one_or_none()
    if not run:
        from app.core.errors import NotFoundError
        raise NotFoundError("Run not found")
    if run.status not in ("running", "pending"):
        return  # already finished — no-op
    await data.execute(
        sa_update(WorkflowRun)
        .where(WorkflowRun.id == run_id)
        .values(status="failed", error="Manually cancelled")
    )
    # Also mark the linked queue item as done so the worker stops tracking it.
    # `workflow_queue` is deliberately control-side, so this half of the cancel
    # is on the other plane.
    from sqlalchemy import text as sa_text
    await db.execute(
        sa_text("UPDATE workflow_queue SET status = 'done', finished_at = NOW() WHERE run_id = :run_id AND status IN ('pending', 'running')"),
        {"run_id": run_id},
    )
    # Data plane first, then control — the order `get_db` uses, replicated here
    # because this route commits itself.
    await commit_data_sessions(db)
    await db.commit()


@router.post(
    "/apps/{app_id}/workflow-runs/bulk-delete",
    tags=["workflows"],
)
async def bulk_delete_workflow_runs(
    app_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Bulk-delete workflow runs (and their cascaded step rows + approvals).

    Body: `{ "run_ids": [str, ...] }`. Only runs whose workflow belongs to
    `app_id` are deleted — IDs from other apps are silently dropped so a
    leaked ID can't be used to wipe history elsewhere.
    """
    from sqlalchemy import select, delete as sa_delete
    from app.models.workflow import Workflow, WorkflowRun
    from app.db.routing import commit_data_sessions, data_db_for_app

    await _require(PermissionService(db), current_user.id, app_id, "workflow", "delete")

    run_ids = payload.get("run_ids") or []
    if not isinstance(run_ids, list) or not run_ids:
        return {"deleted": 0}

    # Defence-in-depth: only delete runs whose workflow is in this app. The
    # join that enforced this spanned both planes; the app's workflow ids come
    # from the control database and the runs are then filtered by them on the
    # shard, which is the same restriction in two steps. A run id from another
    # app survives the first filter only if it also names one of these
    # workflows — which, since a run's workflow never changes, it cannot.
    workflow_ids = [row[0] for row in (await db.execute(
        select(Workflow.id).where(Workflow.app_id == app_id)
    )).all()]
    if not workflow_ids:
        return {"deleted": 0}
    data = await data_db_for_app(db, app_id)
    valid_rows = await data.execute(
        select(WorkflowRun.id).where(
            WorkflowRun.id.in_(run_ids), WorkflowRun.workflow_id.in_(workflow_ids)
        )
    )
    valid_ids = [row[0] for row in valid_rows.all()]
    if not valid_ids:
        return {"deleted": 0}

    # step_runs + approvals cascade via FK ON DELETE CASCADE — those FKs are
    # intra-plane on the shard, so they survived the split.
    # workflow_queue.run_id has no FK constraint; rows there become orphan
    # references but the worker tolerates that (it joins on status, not run).
    await data.execute(sa_delete(WorkflowRun).where(WorkflowRun.id.in_(valid_ids)))
    await commit_data_sessions(db)
    await db.commit()
    return {"deleted": len(valid_ids)}


@router.get("/workflows/{workflow_id}/export", tags=["workflows"])
async def export_workflow(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Return a self-contained JSON document of the workflow, its steps, and
    its triggers — suitable for downloading and re-importing into another app.

    No IDs are stripped from the payload (so the user can inspect them), but
    the importer regenerates fresh IDs on the way back in.
    """
    from sqlalchemy import select
    from app.models.workflow import Workflow, WorkflowStep, WorkflowTrigger
    from app.core.errors import NotFoundError
    from app.services.export_import_service import _strip_runtime_ids

    workflow = (await db.execute(select(Workflow).where(Workflow.id == workflow_id))).scalar_one_or_none()
    if workflow is None:
        raise NotFoundError("Workflow not found")
    await _require(PermissionService(db), current_user.id, workflow.app_id, "workflow", "view")

    steps = list((await db.execute(
        select(WorkflowStep).where(WorkflowStep.workflow_id == workflow_id)
    )).scalars().all())
    triggers = list((await db.execute(
        select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow_id)
    )).scalars().all())

    return {
        "format": "pike-workflow",
        "version": 1,
        "workflow": {
            "name": workflow.name,
            "description": workflow.description,
            "table_id": workflow.table_id,
            "is_active": False,  # imports come in disabled by default — user explicitly enables
            "trigger_type": workflow.trigger_type,
            "trigger_config": workflow.trigger_config or {},
            "cron_expression": workflow.cron_expression,
            # runtime is app/org-specific; strip node-level runtime_id too so the
            # bundle is portable (importer rebinds in the UI).
            "flow_graph": _strip_runtime_ids(workflow.flow_graph),
            "runtime_id": None,  # runtime is app-specific; don't carry across
        },
        "steps": [
            {
                "id": s.id,  # original id kept so the importer can remap references
                "node_type": s.node_type,
                "label": s.label,
                "action_type": s.action_type,
                "action_config": _strip_runtime_ids(s.action_config or {}),
                "next_step_id": s.next_step_id,
                "branches": s.branches,
                "loop_config": s.loop_config,
                "position_x": s.position_x,
                "position_y": s.position_y,
            }
            for s in steps
        ],
        "triggers": [
            {
                "name": t.name,
                "trigger_type": t.trigger_type,
                "table_id": t.table_id,
                "trigger_config": t.trigger_config or {},
                "cron_expression": t.cron_expression,
                "is_active": False,  # disabled until user enables in the new app
                "runtime_id": None,
                "concurrency_policy": t.concurrency_policy,
                "depends_on_workflow_id": None,  # cross-app reference is meaningless
                "timeout_minutes": t.timeout_minutes,
                "initial_context": t.initial_context,
            }
            for t in triggers
        ],
    }


@router.post("/apps/{app_id}/workflows/import", tags=["workflows"])
async def import_workflow(
    app_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Create a new workflow from an exported JSON document.

    Generates fresh IDs for the workflow, its steps, and its triggers, and
    remaps every step-to-step reference (next_step_id, branch targets, loop
    body, flow_graph nodes/edges) to the new IDs.

    Caveats — the import does NOT cross-link external references:
      - table_id is kept as-is. If it doesn't exist in the target app the
        user must fix the affected nodes manually.
      - {{secret:name}} references in action_config are kept as-is. The
        user must define the secrets in the target app for runs to work.
      - depends_on_workflow_id is dropped (cross-app dependency wouldn't
        make sense; user can re-wire later).
    """
    import uuid as _uuid
    from app.models.workflow import Workflow, WorkflowStep, WorkflowTrigger
    from app.core.errors import ValidationError
    from app.services.export_import_service import _strip_runtime_ids

    await _require(PermissionService(db), current_user.id, app_id, "workflow", "create")

    if not isinstance(payload, dict) or payload.get("format") != "pike-workflow":
        raise ValidationError("Invalid workflow export — missing 'format: pike-workflow' marker.")

    wf_data = payload.get("workflow") or {}
    if not isinstance(wf_data, dict) or not wf_data.get("name"):
        raise ValidationError("Invalid workflow export — workflow.name is required.")

    raw_steps = payload.get("steps") or []
    raw_triggers = payload.get("triggers") or []
    if not isinstance(raw_steps, list) or not isinstance(raw_triggers, list):
        raise ValidationError("Invalid workflow export — steps and triggers must be arrays.")

    # Build oldId → newId map for every step so we can remap references.
    id_map: dict[str, str] = {}
    for s in raw_steps:
        if isinstance(s, dict) and isinstance(s.get("id"), str):
            id_map[s["id"]] = str(_uuid.uuid4())

    def _remap(old_id):
        if not isinstance(old_id, str):
            return old_id
        return id_map.get(old_id, old_id)

    def _remap_branches(branches):
        if not isinstance(branches, list):
            return branches
        out = []
        for b in branches:
            if isinstance(b, dict):
                out.append({**b, "next_step_id": _remap(b.get("next_step_id"))})
            else:
                out.append(b)
        return out

    def _remap_loop_config(lc):
        if not isinstance(lc, dict):
            return lc
        return {**lc, "body_step_id": _remap(lc.get("body_step_id"))}

    def _remap_flow_graph(fg):
        if not isinstance(fg, dict):
            return fg
        nodes = fg.get("nodes") or []
        edges = fg.get("edges") or []
        new_nodes = []
        for n in nodes:
            if isinstance(n, dict):
                new_nodes.append({**n, "id": _remap(n.get("id"))})
            else:
                new_nodes.append(n)
        new_edges = []
        for e in edges:
            if isinstance(e, dict):
                new_edges.append({**e, "source": _remap(e.get("source")), "target": _remap(e.get("target"))})
            else:
                new_edges.append(e)
        return {**fg, "nodes": new_nodes, "edges": new_edges}

    new_workflow_id = str(_uuid.uuid4())
    new_workflow = Workflow(
        id=new_workflow_id,
        app_id=app_id,
        name=str(wf_data.get("name")),
        description=wf_data.get("description"),
        table_id=wf_data.get("table_id"),
        is_active=False,
        trigger_type=str(wf_data.get("trigger_type") or "manual"),
        trigger_config=wf_data.get("trigger_config") or {},
        cron_expression=wf_data.get("cron_expression"),
        # Strip org-scoped runtime_id from Tool/Agent node configs (not portable).
        flow_graph=_strip_runtime_ids(_remap_flow_graph(wf_data.get("flow_graph"))),
        runtime_id=None,
    )
    db.add(new_workflow)

    for s in raw_steps:
        if not isinstance(s, dict):
            continue
        new_step = WorkflowStep(
            id=_remap(s.get("id")) if s.get("id") else str(_uuid.uuid4()),
            workflow_id=new_workflow_id,
            node_type=str(s.get("node_type") or "action"),
            label=s.get("label"),
            action_type=s.get("action_type"),
            action_config=_strip_runtime_ids(s.get("action_config") or {}),
            next_step_id=_remap(s.get("next_step_id")),
            branches=_remap_branches(s.get("branches")),
            loop_config=_remap_loop_config(s.get("loop_config")),
            position_x=float(s.get("position_x") or 0.0),
            position_y=float(s.get("position_y") or 0.0),
        )
        db.add(new_step)

    for t in raw_triggers:
        if not isinstance(t, dict):
            continue
        new_trigger = WorkflowTrigger(
            id=str(_uuid.uuid4()),
            workflow_id=new_workflow_id,
            name=t.get("name"),
            trigger_type=str(t.get("trigger_type") or "manual"),
            table_id=t.get("table_id"),
            trigger_config=t.get("trigger_config") or {},
            cron_expression=t.get("cron_expression"),
            is_active=False,
            runtime_id=None,
            concurrency_policy=str(t.get("concurrency_policy") or "allow"),
            depends_on_workflow_id=None,
            timeout_minutes=t.get("timeout_minutes"),
            initial_context=t.get("initial_context"),
        )
        db.add(new_trigger)

    await db.commit()
    return {"workflow_id": new_workflow_id, "name": new_workflow.name}


@router.post(
    "/workflows/{workflow_id}/test-step",
    tags=["workflows"],
)
async def test_workflow_step(
    workflow_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Execute a single node in isolation against a user-supplied input.

    Stateless — no WorkflowRun row is written, no downstream steps fire.
    For `action` nodes the handler runs for real; side effects (emails,
    webhook calls, record writes) DO happen. For flow-control nodes
    (if_else / switch / loop / parallel) the engine's branch-selection
    logic is evaluated and the result reports which path would be taken.

    Body:
      {
        "node_type":     "action" | "if_else" | "switch" | "loop" | "parallel",
        "action_type":   "send_email" | …,        # action only
        "action_config": {...},                   # action + switch (switch_field)
        "branches":      [...],                   # if_else, switch, parallel
        "loop_config":   {...},                   # loop
        "record":        {...},                   # optional
        "context":       {...},                   # optional
      }
    """
    from sqlalchemy import select
    from app.models.workflow import Workflow
    from app.workflow.engine import _ACTION_HANDLERS, _resolve_secrets, _eval_condition, _switch_case_value
    import time as _time
    import uuid as _uuid

    workflow = (await db.execute(select(Workflow).where(Workflow.id == workflow_id))).scalar_one_or_none()
    if workflow is None:
        from app.core.errors import NotFoundError
        raise NotFoundError("Workflow not found")

    await _require(PermissionService(db), current_user.id, workflow.app_id, "workflow", "edit")

    node_type = payload.get("node_type") or "action"
    record = payload.get("record") or {}
    if not isinstance(record, dict):
        record = {}
    user_context = payload.get("context") or {}

    # Build the engine-style context — shared by every branch below so that
    # `_app_id`, `_workflow_id`, etc. behave the same as in production.
    context: dict = {
        "_app_id": workflow.app_id,
        "_run_id": f"test-{_uuid.uuid4()}",
        "_workflow_id": workflow.id,
        "_workflow_name": workflow.name,
        "_trigger_type": "test",
        "_table_id": workflow.table_id or "",
        "_record_id": str(record.get("id", "")),
    }
    if isinstance(user_context, dict):
        context.update({k: v for k, v in user_context.items() if not k.startswith("_")})

    # ── Flow-control nodes: report which path would be taken ──────────────
    if node_type == "if_else":
        branches = payload.get("branches") or []
        taken_label = "else"
        taken_next: str | None = None
        for branch in branches:
            cond = branch.get("condition") if isinstance(branch, dict) else None
            if cond:
                if _eval_condition(cond, record, context):
                    taken_label = branch.get("label") or f"{cond.get('field')} {cond.get('op')} {cond.get('value')}"
                    taken_next = branch.get("next_step_id")
                    break
            else:
                taken_label = branch.get("label") or "else"
                taken_next = branch.get("next_step_id")
                break
        return {
            "status": "success",
            "duration_ms": 0,
            "output": {"branch_taken": taken_label, "next_step_id": taken_next},
            "logs": f"Branch taken: {taken_label}",
            "error": None,
        }

    if node_type == "switch":
        cfg = payload.get("action_config") or {}
        switch_field = cfg.get("switch_field", "")
        switch_value = str(record.get(switch_field) if switch_field in record else context.get(switch_field, ""))
        branches = payload.get("branches") or []
        matched = "default"
        next_id: str | None = None
        for branch in branches:
            if not isinstance(branch, dict):
                continue
            case_value = _switch_case_value(branch)
            if case_value is not None and case_value == switch_value:
                matched = case_value
                next_id = branch.get("next_step_id")
                break
        return {
            "status": "success",
            "duration_ms": 0,
            "output": {"switch_field": switch_field, "switch_value": switch_value, "matched": matched, "next_step_id": next_id},
            "logs": f"{switch_field} = {switch_value!r} → branch: {matched}",
            "error": None,
        }

    if node_type == "loop":
        loop_cfg = payload.get("loop_config") or {}
        items_field = loop_cfg.get("items_field", "")
        item_var = loop_cfg.get("item_var", "item")
        body_step_id = loop_cfg.get("body_step_id")
        from app.workflow.template import describe_value, loop_items
        items, resolved = loop_items(items_field, record, context)
        loop_log = f"Looping over {items_field!r}: {len(items)} item(s)"
        if not items and not isinstance(resolved, (list, tuple)):
            loop_log += f" — {items_field!r} resolved to {describe_value(resolved)}"
        return {
            "status": "success",
            "duration_ms": 0,
            "output": {
                "items_field": items_field,
                "item_var": item_var,
                "item_count": len(items),
                "items_preview": items[:5],
                "body_step_id": body_step_id,
            },
            "logs": loop_log,
            "error": None,
        }

    if node_type == "parallel":
        branches = payload.get("branches") or []
        return {
            "status": "success",
            "duration_ms": 0,
            "output": {
                "branch_count": len(branches),
                "branches": [(b.get("label") if isinstance(b, dict) else None) or (b.get("next_step_id") if isinstance(b, dict) else None) for b in branches],
            },
            "logs": f"Would fan out into {len(branches)} parallel branch(es)",
            "error": None,
        }

    # ── Action nodes: run the registered handler ──────────────────────────
    action_type = payload.get("action_type") or ""
    action_config = payload.get("action_config") or {}

    handler = _ACTION_HANDLERS.get(action_type)
    if handler is None:
        return {
            "status": "skipped",
            "duration_ms": 0,
            "output": {},
            "logs": None,
            "error": f"No handler registered for action type {action_type!r}",
        }

    resolved_config = await _resolve_secrets(action_config, workflow.app_id, db)
    context_before = set(k for k in context if not k.startswith("_"))

    t0 = _time.monotonic()
    try:
        result = await handler(resolved_config, record, context, db) or {}
        if result.get("__pause__") == "wait_for_tool" and result.get("tool_job_id"):
            # Pinned to a runtime: the handler only queued the job. Report what
            # the code actually did there, not that it was queued.
            from app.services.tool_test_service import ToolTestService
            dispatched = result.get("logs") or "Dispatched to the runtime."
            finished = await ToolTestService(db).finish_offloaded_step(
                result["tool_job_id"], context,
            )
            duration_ms = int((_time.monotonic() - t0) * 1000)
            if finished["state"] == "timeout":
                return {
                    "status": "pending",
                    "duration_ms": duration_ms,
                    "output": {},
                    "logs": (f"{dispatched}\nStill running on the runtime after "
                             f"{duration_ms // 1000}s — is it online? The result will be "
                             f"recorded on job {result['tool_job_id']} when it finishes."),
                    "error": None,
                    "pause_signal": "wait_for_tool",
                }
            return {
                "status": "success" if finished["state"] == "done" else "failed",
                "duration_ms": duration_ms,
                "output": finished["output"],
                "logs": "\n".join(p for p in (dispatched, finished["logs"]) if p),
                "error": finished["error"],
            }
        duration_ms = int((_time.monotonic() - t0) * 1000)
        new_keys = {
            k: context[k]
            for k in context
            if not k.startswith("_") and k not in context_before
        }
        return {
            "status": "success",
            "duration_ms": duration_ms,
            "output": new_keys,
            "logs": result.get("logs"),
            "error": None,
            "pause_signal": result.get("__pause__") or ("stopped" if result.get("__stop__") else None),
            "skip_count": result.get("__skip__"),
        }
    except Exception as exc:
        duration_ms = int((_time.monotonic() - t0) * 1000)
        return {
            "status": "failed",
            "duration_ms": duration_ms,
            "output": {},
            "logs": getattr(exc, "logs", None),
            "error": str(exc),
        }


@router.get(
    "/workflow-steps/{step_id}/last-run-input",
    tags=["workflows"],
)
async def get_workflow_step_last_input(
    step_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Return the input record + context captured the last time this step ran.

    Used by the builder's debug panel to pre-fill the JSON editors so the
    user can replay a real input instead of constructing one by hand.
    Returns empty record/context if the step has no run history.
    """
    from sqlalchemy import select
    from app.models.workflow import WorkflowStep
    from app.models.workflow_step_run import WorkflowStepRun

    step = (await db.execute(select(WorkflowStep).where(WorkflowStep.id == step_id))).scalar_one_or_none()
    if step is None:
        return {"record": {}, "context": {}, "source_run_id": None}

    app_id = await _workflow_app_id(step.workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")

    from app.db.routing import data_db_for_app

    sr = (await (await data_db_for_app(db, app_id)).execute(
        select(WorkflowStepRun)
        .where(WorkflowStepRun.step_id == step_id)
        .order_by(WorkflowStepRun.started_at.desc())
        .limit(1)
    )).scalar_one_or_none()

    if not sr or not sr.output:
        return {"record": {}, "context": {}, "source_run_id": None}

    output = sr.output or {}
    return {
        "record": output.get("_input_record") or {},
        "context": output.get("_input_context") or {},
        "source_run_id": sr.run_id,
    }


@router.post("/workflow-queue/{item_id}/cancel", status_code=204, tags=["workflows"])
async def cancel_queue_item(
    item_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Cancel a pending/running queue item and its linked workflow run."""
    from sqlalchemy import select, update as sa_update, text as sa_text
    from app.models.workflow_queue import WorkflowQueueItem
    from app.models.workflow import WorkflowRun
    from app.db.routing import commit_data_sessions, data_db_for_workflow
    item = (await db.execute(select(WorkflowQueueItem).where(WorkflowQueueItem.id == item_id))).scalar_one_or_none()
    if not item:
        from app.core.errors import NotFoundError
        raise NotFoundError("Queue item not found")
    if item.workflow_id:
        app_id = await _workflow_app_id(item.workflow_id, db)
        await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    # Cancel the queue item — control plane, where the queue stays.
    await db.execute(
        sa_text("UPDATE workflow_queue SET status = 'done', finished_at = NOW() WHERE id = :id AND status IN ('pending', 'running')"),
        {"id": item_id},
    )
    # Cancel the linked WorkflowRun if present — data plane. A queue item with a
    # `run_id` but no `workflow_id` cannot be routed and never had a run to
    # cancel: `fire` writes both or neither.
    if item.run_id and item.workflow_id:
        data = await data_db_for_workflow(db, item.workflow_id)
        run = (await data.execute(select(WorkflowRun).where(WorkflowRun.id == item.run_id))).scalar_one_or_none()
        if run and run.status in ("running", "pending"):
            await data.execute(
                sa_update(WorkflowRun)
                .where(WorkflowRun.id == item.run_id)
                .values(status="failed", error="Manually cancelled")
            )
    await commit_data_sessions(db)
    await db.commit()


@router.get(
    "/workflow-runs/{run_id}/step-results",
    response_model=list[WorkflowStepRunResponse],
    tags=["workflows"],
)
async def get_run_step_results(
    run_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[WorkflowStepRunResponse]:
    """Return per-step execution results for a specific workflow run."""
    app_id = await _run_app_id(run_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    from sqlalchemy import select
    from app.models.workflow_step_run import WorkflowStepRun
    from app.models.workflow import WorkflowStep

    from app.db.routing import data_db_for_app

    # Step runs on the shard, step labels in the control database — the outer
    # join becomes a query per plane, and a step deleted since the run still
    # yields a row with a null label, as it did before.
    step_runs = list((await (await data_db_for_app(db, app_id)).execute(
        select(WorkflowStepRun)
        .where(WorkflowStepRun.run_id == run_id)
        .order_by(WorkflowStepRun.step_order)
    )).scalars().all())
    step_ids = {sr.step_id for sr in step_runs if sr.step_id}
    labels: dict[str, str | None] = {}
    if step_ids:
        labels = dict((await db.execute(
            select(WorkflowStep.id, WorkflowStep.label).where(WorkflowStep.id.in_(list(step_ids)))
        )).all())
    out = []
    for sr in step_runs:
        resp = WorkflowStepRunResponse.model_validate(sr)
        resp.step_label = labels.get(sr.step_id)
        out.append(resp)
    return out


# ── Workflow Triggers (standalone, many-per-workflow) ─────────────────────────

@router.get("/apps/{app_id}/triggers", response_model=list[WorkflowTriggerResponse], tags=["workflows"])
async def list_app_triggers(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[WorkflowTriggerResponse]:
    """All triggers across every workflow in an app."""
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    from sqlalchemy import select
    from app.models.workflow import Workflow, WorkflowTrigger
    rows = (await db.execute(
        select(WorkflowTrigger)
        .join(Workflow, Workflow.id == WorkflowTrigger.workflow_id)
        .where(Workflow.app_id == app_id)
        .order_by(WorkflowTrigger.created_at)
    )).scalars().all()
    return [WorkflowTriggerResponse.model_validate(r) for r in rows]


@router.get("/workflows/{workflow_id}/triggers", response_model=list[WorkflowTriggerResponse], tags=["workflows"])
async def list_workflow_triggers(
    workflow_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[WorkflowTriggerResponse]:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "view")
    from sqlalchemy import select
    from app.models.workflow import WorkflowTrigger
    rows = (await db.execute(select(WorkflowTrigger).where(WorkflowTrigger.workflow_id == workflow_id))).scalars().all()
    return [WorkflowTriggerResponse.model_validate(r) for r in rows]


def _validate_cron_expression(cron_expression: str | None, trigger_type: str | None) -> None:
    """Raise ValidationError when a scheduled trigger carries an invalid cron expression."""
    if trigger_type != "scheduled" or not cron_expression or not cron_expression.strip():
        return
    try:
        from apscheduler.triggers.cron import CronTrigger as _CronTrigger
        _CronTrigger.from_crontab(cron_expression.strip(), timezone="UTC")
    except Exception as exc:
        from app.core.errors import ValidationError
        raise ValidationError(
            f"Invalid cron expression '{cron_expression}': {exc}"
        ) from exc


@router.post("/workflows/{workflow_id}/triggers", response_model=WorkflowTriggerResponse, status_code=201, tags=["workflows"])
async def create_workflow_trigger(
    workflow_id: str,
    data: WorkflowTriggerCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowTriggerResponse:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    _validate_cron_expression(data.cron_expression, data.trigger_type)
    from app.models.workflow import WorkflowTrigger
    trigger = WorkflowTrigger(workflow_id=workflow_id, **data.model_dump())
    db.add(trigger)
    await db.commit()
    await db.refresh(trigger)
    from app.workflow.scheduler import sync_trigger
    sync_trigger(trigger)
    return WorkflowTriggerResponse.model_validate(trigger)


@router.patch("/workflows/{workflow_id}/triggers/{trigger_id}", response_model=WorkflowTriggerResponse, tags=["workflows"])
async def update_workflow_trigger(
    workflow_id: str,
    trigger_id: str,
    data: WorkflowTriggerUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> WorkflowTriggerResponse:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    from sqlalchemy import select
    from app.models.workflow import WorkflowTrigger
    trigger = (await db.execute(
        select(WorkflowTrigger).where(WorkflowTrigger.id == trigger_id, WorkflowTrigger.workflow_id == workflow_id)
    )).scalar_one_or_none()
    if not trigger:
        from app.core.errors import NotFoundError
        raise NotFoundError("Trigger not found")
    # Resolve the effective trigger_type and cron after applying the patch so
    # we validate the final state (e.g. changing type to 'scheduled' without
    # sending cron, or sending cron while keeping type as 'scheduled').
    effective_type = data.trigger_type if data.trigger_type is not None else trigger.trigger_type
    effective_cron = data.cron_expression if data.cron_expression is not None else trigger.cron_expression
    _validate_cron_expression(effective_cron, effective_type)
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(trigger, k, v)
    await db.commit()
    await db.refresh(trigger)
    from app.workflow.scheduler import sync_trigger
    sync_trigger(trigger)
    return WorkflowTriggerResponse.model_validate(trigger)


@router.delete("/workflows/{workflow_id}/triggers/{trigger_id}", status_code=204, tags=["workflows"])
async def delete_workflow_trigger(
    workflow_id: str,
    trigger_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _workflow_app_id(workflow_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "workflow", "edit")
    from sqlalchemy import select, delete
    from app.models.workflow import WorkflowTrigger
    await db.execute(delete(WorkflowTrigger).where(WorkflowTrigger.id == trigger_id, WorkflowTrigger.workflow_id == workflow_id))
    await db.commit()
    from app.workflow.scheduler import remove_trigger
    remove_trigger(trigger_id)
