import uuid
from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class TableRelationship(Base, TimestampMixin):
    __tablename__ = "table_relationships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Which app drew it, if any — a relationship belongs to the org's data model.
    app_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True)
    from_table_id: Mapped[str] = mapped_column(String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False)
    to_table_id: Mapped[str] = mapped_column(String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(50), nullable=False)  # "one_to_one"|"one_to_many"|"many_to_many"
    from_field_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("fields.id", ondelete="SET NULL"), nullable=True)
    to_field_id: Mapped[str | None] = mapped_column(String(36), nullable=True)        # 'id' or a field UUID
    fk_column_name: Mapped[str | None] = mapped_column(String(255), nullable=True)    # physical FK col (1:1 / 1:N)
    junction_table_name: Mapped[str | None] = mapped_column(String(255), nullable=True)  # physical junction table (N:M)
    canvas_x: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    canvas_y: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
