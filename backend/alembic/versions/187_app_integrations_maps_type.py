"""allow integration_type='maps' on app_integrations

The basemap tile provider (and its API key) is stored like any other per-app
third-party credential, so map widgets can be pointed at CARTO / Google /
MapTiler / Stadia / Mapbox instead of the hardcoded keyless CARTO URL that
started returning watermarked tiles when CARTO began requiring a key.

Only the CHECK constraint changes — `app_integrations` already has the
`encrypted_value` + `metadata_json` columns the provider config needs.

Revision ID: 187
Revises: 186
Create Date: 2026-09-21
"""
from __future__ import annotations

from alembic import op

revision = "187"
down_revision = "186"
branch_labels = None
depends_on = None

_OLD = "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_openai', 'azure_blob')"
_NEW = "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_openai', 'azure_blob', 'maps')"


def upgrade() -> None:
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint("ck_app_integrations_type", "app_integrations", _NEW)


def downgrade() -> None:
    # Drop any rows the new type allowed, or the old constraint cannot be restored.
    op.execute("DELETE FROM app_integrations WHERE integration_type = 'maps'")
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint("ck_app_integrations_type", "app_integrations", _OLD)
