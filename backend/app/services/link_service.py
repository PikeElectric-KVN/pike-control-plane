"""Links — one model for "this column points at something".

A link column holds the id/value of a **user**, a **record in another table**,
or an **option in a lookup list**. Everything about a link lives on the field
(tables are shared by every app in the org, so a link must behave the same in
all of them):

  - what it links to  — `field_type='user'`, `field_type='lookup'` + `formula`
                        (lookup id), or `related_table_id`; columns whose
                        storage type doesn't say (text/uuid) carry it in
                        `link_config = {kind, table_id?, lookup_id?}`
  - how it shows      — `link_config.display_field` (table links)
  - what it fills     — `auto_populate = [{source_column, target_field_name}]`:
                        on write, copy the linked thing's `source_column` into
                        this row's `target_field_name` (snapshot; never over a
                        value the caller sent). Applied server-side on every
                        write path by `RecordService._apply_reference_auto_fill`.

Source columns per kind:
  user   → id | full_name | email
  lookup → value | label | any lookup column (extras)
  table  → id | any column of the linked table
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

LinkKind = Literal["user", "table", "lookup"]
USER_SOURCES = ("id", "full_name", "email")


@dataclass(frozen=True)
class Link:
    kind: LinkKind
    target_id: str | None = None   # table id (table) / lookup id (lookup)
    display_field: str | None = None


def effective_link(
    *,
    field_type: str | None,
    formula: str | None = None,
    related_table_id: str | None = None,
    link_config: dict | None = None,
    auto_populate: list | None = None,
) -> Link | None:
    """What a column links to, or None for an ordinary column.

    The storage type wins (a `user` / `lookup` column or a `related_table_id`
    can't be overridden); `link_config` describes links on text/uuid columns.
    Phase-1 configs — a text column whose fills say `source: 'user'` — are
    still recognised as user links.
    """
    cfg = link_config if isinstance(link_config, dict) else {}
    display = cfg.get("display_field") or None
    if field_type == "user":
        return Link("user", None, display)
    if field_type == "lookup" and formula:
        return Link("lookup", formula, display)
    if related_table_id:
        return Link("table", related_table_id, display)
    kind = cfg.get("kind")
    if kind == "user":
        return Link("user", None, display)
    if kind == "lookup" and cfg.get("lookup_id"):
        return Link("lookup", cfg["lookup_id"], display)
    if kind == "table" and cfg.get("table_id"):
        return Link("table", cfg["table_id"], display)
    if any(isinstance(e, dict) and e.get("source") == "user" for e in auto_populate or []):
        return Link("user", None, display)
    return None


def fill_entries(link: Link | None, auto_populate: list | None) -> list[dict]:
    """The `auto_populate` entries that apply to this link.

    Entries without `source` follow the link; an entry naming a different
    source than the link's kind is stale (e.g. left over from a type change)
    and is ignored rather than guessed at.
    """
    if link is None or not isinstance(auto_populate, list):
        return []
    out = []
    for e in auto_populate:
        if not isinstance(e, dict):
            continue
        src = e.get("source")
        if src not in (None, link.kind):
            continue
        if not e.get("source_column") or not e.get("target_field_name"):
            continue
        out.append(e)
    return out


def link_from_row(row: Any) -> Link | None:
    """`effective_link` for a Field ORM object or a row with the same attrs."""
    return effective_link(
        field_type=getattr(row, "field_type", None),
        formula=getattr(row, "formula", None),
        related_table_id=getattr(row, "related_table_id", None),
        link_config=getattr(row, "link_config", None),
        auto_populate=getattr(row, "auto_populate", None),
    )
