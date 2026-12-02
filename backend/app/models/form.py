import uuid
from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import JSON
from app.db.base import Base, TimestampMixin


class Form(Base, TimestampMixin):
    __tablename__ = "forms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(String(36), ForeignKey("apps.id", ondelete="CASCADE"), nullable=False, index=True)
    table_id: Mapped[str] = mapped_column(String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    steps_config: Mapped[list | None] = mapped_column(JSON, nullable=True)
    success_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Deprecated — old inline child-row sections. Always NULL in active
    # data after migration 119; the column stays for back-compat. Use
    # `data_grid_attachments` instead.
    child_sections: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Embedded DataGrids scoped to a parent record, one per attachment.
    # Shape: list of `{ relationship_id, data_grid_id, label?, tab_index? }`.
    # The form renderer filters the embedded grid by the relationship's
    # FK column so only related rows show.
    data_grid_attachments: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # How the form lays itself out: `{"related": "below" | "tabs"}`. NULL is
    # automatic — related grids sit below the form's fields (a record page:
    # header on top, its lines underneath); "tabs" keeps each grid on its tab.
    layout_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class FormField(Base, TimestampMixin):
    __tablename__ = "form_fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    form_id: Mapped[str] = mapped_column(String(36), ForeignKey("forms.id", ondelete="CASCADE"), nullable=False, index=True)
    field_id: Mapped[str] = mapped_column(String(36), ForeignKey("fields.id", ondelete="CASCADE"), nullable=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Per-form read-only toggle (PITAI-304). When true the rendered form shows
    # this field as display-only — independent of the table column's own
    # `is_readonly`, so the same column can be editable in one form, locked here.
    is_readonly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    col_span: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    field_type_override: Mapped[str | None] = mapped_column(String(50), nullable=True)
    visibility_condition: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    step_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validation_rules: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # When `field_type_override` is "lookup", this references the Lookup
    # definition that drives the dropdown — same pattern as DataGrid column
    # overrides. NULL when no override (or override is to something else).
    lookup_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # For a relation/Table-Link field: which parent column the picker/label
    # shows. NULL = the first non-system parent field (auto default).
    relation_display_field: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # When this field is a lookup, the mapping of lookup column → other form
    # field. On pick, each source lookup column is copied into the target
    # form field (referenced by its table field_id). Mirrors the DataGrid
    # column-override `lookup_field_map`. Shape: [{"source": str, "target": str}].
    lookup_field_map: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # When this field is a relation/Table-Link, the mapping of a column FROM the
    # linked table → another form field. On picking a related record, each
    # source column of that record is copied into the target form field
    # (referenced by its table field_id). The "join" pull-through.
    # Shape: [{"source": str, "target": str}].
    relation_field_map: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # The table this field links to when it is rendered as a Table-Link but the
    # underlying column is NOT a physical foreign key (no Field.related_table_id).
    # Lets the form builder turn any column into a record-picker into a chosen
    # table — the runtime picker resolves the target table from here. NULL when
    # the column is already a real FK (use its related_table_id instead).
    relation_table_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
