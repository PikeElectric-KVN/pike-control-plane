import uuid
from sqlalchemy import JSON, Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class Org(Base, TimestampMixin):
    __tablename__ = "orgs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    members_can_create_apps: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    app_creation_role: Mapped[str] = mapped_column(String(50), nullable=False, default="admin")
    # Postgres schema that owns every physical table for every app in this org.
    # Nullable only so an org row can be INSERTed before the schema is
    # provisioned (and so migration 191 can backfill); `OrgService.ensure_org_schema`
    # fills it in before any table is created.
    db_schema: Mapped[str | None] = mapped_column(String(63), unique=True, nullable=True)
    # Shard (Postgres server) holding this org's record data — see
    # app/db/routing.py. NULL resolves to settings.DEFAULT_SHARD_ID, which is
    # how a freshly created org reads until it is placed.
    shard_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("shards.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # "active" | "moving". `moving` quiesces the org's DATA plane only:
    # `shard_for_org` raises 503 rather than routing a record read or write
    # while the copy runs. Control-plane access is unaffected, so the org stays
    # administrable throughout. Written only by scripts/move_org.py.
    data_plane_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    # The DB Designer canvas — {node_positions, viewport}. On the org because
    # the designer is: every table in the org is on it, so one arrangement of
    # them per org, not one per app. `App.designer_canvas` is the legacy copy.
    designer_canvas: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class OrgMembership(Base, TimestampMixin):
    __tablename__ = "org_memberships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(50), nullable=False)  # "owner", "admin", "member"
