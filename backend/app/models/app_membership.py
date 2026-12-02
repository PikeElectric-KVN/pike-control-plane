import uuid
from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class AppMembership(Base, TimestampMixin):
    __tablename__ = "app_memberships"
    __table_args__ = (UniqueConstraint("app_id", "user_id", name="uq_app_membership"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    role_id: Mapped[str] = mapped_column(String(36), ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False)
    # Surface gate: a portal-only member can use the published app per their role
    # but cannot reach the builder/configuration surface. Not a permission downgrade.
    portal_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
