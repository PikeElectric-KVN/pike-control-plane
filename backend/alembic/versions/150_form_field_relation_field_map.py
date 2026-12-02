"""form_fields.relation_field_map

Adds the relation→form-field column mapping to a form field. When the field is a
relation/Table-Link, each {"source": linked_table_column, "target": table_field_id}
entry copies a picked related record's column into another form field — the
"join" pull-through. Mirrors `lookup_field_map`.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic. Alembic loads this module and reads
# these module-level names by attribute, so they are required globals — not
# dead code, despite not being referenced within this file.
revision: str = "150"
down_revision: Union[str, None] = "149"


def upgrade() -> None:
    op.add_column("form_fields", sa.Column("relation_field_map", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("form_fields", "relation_field_map")
