"""Files in a workflow run's context, as the AI agent step uses them.

Steps that fetch a document (an Oracle Fusion attachment, a generated PDF, an
uploaded scan) leave it in the run context as base64 inside a small dict. The
agent step needs two things from that:

  • `file_attachments` — turn what a step stored into attachments the model
    can actually look at (`{"name", "type", "data"}`, the shape
    `attachment_parser.build_content_with_attachments` sends as a native
    document / image block).
  • `grounding_context` — the run context the agent is shown as JSON, with
    every file and blob replaced by a one-line description. Copied verbatim, a
    653 KB scanned PDF became ~890,000 characters of base64 in the prompt:
    813k input tokens per agent step, and a model staring at encoded text
    instead of the pages.
"""
from __future__ import annotations

import base64
import binascii
from typing import Any

# Keys a step may use for each part of a file dict, most common first.
_DATA_KEYS = ("data", "content_base64", "base64", "file_base64", "content", "bytes", "file")
_NAME_KEYS = ("name", "filename", "file_name", "fileName", "title")
_TYPE_KEYS = ("type", "mime_type", "mimeType", "content_type", "contentType", "media_type")

# A string at least this long made only of base64 characters is treated as a
# blob. Real text this long has spaces or punctuation in its first stretch.
_BLOB_MIN_CHARS = 2000
_B64_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_-\r\n")

_SIGNATURES = (
    (b"%PDF", "application/pdf"),
    (b"\x89PNG", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF8", "image/gif"),
)


def _is_blob(value: Any) -> bool:
    if not isinstance(value, str) or len(value) < _BLOB_MIN_CHARS:
        return False
    if value.startswith("data:") and ";base64," in value[:200]:
        return True
    return all(c in _B64_ALPHABET for c in value[:_BLOB_MIN_CHARS])


def _split_data_uri(value: str) -> tuple[str | None, str]:
    """`data:<mime>;base64,<payload>` → (mime, payload); other strings → (None, s)."""
    if value.startswith("data:") and ";base64," in value[:200]:
        head, _, payload = value.partition(",")
        return head[5:].split(";", 1)[0] or None, payload
    return None, value


def _sniff_type(b64: str) -> str | None:
    try:
        head = base64.b64decode(b64[:64] + "=" * (-len(b64[:64]) % 4))
    except (binascii.Error, ValueError):
        return None
    for magic, mime in _SIGNATURES:
        if head.startswith(magic):
            return mime
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _first(d: dict, keys: tuple[str, ...]) -> Any:
    for k in keys:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def _one_file(value: Any, fallback_name: str) -> dict | None:
    """One file from a dict a step stored, a data URI, or bare base64."""
    name, mime, data = None, None, None
    if isinstance(value, dict):
        data = _first(value, _DATA_KEYS)
        name = _first(value, _NAME_KEYS)
        mime = _first(value, _TYPE_KEYS)
    elif isinstance(value, str):
        data = value
    if not isinstance(data, str) or not data:
        return None
    uri_mime, data = _split_data_uri(data.strip())
    data = "".join(data.split())  # drop line breaks some encoders insert
    try:
        base64.b64decode(data[:4096] + "=" * (-len(data[:4096]) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None
    mime = (mime or uri_mime or _sniff_type(data) or "application/octet-stream").lower()
    return {"name": str(name or fallback_name), "type": mime, "data": data}


def file_attachments(value: Any, *, label: str = "attachment") -> list[dict]:
    """Files found at one `attachments` path: a file dict, a list of them, a
    data URI or bare base64. Anything that isn't a file is skipped."""
    items = value if isinstance(value, list) else [value]
    out: list[dict] = []
    for i, item in enumerate(items, start=1):
        f = _one_file(item, f"{label}-{i}" if len(items) > 1 else label)
        if f:
            out.append(f)
    return out


def _describe_file(d: dict, data: str) -> str:
    size_kb = max(1, len(data) * 3 // 4 // 1024)
    name = _first(d, _NAME_KEYS)
    return f"[file{': ' + str(name) if name else ''}, {size_kb} KB — not shown]"


def grounding_context(value: Any) -> Any:
    """A copy of `value` safe to put in a prompt: file dicts and blob strings
    become one-line descriptions, everything else is kept as is."""
    if isinstance(value, dict):
        data = _first(value, _DATA_KEYS)
        if _is_blob(data):
            rest = {k: grounding_context(v) for k, v in value.items() if k not in _DATA_KEYS}
            rest["file"] = _describe_file(value, data)
            return rest
        return {k: grounding_context(v) for k, v in value.items()}
    if isinstance(value, list):
        return [grounding_context(v) for v in value]
    if _is_blob(value):
        return f"[binary data, {max(1, len(value) * 3 // 4 // 1024)} KB — not shown]"
    return value
