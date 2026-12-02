"""shard read-replica policy: `shards.reads_from_replica` + `max_replica_lag_seconds`

The operator switches for the read-replica layer (app/db/routing.py). Adding
them changes nothing on its own: `reads_from_replica` defaults to false, and
with `DB_SHARD_REPLICA_DSNS` unset there is no replica to route to anyway.

Why these live in the table and not in settings
-----------------------------------------------
Same reason `is_accepting_new_orgs` does. They are turned on and off per shard,
during an incident as often as during a rollout, and a redeploy is too slow to
be a useful control. What must NOT live here is the DSN — credentials stay in
the `DB_SHARD_REPLICA_DSNS` container-app secret, so a leaked `shards` row still
leaks nothing. The table says *whether* to use a replica; the secret says which.

Both columns are read on the request path, so `shard_policy()` caches them
in-process for SHARD_MAP_TTL_SECONDS. A change made here therefore reaches other
backend replicas within one TTL, not instantly — the same convergence the
org -> shard map already has.

`max_replica_lag_seconds` is nullable on purpose: NULL means "inherit
REPLICA_MAX_LAG_SECONDS", which is a different statement from 0 ("no lag
tolerated"), and a NOT NULL column with a default cannot express it.

Revision ID: 198
Revises: 197
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "198"
down_revision: Union[str, None] = "197"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    op.add_column(
        "shards",
        sa.Column(
            "reads_from_replica",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "shards",
        sa.Column("max_replica_lag_seconds", sa.Integer(), nullable=True),
    )
    # A negative threshold would skip every replica forever while looking like a
    # configuration, not a mistake. Zero is allowed and meaningful: "only a
    # standby that has replayed everything".
    op.create_check_constraint(
        "ck_shards_max_replica_lag_seconds",
        "shards",
        "max_replica_lag_seconds IS NULL OR max_replica_lag_seconds >= 0",
    )
    log.info("198: shard replica policy added; every shard reads from its writer")


def downgrade() -> None:
    op.drop_constraint("ck_shards_max_replica_lag_seconds", "shards", type_="check")
    op.drop_column("shards", "max_replica_lag_seconds")
    op.drop_column("shards", "reads_from_replica")
