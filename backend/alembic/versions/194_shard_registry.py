"""shard registry: `shards` table and `orgs.shard_id`

Introduces the routing layer for per-org databases (see app/db/routing.py)
without moving a single byte. Every existing org is backfilled to
`settings.DEFAULT_SHARD_ID`, which — with `DB_SHARD_DSNS` unset — maps to
`DATABASE_URL`. The deployment therefore keeps one database, one pool and
identical behaviour; only the *ability* to point an org elsewhere is new.

`shards` holds no DSN. The authoritative shard list and every credential live
in the `DB_SHARD_DSNS` container-app secret, so the request path never touches
Key Vault and a leaked row from this table leaks nothing. What is stored here
is descriptive: a human label, and whether the shard still takes new orgs.

The FK on `orgs.shard_id` is `ON DELETE RESTRICT` on purpose: deleting a shard
row while orgs still point at it would silently reroute them to the default
shard, which is a database that does not hold their data.

Revision ID: 194
Revises: 193
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "194"
down_revision: Union[str, None] = "193"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    from app.core.config import settings

    op.create_table(
        "shards",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("label", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("is_accepting_new_orgs", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )

    default_shard = settings.DEFAULT_SHARD_ID
    conn = op.get_bind()
    # Seed a row for every shard the deployment is configured with, not just
    # the default: an operator who added a DSN expects to see it here, and an
    # org cannot be placed on a shard with no row (the FK below).
    for shard_id in sorted(settings.shard_dsns):
        conn.execute(
            sa.text(
                "INSERT INTO shards (id, label, is_accepting_new_orgs, created_at, updated_at) "
                "VALUES (:id, :label, true, now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": shard_id, "label": "control database" if shard_id == default_shard else ""},
        )

    op.add_column("orgs", sa.Column("shard_id", sa.String(length=64), nullable=True))
    op.create_index("ix_orgs_shard_id", "orgs", ["shard_id"])
    op.create_foreign_key(
        "fk_orgs_shard_id", "orgs", "shards", ["shard_id"], ["id"], ondelete="RESTRICT"
    )

    # Backfill. NULL would also resolve to the default shard at runtime, but an
    # explicit value makes "which orgs are still unplaced" a question the
    # database can answer once real shards exist.
    updated = conn.execute(
        sa.text("UPDATE orgs SET shard_id = :s WHERE shard_id IS NULL"), {"s": default_shard}
    ).rowcount
    log.info("194: shard registry created; %d org(s) placed on %s", updated, default_shard)


def downgrade() -> None:
    op.drop_constraint("fk_orgs_shard_id", "orgs", type_="foreignkey")
    op.drop_index("ix_orgs_shard_id", table_name="orgs")
    op.drop_column("orgs", "shard_id")
    op.drop_table("shards")
