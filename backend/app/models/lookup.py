import uuid
from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON
from app.db.base import Base, TimestampMixin


class Lookup(Base, TimestampMixin):
    __tablename__ = "lookups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Lookup lists are org-wide reference data, like tables: any app in the
    # org can use one. `app_id` is the app it was created in (its editors);
    # deleting that app keeps the list (SET NULL) because other apps' link
    # columns may depend on it.
    org_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("orgs.id", ondelete="CASCADE"), nullable=True, index=True)
    app_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("apps.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    lookup_type: Mapped[str] = mapped_column(String(20), nullable=False)  # 'static' | 'sql'
    # Static rows. Each option is {value, label, color?, ...arbitrary_extras}.
    # Extras are stored as direct keys on the dict (any key not in
    # {value, label, color}). `color` is a "#RRGGBB" presentation hint for the
    # status chip and is deliberately not treated as an extra — see
    # LookupService.resolve.
    options: Mapped[list | None] = mapped_column(JSON, nullable=True)
    sql_query: Mapped[str | None] = mapped_column(Text, nullable=True)  # SELECT with {table_name} placeholders
    value_field: Mapped[str | None] = mapped_column(String(255), nullable=True)
    label_field: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Optional column metadata: [{name, label}]. For SQL lookups this is auto-populated
    # from a SELECT preview the first time the user runs it. For static lookups, it lists
    # the names of extra columns (beyond value/label) the user authored. Used by the
    # auto-populate UI on the lookup-typed field's editor.
    columns: Mapped[list | None] = mapped_column(JSON, nullable=True)
