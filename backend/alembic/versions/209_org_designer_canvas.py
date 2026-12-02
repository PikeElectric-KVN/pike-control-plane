"""DB Designer canvas moves from the app to the org

The Tables and DB Designer screens moved from each app to the org: tables are
org assets (see 205), and the designer already drew every table in the org —
it only kept its node positions per app, so each app showed the same tables in
a different arrangement.

Adds `orgs.designer_canvas` and seeds it from the org's most complete app
canvas (the one positioning the most tables), so nobody's arrangement is lost.
`apps.designer_canvas` is left in place; nothing reads it for the designer now.

Revision ID: 209
Revises: 208
Create Date: 2026-10-12
"""
from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa

revision = "209"
down_revision = "208"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orgs", sa.Column("designer_canvas", sa.JSON(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT org_id, designer_canvas FROM apps "
            "WHERE designer_canvas IS NOT NULL ORDER BY updated_at DESC NULLS LAST"
        )
    ).fetchall()
    best: dict[str, tuple[int, dict]] = {}
    for org_id, canvas in rows:
        if isinstance(canvas, str):
            canvas = json.loads(canvas)
        if not isinstance(canvas, dict):
            continue
        placed = len(canvas.get("node_positions") or {})
        # Strictly greater: on a tie the most recently updated app (first in
        # the ORDER BY) keeps the slot.
        if org_id not in best or placed > best[org_id][0]:
            best[org_id] = (placed, canvas)
    for org_id, (_placed, canvas) in best.items():
        conn.execute(
            sa.text("UPDATE orgs SET designer_canvas = CAST(:c AS json) WHERE id = :id"),
            {"c": json.dumps(canvas), "id": org_id},
        )


def downgrade() -> None:
    op.drop_column("orgs", "designer_canvas")
