"""data_grids.freeze_first_column + show_totals_row, and re-seed the builder

Two grid behaviours that were hard-wired on are now author-controlled, and both
default OFF:

  * the FROZEN LEADING COLUMN — the first data column (and the gutters ahead of
    it) pinned while the grid scrolls sideways;
  * the TOTALS ROW — the footer band where each numeric column can carry a sum
    / average / count over the page on screen.

⚠️ THIS CHANGES HOW EXISTING GRIDS LOOK. Both columns are added with
`server_default false`, so every grid already in the database comes back
without the pinned column and without the totals band until someone ticks the
boxes in the grid builder. That is deliberate — the settings were requested as
opt-in — but it is a visible change to grids nobody edited, not a silent no-op.
Nothing else about a grid is touched, and turning either back on is one
checkbox (or one `update_data_grid` call).

A user's per-column aggregate choices are NOT lost when the totals row is off:
they live in the saved view's `col_aggs`, which this does not read or write.
Tick the box again and the same totals come back.

Second half: the usual seed refresh. `create_data_grid` / `update_data_grid`
gain both properties (their input schemas are `additionalProperties: false`, so
without this the agent literally cannot send them), and the agent's system
prompt gains the "don't turn these on speculatively" line. Tool text lives in
the `tools` table and the agent's `system_prompt` column, so editing
builder_tool_seeds.py alone never reaches an already-seeded database. Body
copied from 199: upsert every row of SYSTEM_TOOLS, refresh the agent, relink
agent_tools. Safe to re-run.

Revision ID: 200
Revises: 199
Create Date: 2026-09-27
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "200"
down_revision = "199"
branch_labels = None
depends_on = None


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

    # Upsert every tool, not just the two that changed: the seeds are the source
    # of truth, and a targeted UPDATE drifts the moment another tool's text moves.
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
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]},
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

    # The "both are off unless the user asks" guidance lives in the agent's
    # system_prompt column, so the tool refresh above is not enough on its own.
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
        {
            "id": SYSTEM_APP_BUILDER_AGENT_ID,
            "name": SYSTEM_APP_BUILDER_AGENT_NAME,
            "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
            "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
            "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
            "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
            "now": now,
        },
    )

    # Rebuild the attachment set so every seeded tool is linked and any removed
    # tool is unlinked, in one pass.
    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE agent_id = :aid"),
        {"aid": SYSTEM_APP_BUILDER_AGENT_ID},
    )
    for idx, tool in enumerate(SYSTEM_TOOLS):
        conn.execute(
            sa.text(
                """
                INSERT INTO agent_tools (agent_id, tool_id, sort_order)
                VALUES (:aid, :tid, :ord)
                """
            ),
            {"aid": SYSTEM_APP_BUILDER_AGENT_ID, "tid": tool["id"], "ord": idx},
        )


def upgrade() -> None:
    op.add_column(
        "data_grids",
        sa.Column(
            "freeze_first_column", sa.Boolean(), nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "data_grids",
        sa.Column(
            "show_totals_row", sa.Boolean(), nullable=False,
            server_default=sa.text("false"),
        ),
    )
    _reseed(op.get_bind())


def downgrade() -> None:
    # Dropping the columns restores the previous behaviour wholesale: with no
    # setting to read, the grid pins its first column and shows the totals band
    # for everyone again. The tools' refreshed text is not stored anywhere to
    # restore; re-running any later seed migration replaces it.
    op.drop_column("data_grids", "show_totals_row")
    op.drop_column("data_grids", "freeze_first_column")
