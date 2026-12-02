"""Keep a chat turn's attached files for the rest of the conversation.

A chat request carries its files for one turn; history is saved as text. So the
turn after an attachment — "Build exactly this plan", "now import the Lines
sheet" — reached an agent that could no longer see the file, and
`import_records_from_csv` answered "was not uploaded on this turn".

The fix mirrors what `html_app_import` does for HTML apps:

  • `stage()` stores each file of the turn (deduplicated per app by content
    hash) and returns a marker line per file, appended to the saved user
    message: `[Attached file: Orders.xlsx — file_id: <uuid>]`.
  • `load_for_history()` reads the markers back out of prior user messages, so
    the loop can rebuild those files into the replayed message (the model sees
    them where they were attached, as on the turn itself) and hand them to tool
    handlers alongside the current turn's files.

Files that would not ride inline — images/PDFs over the 5 MB base64 cap, which
need a Files API upload, and PDFs on providers that can't read them natively —
are not re-sent to the model on later turns; a short note says they are still
available to tools by name. Rows are kept for `_RETENTION`.
"""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.models.chat_attachment import ChatAttachment
from app.services.attachment_parser import INLINE_BASE64_LIMIT

logger = get_logger(__name__)

_RETENTION = timedelta(days=7)

_MARKER = "[Attached file: {name} — file_id: {id}]"
MARKER_RE = re.compile(r"^\[Attached file: (.+?) — file_id: ([0-9a-f-]{36})\]\s*$", re.M)


def _is_html(att: dict) -> bool:
    mime = (att.get("type") or "").lower()
    name = (att.get("name") or "").lower()
    return mime == "text/html" or name.endswith((".html", ".htm"))


async def stage(db: AsyncSession, app_id: str, attachments: list[dict] | None) -> str:
    """Store this turn's files and return the marker lines for the saved
    message ("" when there is nothing to keep). HTML apps are skipped — they
    are staged by `html_app_import` and noted by `attachment_history_note`.
    Never raises: losing the carry-over must not fail the turn."""
    if not attachments or not app_id:
        return ""
    lines: list[str] = []
    try:
        # A savepoint, so a failure here leaves the turn's transaction usable.
        async with db.begin_nested():
            lines = await _stage_rows(db, app_id, attachments)
    except Exception as exc:  # noqa: BLE001
        logger.warning("chat_attachments: staging failed", app_id=app_id, error=str(exc))
        return ""
    return ("\n\n" + "\n".join(dict.fromkeys(lines))) if lines else ""


async def _stage_rows(db: AsyncSession, app_id: str, attachments: list[dict]) -> list[str]:
    """Store each non-HTML file (reusing a row with the same name and bytes)
    and return its marker line. Expired rows are swept first."""
    lines: list[str] = []
    await db.execute(delete(ChatAttachment).where(
        ChatAttachment.created_at < datetime.utcnow() - _RETENTION,
    ))
    for att in attachments:
        if _is_html(att):
            continue
        try:
            raw = base64.b64decode(att.get("data") or "")
        except Exception:  # noqa: BLE001 — undecodable files were skipped for the model too
            continue
        if not raw:
            continue
        name = (att.get("name") or "file")[:255]
        digest = hashlib.sha256(raw).hexdigest()
        row = (await db.execute(
            select(ChatAttachment).where(
                ChatAttachment.app_id == app_id,
                ChatAttachment.content_hash == digest,
                ChatAttachment.name == name,
            ).order_by(ChatAttachment.created_at.desc())
        )).scalars().first()
        if row is None:
            row = ChatAttachment(
                app_id=app_id, name=name, mime=(att.get("type") or "")[:128],
                content_hash=digest, size=len(raw), data=raw,
            )
            db.add(row)
            await db.flush()
        else:
            # Re-attached: keep it alive for another retention window.
            row.created_at = datetime.utcnow()
        lines.append(_MARKER.format(name=name, id=row.id))
    return lines


async def load_for_history(
    db: AsyncSession, app_id: str, contents: list[str],
) -> dict[str, dict]:
    """Every file referenced by a marker in `contents`, by file id, as the
    attachment dicts the loop uses ({"name", "type", "data"}). Ids from another
    app, and expired rows, are simply absent."""
    ids = {m.group(2) for c in contents for m in MARKER_RE.finditer(c or "")}
    if not ids or not app_id:
        return {}
    rows = (await db.execute(
        select(ChatAttachment).where(ChatAttachment.id.in_(ids), ChatAttachment.app_id == app_id)
    )).scalars().all()
    return {
        r.id: {"name": r.name, "type": r.mime, "data": base64.b64encode(r.data).decode("ascii")}
        for r in rows
    }


def file_ids(content: str) -> list[str]:
    """File ids referenced by one saved message, in order."""
    return list(dict.fromkeys(m.group(2) for m in MARKER_RE.finditer(content or "")))


def replays_inline(att: dict, *, supports_pdf: bool) -> bool:
    """Whether re-sending `att` to the model on a later turn stays cheap: no
    Files API upload and no external text extraction."""
    mime = (att.get("type") or "").lower()
    if mime.startswith("image/") or mime == "application/pdf":
        if mime == "application/pdf" and not supports_pdf:
            return False
        return len(att.get("data") or "") <= INLINE_BASE64_LIMIT
    return True


def not_resent_note(att: dict) -> dict[str, Any]:
    return {
        "type": "text",
        "text": (
            f"[Earlier attachment {att.get('name')} is not re-sent here (too large to "
            "repeat each turn). Tools can still read it by name; ask the user to "
            "attach it again if you need to look at it.]"
        ),
    }
