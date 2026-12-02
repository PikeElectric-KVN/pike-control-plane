"""workflow.flow_graph: auto-synthesize from steps for AI-built workflows

The WorkflowBuilderPage canvas reads `workflow.flow_graph` (a React Flow
shape with nodes + edges), NOT the `workflow_steps` table. The AI builder
was persisting workflow_steps rows correctly, but always passing
flow_graph={"nodes": [], "edges": []} into save_graph. Result: the steps
exist in the DB, but the canvas renders blank — looking exactly like a
workflow with no steps.

This revision:
  • Pushes the handler that synthesizes flow_graph from the steps list.
  • Back-fills existing workflows that have steps but no flow_graph,
    rendering them in the canvas without rebuild.

Revision ID: 104
Revises: 103
Create Date: 2026-05-15
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "104"
down_revision = "103"
branch_labels = None
depends_on = None


_NODE_TYPE_TO_CANVAS = {
    "action":   "actionNode",
    "if_else":  "ifElseNode",
    "switch":   "switchNode",
    "loop":     "loopNode",
    "parallel": "parallelNode",
    "end":      "endNode",
    "trigger":  "triggerNode",
}

# sourceHandle id for the "default fall-through" edge each node_type exposes.
# Must match the handle ids declared in WorkflowBuilderPage.tsx — React Flow
# silently drops edges whose sourceHandle doesn't resolve to a real handle.
_DEFAULT_HANDLE_FOR = {
    "loop":     "exit",
    "switch":   "default",
    "parallel": "after",
}


def _synthesize(rows: list) -> dict:
    """Build a React Flow flow_graph from workflow_step rows.

    Key shape must match the runtime synthesizer in builder_handlers.py:
    `data.actionType` / `data.actionConfig` / `data.nodeType` (camelCase)
    and branch handles named `branch-{i}` (hyphen). The canvas reads those
    keys; using snake_case or label-based handles makes nodes render as
    "Select action…" and drops the edges.
    """
    if not rows:
        return {"nodes": [], "edges": []}
    # Filter out trigger nodes — they're the synthetic head marker, not
    # rendered on the canvas. The canvas's __start__ takes that role.
    canvas_rows = [r for r in rows if (r.node_type or "action") != "trigger"]
    if not canvas_rows:
        return {"nodes": [], "edges": []}

    rf_nodes = [{
        "id": "__start__",
        "type": "startNode",
        "position": {"x": 240, "y": 40},
        "data": {"label": "Start"},
    }]
    rf_edges = []
    y_step = 140
    x_center = 240
    y_base = 180
    for idx, r in enumerate(canvas_rows):
        nt = r.node_type or "action"
        rf_nodes.append({
            "id": r.id,
            "type": _NODE_TYPE_TO_CANVAS.get(nt, "actionNode"),
            "position": {"x": x_center, "y": y_base + idx * y_step},
            "data": {
                "nodeType": nt,
                "label": r.label or r.action_type or f"Step {idx + 1}",
                "actionType": r.action_type,
                "actionConfig": r.action_config or {},
                "branches": r.branches,
                "loopConfig": r.loop_config,
            },
        })

    rf_edges.append({
        "id": f"__start__-{canvas_rows[0].id}",
        "source": "__start__",
        "target": canvas_rows[0].id,
        "sourceHandle": None,
        "targetHandle": None,
    })

    seen: set[tuple[str, str, str | None]] = set()
    for r in canvas_rows:
        nt = r.node_type or "action"
        if r.next_step_id:
            handle = _DEFAULT_HANDLE_FOR.get(nt)
            key = (r.id, r.next_step_id, handle)
            if key not in seen:
                rf_edges.append({
                    "id": f"{r.id}-{r.next_step_id}",
                    "source": r.id,
                    "target": r.next_step_id,
                    "sourceHandle": handle,
                    "targetHandle": None,
                })
                seen.add(key)
        for i, b in enumerate(r.branches or []):
            target = b.get("next_step_id") if isinstance(b, dict) else None
            if not target:
                continue
            handle = f"branch-{i}"
            key = (r.id, target, handle)
            if key not in seen:
                rf_edges.append({
                    "id": f"{r.id}-b{i}-{target}",
                    "source": r.id,
                    "target": target,
                    "sourceHandle": handle,
                    "targetHandle": None,
                })
                seen.add(key)
        if isinstance(r.loop_config, dict):
            body = r.loop_config.get("body_step_id")
            if body:
                key = (r.id, body, "body")
                if key not in seen:
                    rf_edges.append({
                        "id": f"{r.id}-body-{body}",
                        "source": r.id,
                        "target": body,
                        "sourceHandle": "body",
                        "targetHandle": None,
                    })
                    seen.add(key)

    return {"nodes": rf_nodes, "edges": rf_edges}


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
    now = datetime.utcnow()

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

    # Back-fill: every workflow with workflow_steps rows but empty/missing
    # flow_graph gets a synthesized canvas-shaped graph so it renders.
    workflows = conn.execute(
        sa.text(
            """
            SELECT id, flow_graph
              FROM workflows
            """
        )
    ).fetchall()
    for wf in workflows:
        fg = wf.flow_graph or {}
        if isinstance(fg, dict) and fg.get("nodes"):
            continue  # already populated
        steps = conn.execute(
            sa.text(
                """
                SELECT id, node_type, label, action_type, action_config,
                       next_step_id, branches, loop_config
                  FROM workflow_steps
                 WHERE workflow_id = :wid
                 ORDER BY position_y, id
                """
            ),
            {"wid": wf.id},
        ).fetchall()
        if not steps:
            continue
        synthesized = _synthesize(steps)
        conn.execute(
            sa.text(
                "UPDATE workflows SET flow_graph = CAST(:fg AS json) WHERE id = :id"
            ),
            {"id": wf.id, "fg": json.dumps(synthesized)},
        )


def downgrade() -> None:
    pass
