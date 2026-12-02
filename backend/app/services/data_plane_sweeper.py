"""Explicit replacement for the cross-plane `ON DELETE CASCADE`s.

Nineteen foreign keys used to reach from a data-plane table into the control
plane. Tier A (migration d001) lost six of them:

| lost constraint                              | on delete | replaced by            |
|----------------------------------------------|-----------|------------------------|
| `attachments.app_id` -> `apps.id`             | CASCADE   | `schedule_app`, `schedule_org` |
| `record_comments.table_id` -> `tables.id`     | CASCADE   | `schedule_table`, `schedule_app`, `schedule_org` |
| `audit_events.org_id` -> `orgs.id`            | CASCADE   | `schedule_org`         |
| `notifications.user_id` -> `users.id`         | CASCADE   | `schedule_user`        |
| `attachments.created_by` -> `users.id`        | SET NULL  | `schedule_user`        |
| `record_comments.user_id` -> `users.id`       | SET NULL  | `schedule_user`        |

Tier B (migration d002) lost thirteen more:

| lost constraint                                       | on delete | replaced by       |
|-------------------------------------------------------|-----------|-------------------|
| `workflow_runs.workflow_id` -> `workflows.id`          | CASCADE   | `schedule_workflow` |
| `workflow_approvals.workflow_id` -> `workflows.id`     | CASCADE   | `schedule_workflow` |
| `kb_documents.knowledge_base_id` -> `knowledge_bases.id` | CASCADE | `schedule_kb`     |
| `kb_chunks.knowledge_base_id` -> `knowledge_bases.id`  | CASCADE   | `schedule_kb`     |
| `kb_documents.app_id` -> `apps.id`                     | CASCADE   | `schedule_app`    |
| `kb_chunks.app_id` -> `apps.id`                        | CASCADE   | `schedule_app`    |
| `ai_chat_history.app_id` -> `apps.id`                  | CASCADE   | `schedule_app`    |
| `ai_build_logs.app_id` -> `apps.id`                    | CASCADE   | `schedule_app`    |
| `agent_chat_messages.agent_id` -> `agents.id`          | CASCADE   | `schedule_agent`  |
| `agent_chat_messages.app_id` -> `apps.id`              | SET NULL  | `schedule_app`    |
| `ai_chat_history.user_id` -> `users.id`                | CASCADE   | `schedule_user`   |
| `agent_chat_messages.user_id` -> `users.id`            | CASCADE   | `schedule_user`   |
| `kb_documents.created_by_user_id` -> `users.id`        | SET NULL  | `schedule_user`   |

Deleting an app used to reach Tier B *transitively* — `apps` cascaded into
`workflows`, `knowledge_bases` and `agents`, and each of those cascaded onward.
Those three parents are control-side and still cascade among themselves; what
is lost is only the last hop into the shard. So `schedule_app` resolves the
workflow, KB and agent ids of the app before they disappear, and sweeps by
them.

Once those tables live on a shard, Postgres cannot enforce any of it: the
parent row is in another database. `delete_app` documents its reliance on the
cascade, so losing it silently would leak rows on every app delete. This module
does the same work explicitly and is wired into the same call sites.

**It replicates today's behaviour exactly — no more.** Two things the cascade
never cleaned up are therefore still not cleaned up here:
`record_tombstones` (no FK, by design — deletion markers outlive their table)
and `notifications.app_id` (no FK). Widening deletion is a product decision,
not a side effect of moving storage, so it is deliberately not made here.
`blob_deletion_queue` is likewise never swept: its rows are the only remaining
pointer to an orphaned blob and must outlive the app that created them.
`workflow_step_runs`, `workflow_approvals.run_id` and `kb_chunks.document_id`
need no entry here at all — those FKs are intra-plane on the shard, so Postgres
still cascades them when the parent run or document goes.

Ordering
--------
Sweeps are *scheduled*, not executed inline, and run from `get_db` after the
control transaction has committed. That direction is deliberate. A sweep that
fails after the control commit leaks rows on the shard: invisible, harmless,
reclaimable. Sweeping first and then failing the control commit would delete
the data of an app that still exists, which is not recoverable. Deletes must
fail toward the leak.

The ids to delete are resolved at *schedule* time, while the control rows still
exist — afterwards there is no way to ask which tables an app owned.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)

_SWEEP_KEY = "_data_plane_sweeps"

# Deleting by a huge `IN (...)` list builds a statement Postgres has to re-plan
# from scratch — and this deployment forces `plan_cache_mode=force_custom_plan`
# for DDL safety, so there is no plan reuse to amortise it.
_CHUNK = 500


@dataclass
class _Sweep:
    """One org's worth of deletions, to run on that org's shard."""

    org_id: str
    app_ids: list[str] = field(default_factory=list)
    table_ids: list[str] = field(default_factory=list)
    # Tier B parents. Resolved at schedule time, while the control rows that
    # name them still exist.
    workflow_ids: list[str] = field(default_factory=list)
    kb_ids: list[str] = field(default_factory=list)
    agent_ids: list[str] = field(default_factory=list)
    # Org-wide audit purge — only an org delete does this.
    purge_audit: bool = False


@dataclass
class _UserSweep:
    """A user's rows, which span every shard — users are global."""

    user_id: str


