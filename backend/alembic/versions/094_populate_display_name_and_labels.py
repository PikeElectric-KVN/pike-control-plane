"""populate table display_name and field labels via the AI builder

The agent was creating tables with NULL `display_name` and fields with
NULL `label`, so the UI showed raw slugs ('first_name', 'order_id')
instead of human-readable labels ('First Name', 'Order ID'). The handlers
now fall back to a humanized form of the slug, and the prompt + tool
descriptions tell the agent to pass explicit values.

This revision also back-fills existing rows so previously-created tables
become readable without re-running the build.

Revision ID: 094
Revises: 093
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "094"
down_revision = "093"
branch_labels = None
depends_on = None


_ACRONYMS = {"id", "url", "uuid", "ip", "uri", "api", "sku", "qr",
             "usd", "eur", "gbp", "po", "cc", "vat", "sla", "kpi"}


def _humanize(slug: str) -> str:
    s = (slug or "").strip()
    if not s:
        return ""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", s)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", "_", s)
    parts = re.split(r"[_\-\s]+", s)
    out: list[str] = []
    for p in parts:
        if not p:
            continue
        if p.lower() in _ACRONYMS:
            out.append(p.upper())
        else:
            out.append(p[:1].upper() + p[1:].lower() if p.isalpha() else p.capitalize())
    return " ".join(out)


def _now() -> datetime:
    return datetime.utcnow()


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        SYSTEM_APP_BUILDER_AGENT_MODEL,
        SYSTEM_APP_BUILDER_AGENT_NAME,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        SYSTEM_TOOLS,
    )

    conn = op.get_bind()
    now = _now()

    for tool in SYSTEM_TOOLS:
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"),
            {"id": tool["id"]},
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
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, runtime_id, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), NULL, :now, :now
                    )
                    """
                ),
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )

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

    # Back-fill: tables with NULL display_name get name as display_name.
    conn.execute(
        sa.text(
            """
            UPDATE tables
               SET display_name = name
             WHERE display_name IS NULL OR display_name = ''
            """
        )
    )

    # Back-fill: fields with NULL/blank label get a humanized slug.
    field_rows = conn.execute(
        sa.text(
            """
            SELECT id, name
              FROM fields
             WHERE label IS NULL OR label = ''
            """
        )
    ).fetchall()
    for row in field_rows:
        humanized = _humanize(row.name)
        if humanized:
            conn.execute(
                sa.text("UPDATE fields SET label = :lab WHERE id = :id"),
                {"id": row.id, "lab": humanized},
            )


def downgrade() -> None:
    pass
