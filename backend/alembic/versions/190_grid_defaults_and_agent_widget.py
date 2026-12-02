"""re-hide the audit columns on existing grids, give viewless grids a default
view, and re-seed the builder vocabulary

Two halves.

⚠️ HALF 1 EDITS USER DATA — `data_grids.column_overrides`,
`data_grids.default_view_id`, and it INSERTS rows into `table_saved_views`.

Both repairs answer the same report: "for the data grids AI Builder is
including id and audit columns and not creating default views".

1a. `DataGridService.create_grid` has always hidden the seven system columns
    (id, created_at, updated_at, created_by, updated_by, created_on,
    updated_on) on a new grid. `ai_builder.update_data_grid` then REPLACED
    `column_overrides` wholesale, so relabelling one column threw the other
    entries away and every audit column came back on screen. The dev CRM app
    shows it exactly: every grid whose `updated_at` still equals its
    `created_at` hides all seven; every grid the builder later touched
    (Opportunities, Tasks, Accounts, Support Cases, Leads) hides none.

    The handler now merges per column. This half re-adds `{"hidden": true}`
    for any of the seven that has NO entry at all. A column someone
    deliberately un-hid through the grid builder keeps an explicit
    `{"hidden": false}` — the builder writes that key rather than deleting the
    entry — so this can only ever repair an omission, and re-running it is a
    no-op.

1b. A grid with no saved view opens with an empty Views menu: nothing for the
    user to return to after filtering, nothing the author can point at as "the
    standard list". `ai_builder.create_data_grid` now creates one when the
    table has none. This half does the same for grids already saved: where the
    grid has no `default_view_id` AND its table has no `is_default` view, it
    inserts a grid view named "All <Table>" with the audit columns in
    `hidden_cols` and pins the grid to it. Grids that already resolve to a view
    are left alone, and no existing view is edited or re-pointed.

Nothing is deleted by either repair. Every change is logged.

⚠️ NOT repaired, deliberately: the `agent` widget on the CRM's page carries an
empty `source_id`, which is why it renders a chat box that answers "Not Found"
on the first message. Which agent it was meant to talk to is not recoverable
from the layout, and guessing would silently wire a page to the wrong agent.
`add_dashboard_widget` now rejects an agent widget without a resolvable agent
name, and the widget itself renders a legible empty state instead of a red
error, so the author is told to re-add it.

Half 2 is the seed refresh, body copied verbatim from 189: it upserts every row
of SYSTEM_TOOLS plus the App Builder agent, because tool text lives in the
`tools` table and the agent's `system_prompt` column, so editing
builder_tool_seeds.py alone never reaches an already-seeded database. New in
this round:

  * create_data_grid: the audit columns are hidden FOR you and a default view
    is created FOR you — don't list them, don't call create_saved_view.
  * update_data_grid: `column_overrides` is merged per column; send only what
    changes. `replace_column_overrides: true` is the deliberate reset.
  * add_dashboard_widget: `widget_type='agent'` REQUIRES `source_name` (an
    agent in this app), split out of the old shared 'link' / 'agent' bullet.

Idempotent, and safe to re-run: 1a only ever fills a missing key, 1b only ever
acts on a grid that resolves to no view at all, and half 2 is an upsert.

Revision ID: 190
Revises: 189
Create Date: 2026-09-22
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "190"
down_revision = "189"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

# Kept literal rather than imported from data_grid_service: a migration
# describes the database at THIS revision, and must not change meaning later
# because the service's tuple grew a column.
SYSTEM_COLUMNS = (
    "id", "created_at", "updated_at", "created_by", "updated_by",
    "created_on", "updated_on",
)


def _as_dict(value) -> dict | None:
    """`column_overrides` reads back as a dict on JSON columns and as a string
    on text-ish ones depending on the driver. Accept both, refuse anything else.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _rehide_system_columns(conn) -> None:
    """Half 1a — re-add `{"hidden": true}` for system columns with no entry."""
    rows = conn.execute(sa.text(
        "SELECT id, name, column_overrides FROM data_grids"
    )).fetchall()

    repaired = 0
    for grid_id, name, raw in rows:
        overrides = _as_dict(raw)
        if overrides is None:
            log.warning(
                "190: grid %s (%s) has unreadable column_overrides — left as is",
                grid_id, name,
            )
            continue
        missing = [c for c in SYSTEM_COLUMNS if c not in overrides]
        if not missing:
            continue
        merged = dict(overrides)
        for col in missing:
            merged[col] = {"hidden": True}
        conn.execute(
            sa.text(
                "UPDATE data_grids SET column_overrides = CAST(:payload AS json),"
                " updated_at = :now WHERE id = :id"
            ),
            {"payload": json.dumps(merged), "now": datetime.utcnow(), "id": grid_id},
        )
        repaired += 1
        log.info("190: grid '%s' — re-hid %s", name, ", ".join(missing))

    log.info(
        "190: audit-column repair touched %s of %s grid(s)", repaired, len(rows),
    )


