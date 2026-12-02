import uuid
from sqlalchemy import ForeignKey, Index, JSON, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class App(Base, TimestampMixin):
    __tablename__ = "apps"
    __table_args__ = (Index("uq_apps_org_lineage", "org_id", "lineage_id", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str | None] = mapped_column(String(100), nullable=True)
    icon_color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="draft")  # "draft" | "published"
    # Stable identity of "this app" ACROSS environments. A fresh app's lineage
    # is its own id; an app imported/promoted from another environment keeps
    # the source's lineage, so Dev's Stipend App and Prod's Stipend App are
    # recognisably the same app even after a rename. Unique per org.
    lineage_id: Mapped[str] = mapped_column(String(36), nullable=False)
    current_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    designer_canvas: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {node_positions, viewport}
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default='{}')
    # NOTE: `db_schema` used to live here (one Postgres schema per app). Physical
    # tables are now provisioned into the *org's* schema (`orgs.db_schema`) so
    # apps in one org can share tables without cross-schema references. Resolve
    # the schema via OrgService.ensure_org_schema(org_id), never from the app.


@event.listens_for(App, "before_insert")
def _default_lineage(_mapper, _connection, target: App) -> None:
    if not target.id:
        target.id = str(uuid.uuid4())
    if not target.lineage_id:
        target.lineage_id = target.id