def _chunks(values: list[str]):
    for i in range(0, len(values), _CHUNK):
        yield values[i:i + _CHUNK]


class DataPlaneSweeper:
    """Schedules data-plane cleanup on the control session. `db` is CONTROL."""

    def __init__(self, db: AsyncSession):
        self.db = db

    def _queue(self, item) -> None:
        self.db.info.setdefault(_SWEEP_KEY, []).append(item)

    async def schedule_table(self, org_id: str, table_id: str) -> None:
        """Replaces `record_comments.table_id` -> `tables.id` CASCADE."""
        self._queue(_Sweep(org_id=org_id, table_ids=[table_id]))

    async def schedule_workflow(self, org_id: str, workflow_id: str) -> None:
        """Replaces `workflow_runs.workflow_id` -> `workflows.id` CASCADE.

        `workflow_step_runs` and `workflow_approvals.run_id` still cascade from
        `workflow_runs` on the shard, so deleting the runs is enough for them.
        """
        self._queue(_Sweep(org_id=org_id, workflow_ids=[workflow_id]))

    async def schedule_kb(self, org_id: str, kb_id: str) -> None:
        """Replaces the `knowledge_bases.id` cascade into documents and chunks."""
        self._queue(_Sweep(org_id=org_id, kb_ids=[kb_id]))

    async def schedule_agent(self, org_id: str, agent_id: str) -> None:
        """Replaces `agent_chat_messages.agent_id` -> `agents.id` CASCADE."""
        self._queue(_Sweep(org_id=org_id, agent_ids=[agent_id]))

    async def schedule_app(self, org_id: str, app_id: str) -> None:
        """Replaces the app cascade, direct and transitive.

        Direct: attachments, kb rows, AI history and build logs all carry
        `app_id`. Transitive: `apps` cascaded into `workflows`,
        `knowledge_bases` and `agents`, and each of those cascaded onward into
        the shard. Those ids are read here, before the control cascade removes
        the rows that name them — afterwards there is no way to ask which
        workflows an app owned.

        Record comments are deliberately NOT swept. Tables belong to the org and
        survive the app (see `AppService.delete_app`), so their comments have to
        survive with them — the table is still there and still readable by
        whatever else in the org uses it. Sweeping them would delete the
        discussion attached to live data.
        """
        workflow_ids = (await self.db.execute(
            text("SELECT id FROM workflows WHERE app_id = :a"), {"a": app_id}
        )).scalars().all()
        kb_ids = (await self.db.execute(
            text("SELECT id FROM knowledge_bases WHERE app_id = :a"), {"a": app_id}
        )).scalars().all()
        agent_ids = (await self.db.execute(
            text("SELECT id FROM agents WHERE app_id = :a"), {"a": app_id}
        )).scalars().all()
        self._queue(_Sweep(
            org_id=org_id,
            app_ids=[app_id],
            workflow_ids=list(workflow_ids),
            kb_ids=list(kb_ids),
            agent_ids=list(agent_ids),
        ))

    async def schedule_org(self, org_id: str) -> None:
        """Replaces the org cascade, including its transitive reach through apps.

        The Tier B parents are resolved by joining through `apps` rather than
        by an org column, because only `knowledge_bases` has one. A KB whose
        app is already deleted is still caught: it is read by `org_id` as well.
        """
        app_ids = (await self.db.execute(
            text("SELECT id FROM apps WHERE org_id = :o"), {"o": org_id}
        )).scalars().all()
        table_ids = (await self.db.execute(
            text("SELECT id FROM tables WHERE org_id = :o"), {"o": org_id}
        )).scalars().all()
        workflow_ids = (await self.db.execute(
            text("SELECT w.id FROM workflows w JOIN apps a ON a.id = w.app_id "
                 "WHERE a.org_id = :o"), {"o": org_id}
        )).scalars().all()
        kb_ids = (await self.db.execute(
            text("SELECT id FROM knowledge_bases WHERE org_id = :o"), {"o": org_id}
        )).scalars().all()
        agent_ids = (await self.db.execute(
            text("SELECT g.id FROM agents g JOIN apps a ON a.id = g.app_id "
                 "WHERE a.org_id = :o"), {"o": org_id}
        )).scalars().all()
        self._queue(_Sweep(
            org_id=org_id,
            app_ids=list(app_ids),
            table_ids=list(table_ids),
            workflow_ids=list(workflow_ids),
            kb_ids=list(kb_ids),
            agent_ids=list(agent_ids),
            purge_audit=True,
        ))

    async def schedule_user(self, user_id: str) -> None:
        """Replaces the three user FKs. Runs on every shard, not one.

        A user belongs to no single org, so there is no org to route by. Shard
        count is a small configured number, so the fan-out is bounded.
        """
        self._queue(_UserSweep(user_id=user_id))


# ── Execution (called from get_db, after commit) ─────────────────────────────

