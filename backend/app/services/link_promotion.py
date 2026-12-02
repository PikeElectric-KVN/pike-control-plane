"""Move per-grid / per-form fill maps onto the field they belong to.

Before links lived on fields, each data grid column override and each form
field carried its own `lookup_field_map` / `relation_field_map` — applied only
in the browser, and only in that one grid or form. The same column could fill
differently depending on where it was edited, and API / import / workflow
writes never filled at all.

`plan_promotions` works on plain dicts (no DB) so migration 218 and the tests
share it. A column's maps are promoted when every grid and form that maps it
agrees on what it links to and no target is filled from two different
sources; anything else is left where it is (shown as "legacy" in the
builders) for a person to resolve.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field as dc_field
from typing import Any

from app.services.link_service import effective_link


def as_obj(value: Any, default: Any) -> Any:
    """JSON columns come back as dicts/lists from Postgres, as str elsewhere."""
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value) if value.strip() else default
        except ValueError:
            return default
    return value


@dataclass
class FieldInfo:
    id: str
    table_id: str
    name: str
    field_type: str
    formula: str | None = None
    related_table_id: str | None = None
    link_config: dict | None = None
    auto_populate: list | None = None


@dataclass
class Candidate:
    origin: tuple            # ("grid", grid_id, column) | ("form_field", form_field_id)
    kind: str                # "lookup" | "table"
    target_id: str
    entries: list[tuple[str, str]]   # (source_column, target column name)
    display_field: str | None = None
    map_key: str = ""        # "lookup_field_map" | "relation_field_map"


@dataclass
class Promotion:
    field_id: str
    link_config: dict | None
    auto_populate: list
    origins: list[tuple] = dc_field(default_factory=list)


@dataclass
class Plan:
    promotions: list[Promotion]
    # origin → map key to clear
    clear: dict[tuple, list[str]]
    skipped: list[tuple[str, str]]   # (field id, reason)


def _entries(raw: Any) -> list[dict]:
    return [
        e for e in as_obj(raw, []) or []
        if isinstance(e, dict) and e.get("source") and e.get("target") and not e.get("hidden")
    ]


def plan_promotions(
    *,
    fields: dict[str, FieldInfo],
    grids: list[dict],
    form_fields: list[dict],
    relationships: list[dict],
    table_columns: dict[str, set[str]],
) -> Plan:
    """Decide which maps move onto fields.

    grids:        [{id, table_id, column_overrides}]
    form_fields:  [{id, field_id, lookup_id, relation_table_id,
                    relation_display_field, lookup_field_map, relation_field_map}]
    relationships:[{from_table_id, to_table_id, from_field_id, to_field_id}]
    table_columns:{table_id: {lower-case column names}}
    """
    by_table_name = {(f.table_id, f.name.lower()): f for f in fields.values()}

    def rel_table_of(f: FieldInfo) -> str | None:
        if f.related_table_id:
            return f.related_table_id
        for r in relationships:
            if r.get("from_field_id") == f.id:
                return r.get("to_table_id")
            if r.get("to_field_id") == f.id:
                return r.get("from_table_id")
        return None

    cands: dict[str, list[Candidate]] = {}
    invalid: dict[str, str] = {}

    def add(f: FieldInfo, cand: Candidate) -> None:
        cands.setdefault(f.id, []).append(cand)

    for g in grids:
        overrides = as_obj(g.get("column_overrides"), {}) or {}
        for col, ov in overrides.items():
            if not isinstance(ov, dict):
                continue
            f = by_table_name.get((g["table_id"], str(col).lower()))
            if f is None:
                continue
            own_cols = table_columns.get(f.table_id, set())
            lmap = _entries(ov.get("lookup_field_map"))
            if lmap:
                lookup_id = ov.get("lookup_id") or (f.formula if f.field_type == "lookup" else None)
                if lookup_id:
                    ents = [(e["source"], str(e["target"]).lower()) for e in lmap]
                    if all(t in own_cols for _, t in ents):
                        add(f, Candidate(("grid", g["id"], col), "lookup", lookup_id, ents,
                                         map_key="lookup_field_map"))
                    else:
                        invalid[f.id] = "a grid maps into a column that no longer exists"
            rmap = _entries(ov.get("relation_field_map"))
            if rmap:
                rel = rel_table_of(f) or ov.get("relation_table_id")
                if rel:
                    linked_cols = table_columns.get(rel, set()) | {"id"}
                    ents = [(str(e["source"]).lower(), str(e["target"]).lower()) for e in rmap]
                    if all(t in own_cols for _, t in ents) and all(s in linked_cols for s, _ in ents):
                        add(f, Candidate(("grid", g["id"], col), "table", rel, ents,
                                         display_field=ov.get("relation_display_field") or None,
                                         map_key="relation_field_map"))
                    else:
                        invalid[f.id] = "a grid maps a column that isn't on the linked table"

    for ff in form_fields:
        f = fields.get(ff.get("field_id"))
        if f is None:
            continue
        own_cols = table_columns.get(f.table_id, set())

        def to_name(target: Any) -> str | None:
            t = fields.get(str(target))
            return t.name.lower() if t is not None and t.table_id == f.table_id else None

        lmap = _entries(ff.get("lookup_field_map"))
        if lmap:
            lookup_id = ff.get("lookup_id") or (f.formula if f.field_type == "lookup" else None)
            ents = [(e["source"], to_name(e["target"])) for e in lmap]
            if lookup_id and all(t for _, t in ents) and all(t in own_cols for _, t in ents):
                add(f, Candidate(("form_field", ff["id"]), "lookup", lookup_id, ents,
                                 map_key="lookup_field_map"))
            elif lookup_id:
                invalid[f.id] = "a form maps into a field of another table"
        rmap = _entries(ff.get("relation_field_map"))
        if rmap:
            rel = rel_table_of(f) or ff.get("relation_table_id")
            ents = [(str(e["source"]).lower(), to_name(e["target"])) for e in rmap]
            linked_cols = table_columns.get(rel or "", set()) | {"id"}
            if rel and all(t for _, t in ents) and all(s in linked_cols for s, _ in ents):
                add(f, Candidate(("form_field", ff["id"]), "table", rel, ents,
                                 display_field=ff.get("relation_display_field") or None,
                                 map_key="relation_field_map"))
            elif rel:
                invalid[f.id] = "a form maps a column that isn't on the linked table"

    promotions: list[Promotion] = []
    clear: dict[tuple, list[str]] = {}
    skipped: list[tuple[str, str]] = [
        (fid, reason) for fid, reason in invalid.items() if fid not in cands
    ]
    for field_id, cs in cands.items():
        f = fields[field_id]
        if field_id in invalid:
            skipped.append((field_id, invalid[field_id]))
            continue
        links = {(c.kind, c.target_id) for c in cs}
        if len(links) > 1:
            skipped.append((field_id, "grids/forms disagree on what this column links to"))
            continue
        kind, target_id = next(iter(links))
        native = effective_link(
            field_type=f.field_type, formula=f.formula, related_table_id=f.related_table_id,
            link_config=f.link_config, auto_populate=f.auto_populate,
        )
        if native is not None and (native.kind, native.target_id) != (kind, target_id):
            skipped.append((field_id, "the field already links to something else"))
            continue
        existing = [e for e in (f.auto_populate or []) if isinstance(e, dict)]
        by_target: dict[str, str] = {
            str(e.get("target_field_name", "")).lower(): str(e.get("source_column", ""))
            for e in existing
        }
        conflict = False
        merged = list(existing)
        for c in cs:
            for src, tgt in c.entries:
                if tgt == f.name.lower():
                    continue
                if tgt in by_target:
                    if by_target[tgt] != src:
                        conflict = True
                    continue
                by_target[tgt] = src
                merged.append({"source_column": src, "target_field_name": tgt})
        if conflict:
            skipped.append((field_id, "a column is filled from different sources in different places"))
            continue

        cfg = dict(f.link_config or {})
        if native is None:
            cfg["kind"] = kind
            cfg["table_id" if kind == "table" else "lookup_id"] = target_id
        displays = {c.display_field for c in cs if c.display_field}
        if len(displays) == 1 and not cfg.get("display_field"):
            cfg["display_field"] = next(iter(displays))
        promotions.append(Promotion(
            field_id=field_id, link_config=cfg or None, auto_populate=merged,
            origins=[c.origin for c in cs],
        ))
        for c in cs:
            clear.setdefault(c.origin, []).append(c.map_key)
    return Plan(promotions=promotions, clear=clear, skipped=skipped)
