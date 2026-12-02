"""The `pikeblob:` cell-reference scheme.

A blob-backed attachment is represented in a record cell as the opaque string
`pikeblob:{attachment_id}`. The attachment metadata (blob key, filename,
content-type, size) lives in the `attachments` table — the cell only holds the
id, so blob keys never leak into user data and can be relocated freely.

This string is deliberately distinguishable from inline values (`data:`,
`http(s)://`, raw `<svg`) so the write-coercion layer and the frontend can sniff
which representation a cell holds.
"""
from __future__ import annotations

BLOB_PREFIX = "pikeblob:"


def is_blob_ref(value: object) -> bool:
    return isinstance(value, str) and value.startswith(BLOB_PREFIX)


def make_blob_ref(attachment_id: str) -> str:
    return f"{BLOB_PREFIX}{attachment_id}"


def parse_blob_ref(value: str) -> str | None:
    """Return the attachment id from a `pikeblob:{id}` ref, else None.

    Tolerates trailing query hints the frontend may append (e.g.
    `pikeblob:{id}?name=...&ct=...`) by stripping at the first `?`.
    """
    if not is_blob_ref(value):
        return None
    rest = value[len(BLOB_PREFIX):]
    return rest.split("?", 1)[0] or None
