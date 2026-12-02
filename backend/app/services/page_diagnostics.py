"""Runtime diagnostics from AI-built pages, fed back into the next refine.

WHY THIS EXISTS
---------------
The page generator writes code and never learns what the code did. Its only
feedback is the user saying "still not working" — one bit, with no attribution.
A host-code bug, a truncated save and a CSS cascade collision all arrive as that
same bit, and the only move available is "rewrite the page", which is wrong for
most of them and actively harmful for some.

Meanwhile the page itself knows exactly what went wrong: it throws a TypeError,
or a `Pike.query` rejects, or it console.warns that the record id matched
nothing. All of that lands in the user's devtools and is thrown away.

This module is the bridge. The sandbox ships its uncaught errors, rejections and
console.error/warn to the host; the host POSTs them here; `custom_page_service`
pastes the recent ones into the refine prompt. The model sees the stack trace
instead of guessing.

WHY IN MEMORY
-------------
These are only useful for the few seconds between "the user watched the page
break" and "the user asks the builder to fix it", so durability buys nothing and
a migration would cost a schema change for scratch data. The trade is that a
backend restart loses them (the next page load repopulates) and that with
multiple workers a report may land on a different worker than the refine, making
this best-effort rather than guaranteed. A refine with no diagnostics behaves
exactly as it did before, so the degraded case is the old behaviour, not a
failure.
"""
from __future__ import annotations

import time
from collections import deque
from typing import Any, Deque

from app.core.logger import get_logger

logger = get_logger(__name__)

# Per target. A broken page in a render loop can emit thousands of identical
# errors; the cap keeps the newest and bounds memory at roughly 40 × a few
# hundred bytes per page the user has actually opened.
MAX_PER_TARGET = 40

# Longer than that is a minified stack or a dumped object — it crowds out the
# schema and the current page source in the refine prompt without adding signal.
MAX_MESSAGE_CHARS = 600

# How many entries reach the model. The first errors after boot are the
# informative ones; a tail of repeats is noise.
PROMPT_ENTRY_LIMIT = 12

# Diagnostics older than this describe a page the user has already changed.
STALE_AFTER_SECONDS = 30 * 60

_store: dict[tuple[str, str], Deque[dict[str, Any]]] = {}


def record(app_id: str, target_id: str, entries: list[dict[str, Any]]) -> int:
    """Store a batch reported by one frame. Returns the number kept."""
    if not app_id or not target_id or not entries:
        return 0
    buf = _store.setdefault((app_id, target_id), deque(maxlen=MAX_PER_TARGET))
    now = time.time()
    kept = 0
    for entry in entries:
        message = str(entry.get("message") or "").strip()
        if not message:
            continue
        buf.append({
            "level": str(entry.get("level") or "error")[:16],
            "message": message[:MAX_MESSAGE_CHARS],
            "source": str(entry.get("source") or "")[:200],
            "at": now,
        })
        kept += 1
    return kept


def recent(app_id: str, target_id: str) -> list[dict[str, Any]]:
    """Non-stale entries for a target, oldest first."""
    buf = _store.get((app_id, target_id))
    if not buf:
        return []
    cutoff = time.time() - STALE_AFTER_SECONDS
    return [e for e in buf if e["at"] >= cutoff]


def clear(app_id: str, target_id: str) -> None:
    """Drop a target's entries — called once they've been handed to the model,
    so the NEXT refine isn't re-shown failures from the version it just
    replaced. Without this a fixed bug keeps being reported as broken."""
    _store.pop((app_id, target_id), None)


def prompt_block(app_id: str, target_id: str | None) -> str:
    """The refine-prompt section, or "" when there's nothing to say.

    Consumed (cleared) on read: these describe the code being replaced, so they
    are worth exactly one refine.
    """
    if not target_id:
        return ""
    entries = recent(app_id, target_id)
    if not entries:
        return ""
    clear(app_id, target_id)

    # Collapse repeats — a render loop emits the same error hundreds of times,
    # and the model needs the distinct failures, not the volume.
    seen: dict[tuple[str, str], int] = {}
    order: list[tuple[str, str]] = []
    for e in entries:
        key = (e["level"], e["message"])
        if key not in seen:
            seen[key] = 0
            order.append(key)
        seen[key] += 1

    lines = []
    for level, message in order[:PROMPT_ENTRY_LIMIT]:
        count = seen[(level, message)]
        suffix = f"  (×{count})" if count > 1 else ""
        lines.append(f"- [{level}] {message}{suffix}")

    logger.info("page_diagnostics: feeding runtime errors into refine",
                app_id=app_id, target_id=target_id, distinct=len(order))
    return (
        "\n\nRUNTIME DIAGNOSTICS — what the CURRENT version of this page actually did\n"
        "when it last ran in the browser. These are real observations, not guesses:\n"
        + "\n".join(lines)
        + "\n\nTreat these as the primary evidence of what is broken. Fix the cause they\n"
          "point to. If they show the page's own logic succeeded (e.g. it resolved a\n"
          "record and rendered), do NOT rewrite that logic — the fault is elsewhere.\n"
    )