async def _run_org_sweep(session: AsyncSession, sweep: _Sweep) -> None:
    for table_chunk in _chunks(sweep.table_ids):
        # parent_id's self-FK is intra-plane and still cascades the replies.
        await session.execute(
            text("DELETE FROM record_comments WHERE table_id = ANY(:ids)"),
            {"ids": table_chunk},
        )

    # ── Tier B ───────────────────────────────────────────────────────────────
    for wf_chunk in _chunks(sweep.workflow_ids):
        # Cascades to workflow_step_runs and workflow_approvals on the shard.
        await session.execute(
            text("DELETE FROM workflow_runs WHERE workflow_id = ANY(:ids)"),
            {"ids": wf_chunk},
        )
        # Approvals also had their own FK to `workflows`. A pending approval
        # cannot outlive its run today (`run_id` is NOT NULL and cascades), so
        # this normally deletes nothing — it is here so that trimming run
        # history can never strand an approval.
        await session.execute(
            text("DELETE FROM workflow_approvals WHERE workflow_id = ANY(:ids)"),
            {"ids": wf_chunk},
        )
    for kb_chunk in _chunks(sweep.kb_ids):
        await session.execute(
            text("DELETE FROM kb_chunks WHERE knowledge_base_id = ANY(:ids)"),
            {"ids": kb_chunk},
        )
        await session.execute(
            text("DELETE FROM kb_documents WHERE knowledge_base_id = ANY(:ids)"),
            {"ids": kb_chunk},
        )
    for agent_chunk in _chunks(sweep.agent_ids):
        await session.execute(
            text("DELETE FROM agent_chat_messages WHERE agent_id = ANY(:ids)"),
            {"ids": agent_chunk},
        )
    for app_chunk in _chunks(sweep.app_ids):
        await session.execute(
            text("DELETE FROM kb_chunks WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )
        await session.execute(
            text("DELETE FROM kb_documents WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )
        await session.execute(
            text("DELETE FROM ai_chat_history WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )
        await session.execute(
            text("DELETE FROM ai_build_logs WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )
        # SET NULL, not DELETE: this FK was `ON DELETE SET NULL`. A system
        # agent's conversation is keyed on the agent, not the app, and losing
        # the app only loses the scoping. Runs after the agent_id delete above,
        # so it only touches conversations that survive.
        await session.execute(
            text("UPDATE agent_chat_messages SET app_id = NULL WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )

    # ── Tier A, last ─────────────────────────────────────────────────────────
    # After kb_documents, on purpose: `kb_documents.source_attachment_id` ->
    # `attachments.id` is ON DELETE SET NULL and both ends are now on the
    # shard, so deleting attachments first would rewrite rows about to be
    # deleted anyway.
    for app_chunk in _chunks(sweep.app_ids):
        await session.execute(
            text("DELETE FROM attachments WHERE app_id = ANY(:ids)"),
            {"ids": app_chunk},
        )
    if sweep.purge_audit:
        await session.execute(
            text("DELETE FROM audit_events WHERE org_id = :o"), {"o": sweep.org_id}
        )


async def _run_user_sweep(session: AsyncSession, user_id: str) -> None:
    await session.execute(
        text("DELETE FROM notifications WHERE user_id = :u"), {"u": user_id}
    )
    await session.execute(
        text("DELETE FROM ai_chat_history WHERE user_id = :u"), {"u": user_id}
    )
    await session.execute(
        text("DELETE FROM agent_chat_messages WHERE user_id = :u"), {"u": user_id}
    )
    await session.execute(
        text("UPDATE attachments SET created_by = NULL WHERE created_by = :u"), {"u": user_id}
    )
    await session.execute(
        text("UPDATE record_comments SET user_id = NULL WHERE user_id = :u"), {"u": user_id}
    )
    await session.execute(
        text("UPDATE kb_documents SET created_by_user_id = NULL WHERE created_by_user_id = :u"),
        {"u": user_id},
    )


async def run_pending_sweeps(session: AsyncSession) -> None:
    """Execute everything scheduled on `session`. Call AFTER its commit.

    Never raises. The control transaction is already durable by this point, so
    turning a cleanup failure into a 500 would report a delete as failed that
    in fact succeeded. What is left behind is logged loudly enough to be
    reclaimed.
    """
    pending = session.info.pop(_SWEEP_KEY, None)
    if not pending:
        return

    # Imported here, not at module scope: app/db/routing.py imports
    # app/db/session.py, which is what calls this function.
    from app.db.routing import data_session_for_org, sessionmaker_for_shard
    from app.core.config import settings

    for item in pending:
        try:
            if isinstance(item, _UserSweep):
                for shard_id in sorted(settings.shard_dsns):
                    async with sessionmaker_for_shard(shard_id)() as data_db:
                        await _run_user_sweep(data_db, item.user_id)
                        await data_db.commit()
            else:
                async with data_session_for_org(session, item.org_id) as data_db:
                    await _run_org_sweep(data_db, item)
        except Exception:
            log.error(
                "data-plane sweep failed; rows are orphaned on the shard and must "
                "be reclaimed manually: %r", item, exc_info=True,
            )
