import uuid
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class Workflow(Base, TimestampMixin):
    __tablename__ = "workflows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Legacy single-trigger fields kept for backwards compatibility
    table_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("tables.id", ondelete="SET NULL"), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(50), nullable=False, default="manual")
    trigger_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    cron_expression: Mapped[str | None] = mapped_column(String(100), nullable=True)
    flow_graph: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    runtime_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class WorkflowTrigger(Base, TimestampMixin):
    """Standalone trigger — multiple triggers can fire the same workflow."""
    __tablename__ = "workflow_triggers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id: Mapped[str] = mapped_column(String(36), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    trigger_type: Mapped[str] = mapped_column(String(50), nullable=False)  # record_created|record_updated|record_deleted|scheduled|manual
    table_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    trigger_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    cron_expression: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    runtime_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # allow | skip | replace
    concurrency_policy: Mapped[str] = mapped_column(String(20), nullable=False, default="allow")
    # Only fire if this workflow's last run succeeded
    depends_on_workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Auto-cancel runs that exceed this duration. None = use global WORKFLOW_RUN_TIMEOUT_MINUTES
    timeout_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # JSON dict merged into context before the workflow starts
    initial_context: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class WorkflowStep(Base, TimestampMixin):
    __tablename__ = "workflow_steps"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id: Mapped[str] = mapped_column(String(36), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    node_type: Mapped[str] = mapped_column(String(50), nullable=False, default="action")  # trigger|action|if_else|switch|loop|end
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    action_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    next_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # default next node in graph
    branches: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [{label, condition, next_step_id}]
    loop_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {items_field, item_var, body_step_id}
    position_x: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    position_y: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class WorkflowRun(Base):
    """One row per workflow execution — written by the engine after each fire."""
    __tablename__ = "workflow_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    workflow_id: Mapped[str] = mapped_column(String(36), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    triggered_at: Mapped[str] = mapped_column(DateTime, nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(50), nullable=False)
    record_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)  # success | failed | partial | stopped | pending_approval
    steps_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    steps_succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
