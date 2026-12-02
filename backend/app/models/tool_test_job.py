import uuid
from datetime import datetime
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class ToolTestJob(Base):
    """A queued request to run a tool's code on a runtime, claimed and executed
    locally by that runtime which then posts the result back.

    `purpose` distinguishes who is waiting and what happens on result:
      - 'test'     → the Test Tool panel; the frontend polls GET /tool-tests/{id}.
      - 'workflow' → a Run Tool node offloaded mid-workflow; the result resumes
                     the suspended workflow run (uses the resume_* columns).
      - 'agent'    → a user-tool call inside an agent loop; the backend
                     block-polls this row for the result.

    Status transitions: pending → running → done | failed | timeout.
    """
    __tablename__ = "tool_test_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    # Nullable: workflow Python-step jobs (exec_mode='python') aren't tied to a tool.
    tool_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("tools.id", ondelete="CASCADE"), nullable=True, index=True)
    # Runtime that must claim the job; NULL = anyone (in-process embedded worker handles it)
    runtime_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    purpose: Mapped[str] = mapped_column(String(20), nullable=False, default="test", index=True)
    # 'tool'  → run code with input/secrets, return a result value
    # 'python'→ run a workflow Python step with record/context, return them mutated
    exec_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="tool")
    code: Mapped[str] = mapped_column(Text, nullable=False, default="")
    input: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    requested_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    logs: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Workflow-resume state (purpose='workflow' only): where to continue the run
    # and the snapshot needed to do so. Mirrors WorkflowApproval's pause record.
    # 64, not 36: a single-step test from the workflow builder runs under a
    # `test-<uuid>` id (41 chars, see routes/workflows.py) so it is never
    # mistaken for a real run — at 36 every offloaded step test failed to save.
    run_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    workflow_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resume_step_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    context_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    record_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # purpose='workflow': resuming the run from the result. The lease is set
    # when a resume claims the job (so a retried result or the recovery sweep
    # can't resume it twice) and renewed while it runs; `resumed_at` once it's
    # done. See `ToolTestService.recover_workflow_jobs`.
    resume_lease_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resumed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
