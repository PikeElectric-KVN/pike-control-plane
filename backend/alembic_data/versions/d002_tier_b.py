"""data-plane: Tier B — the tables that grow with ACTIVITY

Phase 6 of the per-org-database plan. Tier A (d001) moved the tables that grow
with records; this moves the ones that grow with what the org *does*: every
workflow execution, every AI turn, every indexed document.

Created here, at the shape the control history has them in at revision 196:

    workflow_runs, workflow_step_runs, workflow_approvals,
    kb_documents, kb_chunks, ai_chat_history, ai_build_logs,
    agent_chat_messages

NOT created here — `tool_test_jobs`
-----------------------------------
The plan lists it under Tier B. It stays in the control database, for the same
reason `workflow_queue` does, and the reason is in `tool_test_service.claim_jobs`:
it is a `FOR UPDATE SKIP LOCKED` work queue drained by an external runtime
polling `WHERE runtime_id = :rid`, and `runtimes.org_id` is NULLABLE — a global
runtime serves every org. Moving the queue would turn one claim per poll into
one claim per shard per poll, and would make a global runtime's claim
non-atomic across shards: it could take a job on shard 0 and miss the older one
on shard 1, so "oldest pending first" would stop being true.

It also fails the cut line the plan draws. Tier B is "grows with activity";
`tool_test_jobs` grows with *concurrent* activity and drains — a queue depth,
not a history. Its rows are transient where every table above is permanent.

The cost of leaving it is real and bounded: `context_snapshot` /
`record_snapshot` hold record data, so record-shaped bytes stay in the control
database for the lifetime of a job. That is a retention question, not a
scaling one, and the answer is to shorten the retention rather than to shard a
queue.

Cross-plane foreign keys, dropped
---------------------------------
Thirteen of the nineteen FKs on these tables reach into the control plane and
cannot survive:

| constraint                                  | on delete | replaced by         |
|---------------------------------------------|-----------|---------------------|
| `workflow_runs.workflow_id` -> `workflows`   | CASCADE   | `schedule_workflow` |
| `workflow_approvals.workflow_id` -> `workflows` | CASCADE | `schedule_workflow` |
| `kb_documents.knowledge_base_id` -> `knowledge_bases` | CASCADE | `schedule_kb` |
| `kb_chunks.knowledge_base_id` -> `knowledge_bases`    | CASCADE | `schedule_kb` |
| `kb_documents.app_id` -> `apps`              | CASCADE   | `schedule_app`      |
| `kb_chunks.app_id` -> `apps`                 | CASCADE   | `schedule_app`      |
| `ai_chat_history.app_id` -> `apps`           | CASCADE   | `schedule_app`      |
| `ai_build_logs.app_id` -> `apps`             | CASCADE   | `schedule_app`      |
| `agent_chat_messages.agent_id` -> `agents`   | CASCADE   | `schedule_agent`    |
| `agent_chat_messages.app_id` -> `apps`       | SET NULL  | `schedule_app`      |
| `ai_chat_history.user_id` -> `users`         | CASCADE   | `schedule_user`     |
| `agent_chat_messages.user_id` -> `users`     | CASCADE   | `schedule_user`     |
| `kb_documents.created_by_user_id` -> `users` | SET NULL  | `schedule_user`     |

`DataPlaneSweeper` gains the matching methods in the same change as this
migration, never after. The columns keep their values, their types and their
indexes; only the constraint goes.

Four FKs survive, because both ends land on the shard:

    workflow_step_runs.run_id  -> workflow_runs.id  ON DELETE CASCADE
    workflow_approvals.run_id  -> workflow_runs.id  ON DELETE CASCADE
    kb_chunks.document_id      -> kb_documents.id   ON DELETE CASCADE
    kb_documents.source_attachment_id -> attachments.id ON DELETE SET NULL

That last one is the FK migration 196 had to drop from the control database:
`kb_documents` was still control-side then while `attachments` had already
moved, so the constraint spanned two databases for exactly one phase. Both ends
are here now, so it is restored — and this is the only place it exists, since
196 left the control column unconstrained on its way out.

pgvector
--------
`kb_chunks.embedding` needs the `vector` extension and its HNSW index on every
shard, not just the control database. `CREATE EXTENSION` requires a superuser
or `azure_pg_admin` on Azure Flexible Server; provisioning a shard without it
fails here rather than at the first retrieval query.

Revision ID: d002
Revises: d001
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision: str = "d002"
down_revision: Union[str, None] = "d001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen here rather than imported from app.models.kb_chunk: a migration is a
# snapshot of a past shape, and must not change when the model changes. The
# control history does the same thing at revision 138.
EMBEDDING_DIM = 1536


def upgrade() -> None:
    # ── workflow_runs ────────────────────────────────────────────────────────
    # One row per execution. `workflow_id` loses its cascade into `workflows`.
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("workflow_id", sa.String(length=36), nullable=False),
        sa.Column("trigger_id", sa.String(length=36), nullable=True),
        sa.Column("triggered_at", sa.DateTime(), nullable=False),
        sa.Column("trigger_type", sa.String(length=50), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("steps_total", sa.Integer(), nullable=False),
        sa.Column("steps_succeeded", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )
    op.create_index("ix_workflow_runs_workflow_id", "workflow_runs", ["workflow_id"])
    op.create_index("ix_workflow_runs_trigger_id", "workflow_runs", ["trigger_id"])
    # The run-history query is "this workflow's runs, newest first", and the
    # stuck-run sweep is "status = running, oldest first". Both were served by
    # these two in the control database; keep them identical.
    op.create_index("ix_workflow_runs_triggered_at", "workflow_runs", ["triggered_at"])

    # ── workflow_step_runs ───────────────────────────────────────────────────
    # Per-step drill-down. `run_id` keeps its cascade: both ends are here.
    op.create_table(
        "workflow_step_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "run_id", sa.String(length=36),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False,
        ),
        # No FK by design, and it predates the split: a step can be deleted
        # from the workflow while its history stays.
        sa.Column("step_id", sa.String(length=36), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("logs", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_workflow_step_runs_run_id", "workflow_step_runs", ["run_id"])

    # ── workflow_approvals ───────────────────────────────────────────────────
    # A paused run: the snapshot needed to resume it once a human decides.
    op.create_table(
        "workflow_approvals",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("workflow_id", sa.String(length=36), nullable=False),
        sa.Column(
            "run_id", sa.String(length=36),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("step_id", sa.String(length=36), nullable=False),
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("record_id", sa.String(length=36), nullable=True),
        sa.Column("record_snapshot", sa.JSON(), nullable=True),
        sa.Column("context_snapshot", sa.JSON(), nullable=True),
        sa.Column("remaining_step_ids", sa.JSON(), nullable=True),
        sa.Column("approver_user_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False,
                  server_default="pending"),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_workflow_approvals_workflow_id", "workflow_approvals", ["workflow_id"])
    op.create_index("ix_workflow_approvals_run_id", "workflow_approvals", ["run_id"])
    op.create_index("ix_workflow_approvals_app_id", "workflow_approvals", ["app_id"])

    # ── kb_documents ─────────────────────────────────────────────────────────
    # `source_attachment_id` -> `attachments.id` is restored here: 196 dropped
    # it from the control database because `attachments` had already moved.
    op.create_table(
        "kb_documents",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("app_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("source_type", sa.String(length=16), nullable=False),
        sa.Column("source_filename", sa.String(length=512), nullable=True),
        sa.Column("mime_type", sa.String(length=128), nullable=True),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "source_attachment_id", sa.String(length=36),
            sa.ForeignKey("attachments.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("chunking", sa.String(length=16), nullable=False, server_default="auto"),
    )
    op.create_index("ix_kb_documents_knowledge_base_id", "kb_documents", ["knowledge_base_id"])
    op.create_index("ix_kb_documents_app_id", "kb_documents", ["app_id"])
    op.create_index("ix_kb_documents_status", "kb_documents", ["status"])
    op.create_index("ix_kb_documents_source_attachment_id", "kb_documents",
                    ["source_attachment_id"])

    # ── kb_chunks ────────────────────────────────────────────────────────────
    # Fails loudly here if the shard's server has no pgvector, rather than at
    # the first retrieval query in production.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "document_id", sa.String(length=36),
            sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("knowledge_base_id", sa.String(length=36), nullable=False),
        sa.Column("app_id", sa.String(length=36), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=True),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("embed_text", sa.Text(), nullable=True),
    )
    op.create_index("ix_kb_chunks_document_id", "kb_chunks", ["document_id"])
    op.create_index("ix_kb_chunks_knowledge_base_id", "kb_chunks", ["knowledge_base_id"])
    # The retrieval query hard-filters on app_id before the vector search.
    op.create_index("ix_kb_chunks_app_id", "kb_chunks", ["app_id"])
    op.execute(
        "CREATE INDEX ix_kb_chunks_embedding_hnsw ON kb_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )

    # ── ai_chat_history ──────────────────────────────────────────────────────
    op.create_table(
        "ai_chat_history",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("app_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("ai_response", sa.JSON(), nullable=False),
        sa.Column("execution_result", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("session_id", sa.String(length=36), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("max_tokens", sa.Integer(), nullable=True),
    )
    op.create_index("ix_ai_chat_history_app_id", "ai_chat_history", ["app_id"])
    op.create_index("ix_ai_chat_history_user_id", "ai_chat_history", ["user_id"])
    op.create_index("ix_ai_chat_history_session_id", "ai_chat_history", ["session_id"])

    # ── ai_build_logs ────────────────────────────────────────────────────────
    op.create_table(
        "ai_build_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("app_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        sa.Column("plan", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ai_build_logs_app_id", "ai_build_logs", ["app_id"])

    # ── agent_chat_messages ──────────────────────────────────────────────────
    op.create_table(
        "agent_chat_messages",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("agent_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("tool_calls", sa.JSON(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("session_id", sa.String(length=36), nullable=True),
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("visibility", sa.String(length=16), nullable=False,
                  server_default="private"),
    )
    op.create_index("ix_agent_chat_messages_agent_id", "agent_chat_messages", ["agent_id"])
    op.create_index("ix_agent_chat_messages_user_id", "agent_chat_messages", ["user_id"])
    op.create_index("ix_agent_chat_messages_app_id", "agent_chat_messages", ["app_id"])
    op.create_index("ix_agent_chat_messages_session_id", "agent_chat_messages", ["session_id"])
    op.create_index("ix_agent_chat_messages_created_at", "agent_chat_messages", ["created_at"])
    # The two composite lookups the chat actually issues: private history is
    # keyed on (agent, user, time); shared history on (agent, app, session).
    op.create_index("ix_agent_chat_messages_agent_user_time", "agent_chat_messages",
                    ["agent_id", "user_id", "created_at"])
    op.create_index("ix_agent_chat_shared_lookup", "agent_chat_messages",
                    ["agent_id", "app_id", "session_id"])


def downgrade() -> None:
    # Children before parents: kb_chunks -> kb_documents, and both
    # workflow_step_runs and workflow_approvals -> workflow_runs.
    op.drop_table("agent_chat_messages")
    op.drop_table("ai_build_logs")
    op.drop_table("ai_chat_history")
    op.drop_table("kb_chunks")
    op.drop_table("kb_documents")
    op.drop_table("workflow_approvals")
    op.drop_table("workflow_step_runs")
    op.drop_table("workflow_runs")
    # The `vector` extension stays installed. Dropping it would take any other
    # vector column on this shard with it, and it is harmless when unused.
