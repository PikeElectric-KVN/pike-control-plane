"""repair cross-table record-page links + re-seed the builder vocabulary

Two halves.

⚠️ HALF 1 EDITS USER DATA — `dashboards.layout` / `dashboards.published_layout`.

A record page opens rows from exactly one table: the `form` widget on it carries
`config.record_source = 'url'`, reads `?record=` and hydrates itself against its
own form's table. Point a Tasks list at an Accounts record page and every click
lands on `Record <uuid> not found`, with nothing on screen to say why.

`create_record_page` has always refused to build that page. The `record_page` /
`record_page_id` keys written by hand through `add_dashboard_widget` did not,
which is how one CRM app ended up with lists over five different tables all
pointing at the same "Account 360" page. The handler now rejects the mismatch at
authoring time; this migration cleans up what was already saved.

For every widget carrying `record_page_id`, both tables are resolved — the
widget's own (through its data grid / report / form / inline config) and the
target page's — and the key is DROPPED when they differ and both are known. That
removes the click affordance; it deletes no widget, no page and no record, and
the builder can re-wire it correctly now that the wrong wiring is impossible.
Every strip is logged. Anything that can't be resolved is left exactly as it is.

Half 2 is the seed refresh, body copied verbatim from 188: it upserts every row
of SYSTEM_TOOLS plus the App Builder agent, because tool text lives in the
`tools` table and the agent's `system_prompt` column, so editing
builder_tool_seeds.py alone never reaches an already-seeded database. New in
this round:

  * `width` on add_dashboard_widget ('two-thirds' + 'one-third' → an UNEQUAL
    row). Every row the builder could previously describe was N equal slots,
    which is why AI-built pages read as a stack of equal slabs.
  * the `action` widget — a button that runs a workflow, the only widget on a
    page that writes rather than reads.
  * `split_by` / `stacked` / `sort` / `limit` inside `chart_spec`. All four
    already reached the renderer; none was ever named to the model, and `limit`
    silently truncates to 20.
  * `visible_to_roles` (hides a widget — it does NOT secure the data) and
    `refresh_seconds` (per widget, or page-wide via
    `layout.refresh_seconds`).
  * the record-page rule above, so the model stops building the wiring half 1
    is here to clean up.

Idempotent, and safe to re-run: half 1 only ever removes a key it has proven is
wrong, and half 2 is an upsert.

Revision ID: 189
Revises: 188
Create Date: 2026-09-22
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "189"
down_revision = "188"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")


# ── Half 1: record-page link repair ──────────────────────────────────────────


def _as_dict(value) -> dict | None:
    """`layout` is a JSON column: psycopg hands back a dict, but a text-typed
    legacy row would hand back a string. Accept both, ignore anything else."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _walk_widgets(layout: dict):
    """Every widget dict in a page layout, including the ones nested one level
    deep inside a `tabs` widget's panels. Yields the dicts themselves so the
    caller can mutate them in place."""
    for tab in layout.get("tabs") or []:
        if not isinstance(tab, dict):
            continue
        candidates = list(tab.get("widgets") or [])
        for row in tab.get("rows") or []:
            if not isinstance(row, dict):
                continue
            for cell in row.get("cells") or []:
                if isinstance(cell, dict) and isinstance(cell.get("widget"), dict):
                    candidates.append(cell["widget"])
        for widget in candidates:
            if not isinstance(widget, dict):
                continue
            yield widget
            for panel in (widget.get("config") or {}).get("panels") or []:
                if not isinstance(panel, dict):
                    continue
                for child in panel.get("widgets") or []:
                    if isinstance(child, dict):
                        yield child


def _record_page_tables(rows, form_tables: dict[str, str]) -> dict[str, str]:
    """page id → the table it opens rows from.

    A page qualifies only if it carries a `form` widget with
    `config.record_source == 'url'` — that widget is the thing that reads
    `?record=`, so its form's table IS the page's subject. Ordinary pages are
    absent from the map and so are never treated as a mismatch.

    Reads the DRAFT layout only, exactly as `_record_page_table_id` in
    builder_handlers does, so this migration and the authoring-time guard can
    never disagree about what a page is.
    """
    out: dict[str, str] = {}
    for page_id, _name, _app, layout_raw, _published_raw in rows:
        layout = _as_dict(layout_raw)
        if not layout:
            continue
        for widget in _walk_widgets(layout):
            if widget.get("type") != "form":
                continue
            if (widget.get("config") or {}).get("record_source") != "url":
                continue
            form_id = str(widget.get("source_id") or "").strip()
            table_id = form_tables.get(form_id)
            if table_id:
                out[page_id] = table_id
                break
    return out


def _widget_table(widget: dict, grids, reports, forms) -> str | None:
    """The table whose rows a widget shows, however that widget names it.

    Mirrors `_widget_table_id` in builder_handlers, in raw dicts: every widget
    type stashes its source somewhere different — a list keeps a table id in
    config, a grid keeps a grid id in source_id, a kanban keeps a report id
    there. None means "not row-bound, or unresolvable", and the caller leaves
    such a widget alone.
    """
    config = widget.get("config") or {}
    if not isinstance(config, dict):
        return None
    inline = (
        config.get("list_table_id")
        or config.get("count_table_id")
        or config.get("filter_table_id")
        or (config.get("chart_spec") or {}).get("table_id")
    )
    if inline:
        return str(inline)
    source_id = str(widget.get("source_id") or "").strip()
    if not source_id:
        return None
    widget_type = widget.get("type")
    if widget_type == "data_grid":
        return grids.get(source_id)
    if widget_type == "form":
        return forms.get(source_id)
    # chart / map / kanban / schedule / timesheet / report all resolve to a Report.
    return reports.get(source_id)


