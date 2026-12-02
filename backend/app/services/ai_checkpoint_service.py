"""Snapshots of AI-authored page code, taken automatically before a build.

An AI build OVERWRITES a page's html/css/js in place. Until this existed the
previous version was simply gone: `ai_checkpoints` was only ever written by an
explicit user click, a dashboard that has never been published has no
`published_*` column to fall back on, and the generator itself keeps no history.
So a refine that came back worse than what it replaced — which is routine with a
model in the loop — had nothing to roll back to.

Every path that regenerates existing content now records the OLD content here
first, so the restore list in the page and section builders is populated whether
or not anyone thought to press the button beforehand.

Deliberately not recorded:

* **First builds.** There is nothing to lose, and a checkpoint of an empty page
  is noise in a list capped at `MAX_CHECKPOINTS`. `record` no-ops on empty
  content rather than making every caller test for it.
* **Builds with no identifiable actor.** `user_id` is part of the lookup key, so
  a checkpoint saved against a placeholder would never be listed for anyone —
  storage with no recovery value.
"""
from __future__ import annotations

import copy
from typing import Any

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_checkpoint import AICheckpoint

logger = structlog.get_logger()

#: Per (app, user, resource). Oldest are evicted first.
MAX_CHECKPOINTS = 20

#: Keys that hold actual page code. Chat transcript and the prompt ride along in
#: the same dict but are not, on their own, something worth restoring.
_CODE_KEYS = ("html", "css", "js")


def has_code(content: dict[str, Any] | None) -> bool:
    """True when `content` holds page code worth being able to go back to."""
    return bool(content) and any((content or {}).get(k) for k in _CODE_KEYS)


def label_for(prompt: str | None, *, limit: int = 80) -> str:
    """A label naming the build this snapshot precedes.

    Phrased as "Before ..." because the content stored is the state the build is
    about to replace — the user is looking for what things were like before the
    change they regret, not for the change itself.
    """
    text = " ".join((prompt or "").split())
    if not text:
        return "Before AI build"
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return f'Before: "{text}"'


async def record(
    db: AsyncSession,
    *,
    app_id: str,
    user_id: str | None,
    resource_type: str,
    resource_id: str,
    label: str,
    content: dict[str, Any] | None,
) -> AICheckpoint | None:
    """Store `content` as a restore point. Returns None when nothing was stored.

    Safe to call unconditionally before any overwrite: the empty-content and
    missing-actor cases are filtered here so call sites stay a single line.

    The content is deep-copied. Callers pass the live ORM-attached dict, which
    the surrounding code goes on to mutate (carrying the chat transcript
    forward, for one) — storing it by reference would quietly let those edits
    rewrite the snapshot.
    """
    if not user_id or not has_code(content):
        return None

    # FIFO: evict oldest so the row count lands exactly at MAX_CHECKPOINTS after
    # this insert.
    existing = await db.execute(
        select(AICheckpoint.id)
        .where(
            AICheckpoint.app_id == app_id,
            AICheckpoint.user_id == user_id,
            AICheckpoint.resource_id == resource_id,
        )
        .order_by(AICheckpoint.created_at.asc())
    )
    ids = [r.id for r in existing.all()]
    if len(ids) >= MAX_CHECKPOINTS:
        evict = ids[: len(ids) - MAX_CHECKPOINTS + 1]
        await db.execute(delete(AICheckpoint).where(AICheckpoint.id.in_(evict)))

    cp = AICheckpoint(
        app_id=app_id,
        user_id=user_id,
        resource_type=resource_type,
        resource_id=resource_id,
        label=label,
        content=copy.deepcopy(content),
    )
    db.add(cp)
    await db.flush()
    await db.refresh(cp)
    return cp


async def record_auto(
    db: AsyncSession,
    *,
    app_id: str,
    user_id: str | None,
    resource_type: str,
    resource_id: str,
    prompt: str | None,
    content: dict[str, Any] | None,
) -> AICheckpoint | None:
    """`record` with the standard "Before: ..." label. The pre-build call.

    Never lets snapshotting break the build it is protecting: a failure here
    costs the user an undo step, whereas raising would cost them the page they
    asked for. The build goes ahead and the problem is logged.
    """
    try:
        return await record(
            db,
            app_id=app_id,
            user_id=user_id,
            resource_type=resource_type,
            resource_id=resource_id,
            label=label_for(prompt),
            content=content,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "ai_checkpoint: auto-snapshot failed, continuing with the build",
            error=str(exc), app_id=app_id, resource_type=resource_type,
            resource_id=resource_id,
        )
        return None
