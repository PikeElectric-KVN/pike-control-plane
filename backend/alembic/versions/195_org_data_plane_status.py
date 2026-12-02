"""org quiesce flag: `orgs.data_plane_status`

The switch that makes a per-org move safe. While an org is `moving`, its record
data is being copied from one shard to another and neither copy is
authoritative: the source is about to be stale and the target is incomplete.
Serving a read from either is wrong, and serving a WRITE is worse — it lands on
the source after the copy has passed that row and is then lost on the flip.

So the flag is enforced in `shard_for_org` (app/db/routing.py), the one function
every data-plane access already goes through, and it raises a 503 with
`Retry-After` rather than routing the statement anywhere. Control-plane access
is deliberately untouched: an org being moved can still be listed, inspected and
administered, because none of that reads a record.

Two values only, and a CHECK to keep it that way:

* `active` — normal. Every org starts here and every org ends here.
* `moving`  — quiesced for a move. Set by scripts/move_org.py, cleared by it.

There is no `read_only` value. It would be a third routing state to reason about
in exchange for letting reads through a window measured in minutes, and a read
served from a shard that is mid-copy can already be inconsistent with itself.

Revision ID: 195
Revises: 194
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "195"
down_revision: Union[str, None] = "194"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    op.add_column(
        "orgs",
        sa.Column(
            "data_plane_status",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
    )
    op.create_check_constraint(
        "ck_orgs_data_plane_status",
        "orgs",
        "data_plane_status IN ('active', 'moving')",
    )
    # No index: this column is only ever read by org id, alongside `shard_id`,
    # on a primary-key lookup that is already cached in-process.
    log.info("195: orgs.data_plane_status added; every org is 'active'")


def downgrade() -> None:
    op.drop_constraint("ck_orgs_data_plane_status", "orgs", type_="check")
    op.drop_column("orgs", "data_plane_status")