def _repair_record_page_links(conn) -> None:
    pages = conn.execute(
        sa.text(
            "SELECT id, name, app_id, layout, published_layout FROM dashboards"
        )
    ).fetchall()
    if not pages:
        return

    forms = {
        str(r[0]): str(r[1])
        for r in conn.execute(sa.text("SELECT id, table_id FROM forms")).fetchall()
        if r[1]
    }
    grids = {
        str(r[0]): str(r[1])
        for r in conn.execute(sa.text("SELECT id, table_id FROM data_grids")).fetchall()
        if r[1]
    }
    reports = {
        str(r[0]): str(r[1])
        for r in conn.execute(sa.text("SELECT id, table_id FROM reports")).fetchall()
        if r[1]
    }
    table_names = {
        str(r[0]): str(r[1])
        for r in conn.execute(sa.text("SELECT id, name FROM tables")).fetchall()
    }
    targets = _record_page_tables(pages, forms)

    stripped = 0
    for page_id, page_name, _app_id, layout_raw, published_raw in pages:
        updates: dict[str, str] = {}
        for column, raw in (("layout", layout_raw), ("published_layout", published_raw)):
            layout = _as_dict(raw)
            if not layout:
                continue
            changed = False
            for widget in _walk_widgets(layout):
                config = widget.get("config")
                if not isinstance(config, dict):
                    continue
                target_page = str(config.get("record_page_id") or "").strip()
                if not target_page:
                    continue
                target_table = targets.get(target_page)
                if not target_table:
                    continue  # not a record page we can read — leave it alone
                own_table = _widget_table(widget, grids, reports, forms)
                if not own_table or own_table == target_table:
                    continue
                config.pop("record_page_id", None)
                changed = True
                stripped += 1
                log.info(
                    "189: page %r (%s): %s widget %r pointed at a record page "
                    "for %r but shows %r — record_page_id removed",
                    page_name,
                    column,
                    widget.get("type"),
                    widget.get("title") or widget.get("id"),
                    table_names.get(target_table, target_table),
                    table_names.get(own_table, own_table),
                )
            if changed:
                updates[column] = json.dumps(layout)

        for column, payload in updates.items():
            conn.execute(
                sa.text(
                    f"UPDATE dashboards SET {column} = CAST(:payload AS json), "
                    "updated_at = :now WHERE id = :id"
                ),
                {"payload": payload, "now": datetime.utcnow(), "id": page_id},
            )

    if stripped:
        log.info("189: removed %d cross-table record-page link(s)", stripped)


# ── Half 2: seed refresh (body as in 188) ────────────────────────────────────


def _reseed(conn) -> None:
    # Late import — keeps Alembic env.py from importing app code at config time.
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        SYSTEM_APP_BUILDER_AGENT_MODEL,
        SYSTEM_APP_BUILDER_AGENT_NAME,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        SYSTEM_TOOLS,
    )

    now = datetime.utcnow()

    # Upsert every tool rather than just the ones that changed: the seeds are
    # the source of truth, and a targeted UPDATE drifts the moment another
    # tool's text changes.
    for tool in SYSTEM_TOOLS:
        params = {
            "id": tool["id"],
            "name": tool["name"],
            "description": tool["description"],
            "code": tool["code"],
            "input_schema": json.dumps(tool["input_schema"]),
            "now": now,
        }
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]}
        ).fetchone()
        if existing:
            conn.execute(
                sa.text(
                    """
                    UPDATE tools
                       SET name = :name,
                           description = :description,
                           code = :code,
                           input_schema = CAST(:input_schema AS json),
                           is_system = TRUE,
                           app_id = NULL,
                           updated_at = :now
                     WHERE id = :id
                    """
                ),
                params,
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), :now, :now
                    )
                    """
                ),
                params,
            )

    # The page-composition recipe lives in the agent's system prompt, so the
    # tool refresh above is not enough on its own.
    agent = {
        "id": SYSTEM_APP_BUILDER_AGENT_ID,
        "name": SYSTEM_APP_BUILDER_AGENT_NAME,
        "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
        "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        "now": now,
    }
    existing_agent = conn.execute(
        sa.text("SELECT id FROM agents WHERE id = :id"),
        {"id": SYSTEM_APP_BUILDER_AGENT_ID},
    ).fetchone()
    if existing_agent:
        conn.execute(
            sa.text(
                """
                UPDATE agents
                   SET name = :name,
                       description = :description,
                       system_prompt = :system_prompt,
                       model = :model,
                       max_tokens = :max_tokens,
                       is_system = TRUE,
                       app_id = NULL,
                       updated_at = :now
                 WHERE id = :id
                """
            ),
            agent,
        )
    else:
        conn.execute(
            sa.text(
                """
                INSERT INTO agents (
                    id, app_id, is_system, name, description, system_prompt,
                    model, max_tokens, runtime_id, created_at, updated_at
                )
                VALUES (
                    :id, NULL, TRUE, :name, :description, :system_prompt,
                    :model, :max_tokens, NULL, :now, :now
                )
                """
            ),
            agent,
        )


def upgrade() -> None:
    conn = op.get_bind()
    _repair_record_page_links(conn)
    _reseed(conn)


def downgrade() -> None:
    # Neither half is recoverable from here: the stripped `record_page_id`
    # values pointed at the wrong table (that was the bug), and the previous
    # tool text is not stored anywhere. Re-running any later seed migration
    # restores the current text.
    pass
