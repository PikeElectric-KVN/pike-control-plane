"""drop the Tier B row tables from the CONTROL database

Phase 6's half of what migration 196 did for Tier A, and it exists for exactly
the same reason: until it runs, both planes have these eight tables, so a
statement that should have gone to the org's shard lands on the empty control
copy and reports "this app has no workflow runs" instead of failing.

    workflow_runs, workflow_step_runs, workflow_approvals,
    kb_documents, kb_chunks, ai_chat_history, ai_build_logs,
    agent_chat_messages

`tool_test_jobs` is NOT in that list. It stays in the control database — see
the header of `alembic_data/versions/d002_tier_b.py` for why. A migration that
dropped it would break every runtime's claim poll.

WHEN TO RUN IT
--------------
Only after every org's Tier B rows have been moved and soaked. Before that
these are not stale duplicates: they are the live workflow history, KB index
and chat transcript, and dropping them destroys all three.

The guard structure is identical to 196 and is there for the same reason —
every replica runs `alembic upgrade head` on boot, so this can neither
unconditionally drop nor unconditionally raise:

* `DROP_CONTROL_TIER_B` is false by default; the migration logs and returns,
  and the revision stamps as applied.
* With the flag set it re-checks that no org is still routed to the control
  database and that the tables are empty, and REFUSES on either.

To run it after it has already stamped as a no-op — the normal case, since the
flag is set long after the deploy that shipped this file:

    DROP_CONTROL_TIER_B=true alembic downgrade 196 && \\
    DROP_CONTROL_TIER_B=true alembic upgrade 197

The downgrade recreates the eight tables EMPTY, schema only. One thing it
cannot restore is `kb_documents.source_attachment_id -> attachments.id`:
migration 196 dropped that FK on its way out and `attachments` is not in this
database any more, so there is nothing to point at. The column and its values
come back; the constraint does not, and it now lives on the shard where both
ends are (d002).

Revision ID: 197
Revises: 196
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision: str = "197"
down_revision: Union[str, None] = "196"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")

# Children before parents. Unlike Tier A this order is LOAD-BEARING: three FKs
# are internal to the set (`workflow_step_runs.run_id` and
# `workflow_approvals.run_id` -> `workflow_runs`, `kb_chunks.document_id` ->
# `kb_documents`), so dropping a parent first fails.
_TIER_B = (
    "agent_chat_messages",
    "ai_build_logs",
    "ai_chat_history",
    "kb_chunks",
    "kb_documents",
    "workflow_approvals",
    "workflow_step_runs",
    "workflow_runs",
)

EMBEDDING_DIM = 1536


def _orgs_still_on_the_control_database(conn) -> list[str]:
    """Shard ids in use by at least one org that resolve to THIS database.

    Same check as 196, repeated rather than imported: a migration module whose
    behaviour depends on a sibling revision file is a migration that changes
    when that sibling is edited.
    """
    from app.core.config import settings
    from app.db.routing import is_control_shard

    rows = conn.execute(
        sa.text("SELECT DISTINCT COALESCE(shard_id, :d) FROM orgs"),
        {"d": settings.DEFAULT_SHARD_ID},
    ).scalars().all()
    return sorted(s for s in rows if s and is_control_shard(s))


def _drop_inbound_fks(conn) -> None:
    """Drop foreign keys pointing INTO Tier B from tables that are staying.

    There are none today — nothing outside this set references it, and the one
    FK that ever crossed into it (`kb_documents.source_attachment_id`) points
    the other way and was already dropped by 196. This runs anyway, from
    `pg_constraint`, so that a constraint added between this file being written
    and being run is dropped and logged rather than failing the drop halfway.
    """
    rows = conn.execute(
        sa.text(
            "SELECT conname, conrelid::regclass::text AS child "
            "FROM pg_constraint "
            "WHERE contype = 'f' "
            "  AND confrelid::regclass::text = ANY(:tables) "
            "  AND conrelid::regclass::text <> ALL(:tables)"
        ),
        {"tables": list(_TIER_B)},
    ).all()
    for conname, child in rows:
        log.warning("197: dropping cross-plane FK %s on %s", conname, child)
        conn.execute(sa.text(f'ALTER TABLE {child} DROP CONSTRAINT "{conname}"'))


def _non_empty(conn) -> dict[str, int]:
    """Row counts for any Tier B table that still holds data."""
    counts: dict[str, int] = {}
    for table in _TIER_B:
        exists = conn.execute(
            sa.text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}
        ).scalar()
        if not exists:
            continue
        n = conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
        if n:
            counts[table] = n
    return counts


def drop_control_tier_b(conn) -> None:
    """Drop the Tier B tables and any FKs into them. No guards, no flag.

    Split out for the QA harness, exactly as `drop_control_tier_a` is: the
    harness builds its schema with `create_all` and has no Alembic history to
    run, so it calls this to reproduce the post-197 world. Sharing the code is
    what stops the harness's idea of "Tier B" from drifting away from the
    migration's.
    """
    _drop_inbound_fks(conn)
    for table in _TIER_B:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {table}"))


def upgrade() -> None:
    from app.core.config import settings

    if not settings.DROP_CONTROL_TIER_B:
        log.warning(
            "197: skipping the Tier B drop — DROP_CONTROL_TIER_B is not set. The "
            "control database keeps workflow_runs/workflow_step_runs/"
            "workflow_approvals/kb_documents/kb_chunks/ai_chat_history/"
            "ai_build_logs/agent_chat_messages, so a mis-routed query still reads "
            "an empty table instead of failing. Set the flag once every org's "
            "Tier B rows are moved and soaked; see this file's header for how to "
            "re-run after this no-op has stamped."
        )
        return

    conn = op.get_bind()

    stranded = _orgs_still_on_the_control_database(conn)
    if stranded:
        raise RuntimeError(
            "197: refusing to drop the Tier B tables — orgs are still routed to "
            f"the control database via shard(s) {stranded}. Their workflow history, "
            "knowledge bases and chat transcripts live in the tables this migration "
            "drops. Move those orgs with scripts/move_org.py first."
        )

    remaining = _non_empty(conn)
    if remaining:
        raise RuntimeError(
            "197: refusing to drop the Tier B tables — they still hold rows: "
            f"{remaining}. Every org appears to be moved, so this is almost "
            "certainly a missing `move_org.py purge-source` for one of them, or "
            "rows written here after the move by a code path that is not routed. "
            "Find out which before dropping: these counts are the only remaining "
            "record that the data existed."
        )

    drop_control_tier_b(conn)
    log.warning(
        "197: dropped %d Tier B tables from the control database. A mis-routed "
        "workflow/KB/AI query now raises UndefinedTable instead of returning an "
        "empty result.", len(_TIER_B),
    )


def downgrade() -> None:
    """Recreate the eight tables EMPTY, at their pre-197 control shape.

    No-ops when they are still present, which is the case whenever `upgrade`
    skipped — a downgrade must not fail on a deployment that never sharded.

    Cross-plane FKs are NOT restored (`workflows`, `apps`, `agents`, `users`,
    `knowledge_bases` are all still here, but re-adding those constraints would
    fail validation against rows whose parents were deleted while the data was
    on a shard). Neither is `kb_documents.source_attachment_id` — `attachments`
    left in 196. The three FKs internal to the set come back, since both ends
    are recreated here.
    """
    conn = op.get_bind()
    if conn.execute(
        sa.text("SELECT to_regclass('public.workflow_runs') IS NOT NULL")
    ).scalar():
        log.warning("197: downgrade is a no-op — the Tier B tables are still present.")
        return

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
    op.create_index("ix_workflow_runs_triggered_at", "workflow_runs", ["triggered_at"])

    op.create_table(
        "workflow_step_runs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "run_id", sa.String(length=36),
            sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False,
        ),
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
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_workflow_approvals_workflow_id", "workflow_approvals", ["workflow_id"])
    op.create_index("ix_workflow_approvals_run_id", "workflow_approvals", ["run_id"])
    op.create_index("ix_workflow_approvals_app_id", "workflow_approvals", ["app_id"])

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
        sa.Column("source_attachment_id", sa.String(length=36), nullable=True),
        sa.Column("chunking", sa.String(length=16), nullable=False, server_default="auto"),
    )
    op.create_index("ix_kb_documents_knowledge_base_id", "kb_documents", ["knowledge_base_id"])
    op.create_index("ix_kb_documents_app_id", "kb_documents", ["app_id"])
    op.create_index("ix_kb_documents_status", "kb_documents", ["status"])
    op.create_index("ix_kb_documents_source_attachment_id", "kb_documents",
                    ["source_attachment_id"])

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
    op.create_index("ix_kb_chunks_app_id", "kb_chunks", ["app_id"])
    op.execute(
        "CREATE INDEX ix_kb_chunks_embedding_hnsw ON kb_chunks "
        "USING hnsw (embedding vector_cosine_ops)"
    )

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
        sa.Column("visibility", sa.String(length=16), nullable=False, server_default="private"),
    )
    op.create_index("ix_agent_chat_messages_agent_id", "agent_chat_messages", ["agent_id"])
    op.create_index("ix_agent_chat_messages_user_id", "agent_chat_messages", ["user_id"])
    op.create_index("ix_agent_chat_messages_app_id", "agent_chat_messages", ["app_id"])
    op.create_index("ix_agent_chat_messages_session_id", "agent_chat_messages", ["session_id"])
    op.create_index("ix_agent_chat_messages_created_at", "agent_chat_messages", ["created_at"])
    op.create_index("ix_agent_chat_messages_agent_user_time", "agent_chat_messages",
                    ["agent_id", "user_id", "created_at"])
    op.create_index("ix_agent_chat_shared_lookup", "agent_chat_messages",
                    ["agent_id", "app_id", "session_id"])
