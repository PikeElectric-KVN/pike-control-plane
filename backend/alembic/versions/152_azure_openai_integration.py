"""allow azure_openai integration type; drop stale openai embedding rows

Embeddings move from OpenAI (api.openai.com) to Azure OpenAI (Azure AI Foundry).
The integration now carries an API key plus endpoint, deployment (EMBEDDING_MODEL),
and API version in metadata. The old 'openai' integration rows held only a bare
key with no Azure routing info, so they're removed here.

Revision ID: 152
Revises: 151
Create Date: 2026-06-11
"""
from __future__ import annotations

from alembic import op

revision = "152"
down_revision = "151"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Allow the azure_openai integration type ('openai' kept for clean down-migrate).
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_openai', 'azure_blob')",
    )

    # 2. Remove now-unusable bare-key OpenAI embedding integrations.
    op.execute("DELETE FROM app_integrations WHERE integration_type = 'openai'")


def downgrade() -> None:
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_blob')",
    )