def _backfill_default_views(conn) -> None:
    """Half 1b — give every grid that resolves to no view at all a default one.

    Mirrors `_ensure_grid_default_view` in builder_handlers: same name, same
    view_type, same hidden columns, and the same refusal to touch a table that
    already has an `is_default` view.
    """
    grids = conn.execute(sa.text(
        """
        SELECT g.id, g.name, g.app_id, g.table_id,
               COALESCE(t.display_name, t.name) AS table_label
          FROM data_grids g
          JOIN tables t ON t.id = g.table_id
         WHERE g.default_view_id IS NULL
         ORDER BY g.name
        """
    )).fetchall()

    created = 0
    for grid_id, grid_name, app_id, table_id, table_label in grids:
        views = conn.execute(
            sa.text(
                "SELECT name, is_default FROM table_saved_views WHERE table_id = :t"
            ),
            {"t": table_id},
        ).fetchall()
        if any(is_default for _, is_default in views):
            # The table-level default already answers the question — the grid
            # falls through to it at render time.
            continue

        taken = {(n or "").strip().lower() for n, _ in views}
        candidates = [
            f"All {table_label}", f"{grid_name} — Default", f"{grid_name} View",
        ]
        view_name = next(
            (c for c in candidates if c.strip().lower() not in taken),
            f"{grid_name} {uuid.uuid4().hex[:6]}",
        )

        field_names = {
            r[0] for r in conn.execute(
                sa.text("SELECT name FROM fields WHERE table_id = :t"),
                {"t": table_id},
            ).fetchall()
        }
        hidden = [c for c in SYSTEM_COLUMNS if c in field_names]

        view_id = str(uuid.uuid4())
        now = datetime.utcnow()
        conn.execute(
            sa.text(
                """
                INSERT INTO table_saved_views (
                    id, table_id, app_id, name, config, is_default,
                    created_by, created_at, updated_at
                )
                VALUES (
                    :id, :table_id, :app_id, :name, CAST(:config AS json), TRUE,
                    NULL, :now, :now
                )
                """
            ),
            {
                "id": view_id,
                "table_id": table_id,
                "app_id": app_id,
                "name": view_name,
                "config": json.dumps({
                    "view_type": "grid",
                    "filters": {},
                    "sort_col": None,
                    "sort_dir": "asc",
                    "hidden_cols": hidden,
                    "col_order": None,
                }),
                "now": now,
            },
        )
        conn.execute(
            sa.text(
                "UPDATE data_grids SET default_view_id = :v, updated_at = :now"
                " WHERE id = :id"
            ),
            {"v": view_id, "now": now, "id": grid_id},
        )
        created += 1
        log.info(
            "190: grid '%s' — created default view '%s' on table '%s'",
            grid_name, view_name, table_label,
        )

    log.info("190: created %s default view(s)", created)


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
    _rehide_system_columns(conn)
    _backfill_default_views(conn)
    _reseed(conn)


def downgrade() -> None:
    # Not recoverable, and not worth recovering: half 1a restores a default the
    # grid was created with, half 1b adds a view that can be deleted from the
    # table's Views menu if it isn't wanted, and the previous tool text is not
    # stored anywhere. Re-running any later seed migration restores the text.
    pass
