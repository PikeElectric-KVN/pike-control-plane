"""Give an org's data model its own version line.

Apps have been publishable and comparable for a while (`app_versions`); the
tables they sit on have not. Since tables stopped belonging to apps (205) the
data model is an org asset in its own right, and "does staging hold the same
schema as production" needs an answer that is not "look at both".

Two columns carry that answer. `version_number` is the human-facing release and
is deliberately not per-install — an import lands the target on the SOURCE's
number, so v7 names one model everywhere. `fingerprint` is the proof: a hash of
the normalised model, which is what catches a column added by hand after v7 was
published. The number alone cannot see that.

Unlike `app_versions`, (org_id, version_number) is unique in the DATABASE. The
equivalent check for apps is application-level only, and a pre-flight read is
all that stands between two concurrent publishes and one ambiguous number.

Revision ID: 206
Revises: 205
"""
from alembic import op
import sqlalchemy as sa

revision = "206"
down_revision = "205"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_model_versions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("org_id", sa.String(length=36), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("release_notes", sa.Text(), nullable=True),
        sa.Column("published_by", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["org_id"], ["orgs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "org_id", "version_number", name="uq_data_model_version_org_number"
        ),
    )
    op.create_index(
        "ix_data_model_versions_org_id", "data_model_versions", ["org_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_data_model_versions_org_id", table_name="data_model_versions")
    op.drop_table("data_model_versions")
