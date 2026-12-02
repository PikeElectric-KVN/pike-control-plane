"""create runtimes table"""
from typing import Union
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect

revision: str = "051"
down_revision: Union[str, None] = "050"


def upgrade() -> None:
    bind = op.get_bind()
    tables = sa_inspect(bind).get_table_names()
    if "runtimes" in tables:
        return

    op.create_table(
        "runtimes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("org_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("key_prefix", sa.String(30), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("status", sa.String(20), nullable=False, server_default="offline"),
        sa.Column("last_heartbeat", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_runtimes_org_id", "runtimes", ["org_id"])
    op.create_index("ix_runtimes_key_hash", "runtimes", ["key_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("runtimes")
