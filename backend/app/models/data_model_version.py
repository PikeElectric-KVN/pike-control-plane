import uuid

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class DataModelVersion(Base, TimestampMixin):
    """A published snapshot of an ORG's data model — its tables, fields and
    relationships.

    The org-level counterpart to `AppVersion`. Apps have had publishable,
    comparable versions for a while; the data model they sit on has not, so
    "does staging hold the same schema as production" was only answerable by
    eye. Since tables stopped belonging to apps, the model is an org asset in
    its own right and gets its own version line.

    Two columns carry the identity, and they answer different questions:

    * `version_number` is the human-facing release. It is deliberately NOT
      per-install: an import lands the target on the SOURCE's number, so "v7"
      names one model in every org and every environment.
    * `fingerprint` is the proof. A hash of the normalised model (see
      `DataModelService.fingerprint`), it is what catches a column added by
      hand after v7 was published — drift the number alone cannot see.
    """

    __tablename__ = "data_model_versions"
    __table_args__ = (
        # `PublishingService.publish_at` has no such index behind
        # (app_id, version_number) and says so — a pre-flight check is all that
        # stops two rows claiming one number. Here the database enforces it, so
        # a concurrent publish fails loudly instead of making the number
        # ambiguous in exactly the way versions exist to prevent.
        UniqueConstraint("org_id", "version_number", name="uq_data_model_version_org_number"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # SHA-256 hex of the normalised model at publish time. Compare against a
    # freshly computed one to detect local drift; compare across installs to
    # prove two orgs hold the same schema.
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    # The model as published: enough to say what changed between two versions
    # without needing both bundles.
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    release_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
