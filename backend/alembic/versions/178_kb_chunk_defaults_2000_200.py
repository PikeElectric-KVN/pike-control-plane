"""Default new knowledge bases to chunk_size 2000 / chunk_overlap 200.

The old 1000/150 defaults produce ~250-token chunks — too small for long-form
drafting agents and prone to slicing the markdown tables Azure Document
Intelligence extraction preserves; big contracts also burned through the
MAX_CHUNKS ingestion cap. 2000/200 (~500-token chunks) is the new default for
NEW knowledge bases only: existing rows keep whatever they have (their chunks
were built at that size; changing them without a reindex helps nothing). The
ORM default in models/knowledge_base.py is the value that actually applies on
insert — this migration keeps the column server defaults in sync with it.
"""
import sqlalchemy as sa
from alembic import op

revision = "178"
down_revision = "177"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "knowledge_bases", "chunk_size",
        existing_type=sa.Integer(), existing_nullable=False,
        server_default="2000",
    )
    op.alter_column(
        "knowledge_bases", "chunk_overlap",
        existing_type=sa.Integer(), existing_nullable=False,
        server_default="200",
    )


def downgrade() -> None:
    op.alter_column(
        "knowledge_bases", "chunk_size",
        existing_type=sa.Integer(), existing_nullable=False,
        server_default="1000",
    )
    op.alter_column(
        "knowledge_bases", "chunk_overlap",
        existing_type=sa.Integer(), existing_nullable=False,
        server_default="150",
    )
