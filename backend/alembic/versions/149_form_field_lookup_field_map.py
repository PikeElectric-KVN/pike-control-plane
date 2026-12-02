"""form_fields.lookup_field_map

Adds the lookup→form-field column mapping to a form field. When the field is a
lookup, each {"source": lookup_column, "target": table_field_id} entry copies a
picked lookup row's column into another form field on selection. Mirrors the
DataGrid column-override `lookup_field_map`.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic. Alembic loads this module and reads
# these module-level names by attribute, so they are required globals — not
# dead code, despite not being referenced within this file.
revision: str = "149"
down_revision: Union[str, None] = "148"


def upgrade() -> None:
    op.add_column("form_fields", sa.Column("lookup_field_map", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("form_fields", "lookup_field_map")
