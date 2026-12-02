"""form_fields.relation_table_id

Adds the chosen target table for a form field rendered as a Table-Link when the
underlying column is NOT a physical foreign key. Lets the form builder turn any
column into a record-picker into a chosen table; the runtime picker resolves the
target table from here (falling back to Field.related_table_id for real FKs).
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic. Alembic loads this module and reads
# these module-level names by attribute, so they are required globals — not
# dead code, despite not being referenced within this file.
revision: str = "151"
down_revision: Union[str, None] = "150"


def upgrade() -> None:
    op.add_column("form_fields", sa.Column("relation_table_id", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("form_fields", "relation_table_id")
