"""Links: one field-level model for user / table / lookup links

  • fields.link_config — what a text/uuid column links to (kind + target) and
    how a link shows (display_field). Link settings live on the field because
    tables are shared by every app in the org.
  • lookups become org-wide reference data like tables: lookups.org_id, and
    deleting the app a list was created in no longer deletes the list
    (app_id → nullable, ON DELETE SET NULL) — other apps' link columns may use it.
  • Per-grid / per-form fill maps (lookup_field_map / relation_field_map) move
    onto their field when every place that maps the column agrees
    (app.services.link_promotion); conflicting maps stay where they are.
  • Builder tools / prompt refreshed (ai_builder.add_link_field; rules are
    app-level), as 217 did.

Revision ID: 218
Revises: 217
Create Date: 2026-11-06
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "218"
down_revision = "217"
branch_labels = None
depends_on = None


def _lookups_org_wide() -> None:
    conn = op.get_bind()
    op.add_column("lookups", sa.Column("org_id", sa.String(36), nullable=True))
    conn.execute(sa.text(
        "UPDATE lookups SET org_id = (SELECT org_id FROM apps WHERE apps.id = lookups.app_id)"
    ))
    op.create_index("ix_lookups_org_id", "lookups", ["org_id"])
    op.create_foreign_key(
        "lookups_org_id_fkey", "lookups", "orgs", ["org_id"], ["id"], ondelete="CASCADE",
    )
    insp = sa.inspect(conn)
    for fk in insp.get_foreign_keys("lookups"):
        if fk.get("referred_table") == "apps" and fk.get("name"):
            op.drop_constraint(fk["name"], "lookups", type_="foreignkey")
    op.alter_column("lookups", "app_id", existing_type=sa.String(36), nullable=True)
    op.create_foreign_key(
        "lookups_app_id_fkey", "lookups", "apps", ["app_id"], ["id"], ondelete="SET NULL",
    )


def _promote_maps() -> None:
    from app.services.link_promotion import FieldInfo, as_obj, plan_promotions

    conn = op.get_bind()
    now = datetime.utcnow()
    fields = {
        r.id: FieldInfo(
            id=r.id, table_id=r.table_id, name=r.name, field_type=r.field_type,
            formula=r.formula, related_table_id=r.related_table_id,
            link_config=as_obj(r.link_config, None), auto_populate=as_obj(r.auto_populate, None),
        )
        for r in conn.execute(sa.text(
            "SELECT id, table_id, name, field_type, formula, related_table_id, "
            "link_config, auto_populate FROM fields"
        ))
    }
    table_columns: dict[str, set[str]] = {}
    for f in fields.values():
        table_columns.setdefault(f.table_id, set()).add(f.name.lower())
    grids = [dict(r._mapping) for r in conn.execute(sa.text(
        "SELECT id, table_id, column_overrides FROM data_grids"
    ))]
    form_fields = [dict(r._mapping) for r in conn.execute(sa.text(
        "SELECT id, field_id, lookup_id, relation_table_id, relation_display_field, "
        "lookup_field_map, relation_field_map FROM form_fields"
    ))]
    relationships = [dict(r._mapping) for r in conn.execute(sa.text(
        "SELECT from_table_id, to_table_id, from_field_id, to_field_id FROM table_relationships"
    ))]

    plan = plan_promotions(
        fields=fields, grids=grids, form_fields=form_fields,
        relationships=relationships, table_columns=table_columns,
    )
    for p in plan.promotions:
        conn.execute(
            sa.text(
                "UPDATE fields SET link_config = CAST(:lc AS json), "
                "auto_populate = CAST(:ap AS json) WHERE id = :id"
            ),
            {"lc": json.dumps(p.link_config) if p.link_config else None,
             "ap": json.dumps(p.auto_populate), "id": p.field_id},
        )
    grids_by_id = {g["id"]: g for g in grids}
    touched: dict[str, dict] = {}
    for origin, keys in plan.clear.items():
        if origin[0] == "grid":
            _, grid_id, col = origin
            ov = touched.setdefault(grid_id, as_obj(grids_by_id[grid_id]["column_overrides"], {}) or {})
            for k in keys:
                if isinstance(ov.get(col), dict):
                    ov[col].pop(k, None)
        else:
            for k in keys:
                conn.execute(
                    sa.text(f"UPDATE form_fields SET {k} = NULL WHERE id = :id"), {"id": origin[1]},
                )
    for grid_id, ov in touched.items():
        conn.execute(
            sa.text(
                "UPDATE data_grids SET column_overrides = CAST(:ov AS json), updated_at = :now "
                "WHERE id = :id"
            ),
            {"ov": json.dumps(ov), "now": now, "id": grid_id},
        )
    print(
        f"[218] link fills promoted onto {len(plan.promotions)} field(s); "
        f"{len(plan.skipped)} left as per-grid/form maps"
    )


def upgrade() -> None:
    op.add_column("fields", sa.Column("link_config", sa.JSON(), nullable=True))
    _lookups_org_wide()
    _promote_maps()
    _refresh_builder()


def _refresh_builder() -> None:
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

    conn = op.get_bind()
    now = datetime.utcnow()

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


def downgrade() -> None:
    op.alter_column("lookups", "app_id", existing_type=sa.String(36), nullable=True)
    op.drop_constraint("lookups_org_id_fkey", "lookups", type_="foreignkey")
    op.drop_index("ix_lookups_org_id", "lookups")
    op.drop_column("lookups", "org_id")
    op.drop_column("fields", "link_config")
