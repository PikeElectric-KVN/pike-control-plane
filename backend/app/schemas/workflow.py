from datetime import datetime, timezone
from typing import Any, Optional
from pydantic import BaseModel, field_serializer


def _as_utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


class WorkflowCreate(BaseModel):
    name: str
    description: Optional[str] = None
    table_id: Optional[str] = None
    is_active: bool = True
    trigger_type: str = "manual"
    trigger_config: dict[str, Any] = {}
    cron_expression: Optional[str] = None
    runtime_id: Optional[str] = None


class WorkflowUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    table_id: Optional[str] = None
    is_active: Optional[bool] = None
    trigger_type: Optional[str] = None
    trigger_config: Optional[dict[str, Any]] = None
    cron_expression: Optional[str] = None
    runtime_id: Optional[str] = None  # None = clear override (use org default)


class WorkflowResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: Optional[str] = None
    table_id: Optional[str] = None
    is_active: bool
    trigger_type: str
    trigger_config: dict[str, Any]
    cron_expression: Optional[str] = None
    flow_graph: Optional[dict[str, Any]] = None
    runtime_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Standalone trigger schemas ────────────────────────────────────────────────

class WorkflowTriggerCreate(BaseModel):
    name: Optional[str] = None
    trigger_type: str
    table_id: Optional[str] = None
    trigger_config: dict[str, Any] = {}
    cron_expression: Optional[str] = None
    is_active: bool = True
    runtime_id: Optional[str] = None
    concurrency_policy: str = "allow"  # allow | skip | replace
    depends_on_workflow_id: Optional[str] = None
    timeout_minutes: Optional[int] = None  # None = use global default
    initial_context: Optional[dict[str, Any]] = None


class WorkflowTriggerUpdate(BaseModel):
    name: Optional[str] = None
    trigger_type: Optional[str] = None
    table_id: Optional[str] = None
    trigger_config: Optional[dict[str, Any]] = None
    cron_expression: Optional[str] = None
    is_active: Optional[bool] = None
    runtime_id: Optional[str] = None
    concurrency_policy: Optional[str] = None
    depends_on_workflow_id: Optional[str] = None
    timeout_minutes: Optional[int] = None
    initial_context: Optional[dict[str, Any]] = None


class WorkflowTriggerResponse(BaseModel):
    id: str
    workflow_id: str
    name: Optional[str] = None
    trigger_type: str
    table_id: Optional[str] = None
    trigger_config: dict[str, Any]
    cron_expression: Optional[str] = None
    is_active: bool
    runtime_id: Optional[str] = None
    concurrency_policy: str
    depends_on_workflow_id: Optional[str] = None
    timeout_minutes: Optional[int] = None
    initial_context: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Graph-save schemas ────────────────────────────────────────────────────────

class WorkflowNodeIn(BaseModel):
    """A single node sent by the React Flow canvas when saving the graph."""
    id: str
    node_type: str  # trigger | action | if_else | switch | loop | end
    label: Optional[str] = None
    action_type: Optional[str] = None
    action_config: dict[str, Any] = {}
    next_step_id: Optional[str] = None
    branches: Optional[list[dict[str, Any]]] = None  # [{label, condition, next_step_id}]
    loop_config: Optional[dict[str, Any]] = None     # {items_field, item_var, body_step_id}
    position_x: float = 0.0
    position_y: float = 0.0


class GraphSaveRequest(BaseModel):
    """Full graph save — replaces all existing steps for the workflow."""
    nodes: list[WorkflowNodeIn]
    flow_graph: dict[str, Any]  # raw React Flow state (nodes + edges) for UI reconstruction


class WorkflowStepResponse(BaseModel):
    id: str
    workflow_id: str
    node_type: str
    label: Optional[str] = None
    action_type: Optional[str] = None
    action_config: dict[str, Any]
    next_step_id: Optional[str] = None
    branches: Optional[list[dict[str, Any]]] = None
    loop_config: Optional[dict[str, Any]] = None
    position_x: float
    position_y: float
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class WorkflowRunResponse(BaseModel):
    id: str
    workflow_id: str
    trigger_id: Optional[str] = None
    trigger_name: Optional[str] = None
    triggered_at: datetime
    trigger_type: str
    record_id: Optional[str] = None
    status: str  # success | failed | partial | stopped | pending_approval
    steps_total: int
    steps_succeeded: int
    error: Optional[str] = None
    duration_ms: Optional[int] = None

    model_config = {"from_attributes": True}

    @field_serializer("triggered_at")
    def _triggered_at(self, v: datetime) -> str | None:
        return _as_utc_iso(v)


class WorkflowRunWithNameResponse(WorkflowRunResponse):
    """WorkflowRun enriched with the parent workflow's name."""
    workflow_name: str


class WorkflowStepRunResponse(BaseModel):
    id: str
    run_id: str
    step_id: str
    step_order: int
    action_type: str
    status: str  # success | failed | skipped
    error: Optional[str] = None
    duration_ms: Optional[int] = None
    output: Optional[dict[str, Any]] = None
    logs: Optional[str] = None
    started_at: Optional[datetime] = None
    step_label: Optional[str] = None  # populated by join at query time

    model_config = {"from_attributes": True}

    @field_serializer("started_at")
    def _started_at(self, v: datetime | None) -> str | None:
        return _as_utc_iso(v)
