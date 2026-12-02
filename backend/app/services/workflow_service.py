import uuid
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.workflow_repo import WorkflowRepository, WorkflowStepRepository
from app.schemas.workflow import WorkflowCreate, WorkflowNodeIn, WorkflowUpdate
from app.workflow.flow_graph import HASH_KEY, graph_from_steps, needs_redraw, steps_fingerprint


class WorkflowService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.workflow_repo = WorkflowRepository(db)
        self.step_repo = WorkflowStepRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def create_workflow(self, app_id: str, data: WorkflowCreate, actor_id: str | None = None) -> Workflow:
        workflow = await self.workflow_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            table_id=data.table_id,
            is_active=data.is_active,
            trigger_type=data.trigger_type,
            trigger_config=data.trigger_config,
            cron_expression=data.cron_expression,
            runtime_id=data.runtime_id,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.WORKFLOW,
            event_type=EventType.WORKFLOW_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="workflow", resource_id=workflow.id,
            after={"name": workflow.name, "trigger_type": workflow.trigger_type},
        )
        return workflow

    async def toggle_workflow(self, workflow_id: str, actor_id: str | None = None) -> Workflow:
        workflow = await self.get_workflow(workflow_id)
        updated = await self.workflow_repo.update(workflow, is_active=not workflow.is_active)
        org_id = await self._get_org_id(workflow.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.WORKFLOW,
            event_type=EventType.WORKFLOW_TOGGLED, actor_id=actor_id, app_id=workflow.app_id,
            resource_type="workflow", resource_id=workflow_id,
            after={"is_active": updated.is_active},
        )
        return updated

    async def get_workflow(self, workflow_id: str) -> Workflow:
        workflow = await self.workflow_repo.get_by_id(workflow_id)
        if not workflow:
            raise NotFoundError(f"Workflow {workflow_id} not found")
        return workflow

    async def update_workflow(self, workflow_id: str, data: WorkflowUpdate, actor_id: str | None = None) -> Workflow:
        workflow = await self.get_workflow(workflow_id)
        before = {"name": workflow.name}
        updates = data.model_dump(exclude_none=True)
        updated = await self.workflow_repo.update(workflow, **updates)
        org_id = await self._get_org_id(workflow.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.WORKFLOW,
            event_type=EventType.WORKFLOW_UPDATED, actor_id=actor_id, app_id=workflow.app_id,
            resource_type="workflow", resource_id=workflow_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_workflow(self, workflow_id: str, actor_id: str | None = None) -> None:
        workflow = await self.get_workflow(workflow_id)
        org_id = await self._get_org_id(workflow.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.WORKFLOW,
            event_type=EventType.WORKFLOW_DELETED, actor_id=actor_id, app_id=workflow.app_id,
            resource_type="workflow", resource_id=workflow_id,
            before={"name": workflow.name},
        )
        # `workflow_runs.workflow_id` -> `workflows.id` CASCADE is gone: the
        # runs are on the org's shard now (migration d002). Scheduled before
        # the delete, while the workflow row can still name its org.
        from app.services.data_plane_sweeper import DataPlaneSweeper
        await DataPlaneSweeper(self.db).schedule_workflow(org_id, workflow_id)
        await self.workflow_repo.delete(workflow)

    async def list_workflows_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Workflow], int]:
        return await self.workflow_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def list_steps(self, workflow_id: str) -> list[WorkflowStep]:
        return await self.step_repo.list_by_workflow(workflow_id)

    async def redraw_flow_graph(self, workflow: Workflow) -> Workflow:
        """Rebuild the canvas drawing from the workflow's current steps, keeping
        node positions. Call after changing steps any way other than
        save_graph — the editor renders, and on Save restores, only the drawing.
        """
        await self.db.flush()  # pending step adds/deletes must be visible to the query
        steps = await self.step_repo.list_by_workflow(workflow.id)
        workflow.flow_graph = graph_from_steps(steps, workflow.flow_graph)
        await self.db.flush()
        return workflow

    async def ensure_flow_graph_current(self, workflow: Workflow) -> Workflow:
        """Redraw a workflow whose drawing no longer matches its steps — repairs
        workflows whose steps were changed without redrawing (older AI builder
        edits, imports, version reverts) the first time the editor loads them,
        before a Save could write the stale drawing back over the steps."""
        steps = await self.step_repo.list_by_workflow(workflow.id)
        graph = workflow.flow_graph
        if needs_redraw(steps, graph):
            workflow.flow_graph = graph_from_steps(steps, graph)
            await self.db.flush()
        elif steps and graph and not graph.get(HASH_KEY):
            # In step and unstamped: stamp it so later checks are exact.
            workflow.flow_graph = {**graph, HASH_KEY: steps_fingerprint(steps)}
            await self.db.flush()
        return workflow

    async def save_graph(
        self,
        workflow_id: str,
        nodes: list[WorkflowNodeIn],
        flow_graph: dict,
        actor_id: str | None = None,
    ) -> Workflow:
        """Replace all workflow steps with the new graph nodes and persist the raw flow_graph."""
        workflow = await self.get_workflow(workflow_id)

        # Delete all existing steps
        await self.step_repo.delete_all_for_workflow(workflow_id)

        # Remap AI-generated short IDs (e.g. "s1") to fresh UUIDs so multiple
        # workflows created in the same build don't collide on the primary key.
        # Real UUIDs (36 chars with hyphens) are kept as-is — otherwise every
        # save would invalidate the frontend's selectedNodeId and unmount any
        # open editor / Debug modal pinned to that node.
        import uuid as _uuid

        def _is_uuid(s: str) -> bool:
            try:
                _uuid.UUID(s)
                return True
            except (ValueError, AttributeError, TypeError):
                return False

        id_map: dict[str, str] = {
            node.id: (node.id if _is_uuid(node.id) else str(_uuid.uuid4()))
            for node in nodes
        }

        def _remap(ref: str | None) -> str | None:
            return id_map.get(ref, ref) if ref else None

        for node in nodes:
            # Remap branches' next_step_id references
            remapped_branches = None
            if node.branches:
                remapped_branches = [
                    {**b, "next_step_id": _remap(b.get("next_step_id"))} for b in node.branches
                ]
            # Remap loop body_step_id
            remapped_loop = None
            if node.loop_config:
                remapped_loop = {
                    **node.loop_config,
                    "body_step_id": _remap(node.loop_config.get("body_step_id")),
                }
            step = WorkflowStep(
                id=id_map[node.id],
                workflow_id=workflow_id,
                node_type=node.node_type,
                label=node.label,
                action_type=node.action_type,
                action_config=node.action_config or {},
                next_step_id=_remap(node.next_step_id),
                branches=remapped_branches,
                loop_config=remapped_loop,
                position_x=node.position_x,
                position_y=node.position_y,
            )
            self.db.add(step)

        # Ensure a trigger step exists so the engine can determine where to start.
        # The canvas UI doesn't model the trigger as a graph node — it's represented
        # by the fixed __start__ placeholder which is filtered out before save_graph
        # is called. Without a trigger step in workflow_steps, the engine falls back
        # to picking an arbitrary first step and silently skips any leading if_else
        # / switch / loop / parallel node.
        if not any(node.node_type == "trigger" for node in nodes):
            head_id_old: str | None = None
            # Prefer the React Flow edge from the __start__ node — it's the
            # canvas's authoritative declaration of "this is the first step".
            for edge in (flow_graph.get("edges") or []):
                if edge.get("source") == "__start__":
                    head_id_old = edge.get("target")
                    break
            # Topological fallback: find a non-end node that nothing points to.
            if not head_id_old:
                referenced: set[str] = set()
                for n in nodes:
                    if n.next_step_id:
                        referenced.add(n.next_step_id)
                    for b in (n.branches or []):
                        if b.get("next_step_id"):
                            referenced.add(b["next_step_id"])
                    if n.loop_config and n.loop_config.get("body_step_id"):
                        referenced.add(n.loop_config["body_step_id"])
                head_id_old = next(
                    (n.id for n in nodes if n.id not in referenced and n.node_type != "end"),
                    None,
                )
            if head_id_old:
                self.db.add(WorkflowStep(
                    id=str(_uuid.uuid4()),
                    workflow_id=workflow_id,
                    node_type="trigger",
                    label=None,
                    action_type=None,
                    action_config={},
                    next_step_id=_remap(head_id_old),
                    branches=None,
                    loop_config=None,
                    position_x=0.0,
                    position_y=0.0,
                ))

        # Remap short IDs inside the React Flow graph so node/edge IDs match the DB rows
        import json as _json
        raw = _json.dumps(flow_graph)
        for old, new in id_map.items():
            raw = raw.replace(f'"{old}"', f'"{new}"')
        graph = _json.loads(raw)
        await self.db.flush()
        # Stamp the drawing with the steps it describes, so a later change to
        # the steps made without redrawing is detectable (see flow_graph.py).
        graph[HASH_KEY] = steps_fingerprint(await self.step_repo.list_by_workflow(workflow_id))
        workflow.flow_graph = graph
        await self.db.flush()
        await self.db.refresh(workflow)

        org_id = await self._get_org_id(workflow.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.WORKFLOW,
            event_type=EventType.WORKFLOW_UPDATED, actor_id=actor_id, app_id=workflow.app_id,
            resource_type="workflow", resource_id=workflow_id,
            after={"nodes_count": len(nodes)},
        )
        return workflow
