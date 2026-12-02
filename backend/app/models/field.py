import uuid
from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base, TimestampMixin


class Field(Base, TimestampMixin):
    __tablename__ = "fields"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    table_id: Mapped[str] = mapped_column(String(36), ForeignKey("tables.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)  # display label shown in UI / published app
    field_type: Mapped[str] = mapped_column(String(50), nullable=False)  # "text"|"number"|"date"|"boolean"|"file"|"user"|"formula"
    is_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_unique: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_indexed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_primary_key: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # User-defined read-only flag. Like `is_system` / formulas, it blocks
    # writes from interactive surfaces (table inline grid, form submit,
    # child-table cells). System/internal writes (workflows, imports, API
    # calls passing `actor_id=None`) bypass it so background processes can
    # still populate the column.
    is_readonly: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    formula: Mapped[str | None] = mapped_column(Text, nullable=True)
    related_table_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    linked_form_id: Mapped[str | None] = mapped_column(String(36), nullable=True, default=None)
    display_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Default value applied when a record is created without a value for this field.
    # May be a literal ("Open", "5") or a token: {{today}}, {{now}}, {{current_user}}, {{uuid}}.
    default_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "Also fill" map for a LINK column — [{"source_column", "target_field_name",
    # "source"?}]. When the link gets a value, the linked user / record / lookup
    # option's `source_column` is copied into `target_field_name` on this row
    # (server-side, every write path). Snapshot semantics: only fills targets
    # the caller didn't send. See app/services/link_service.py.
    auto_populate: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # What this column links to, for columns whose storage type doesn't say so
    # (a text/uuid column built by the AI builder, say) plus link-wide display
    # settings: {"kind": "user"|"table"|"lookup", "table_id"?, "lookup_id"?,
    # "display_field"?}. A `user` / `lookup` field_type or a `related_table_id`
    # takes precedence for kind and target. Link settings live on the field —
    # the table is shared, so the link behaves the same in every app.
    link_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Display format for formula fields: 'currency' | 'percent' | 'number' |
    # 'date' | 'datetime' | None (plain text). For non-formula fields,
    # display follows the column's `field_type` and this column is ignored.
    result_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Per-field config for `sequence` field type:
    # {"prefix": "INV-", "start": 1000, "increment": 1}
    # Counter is held in a real PG SEQUENCE named `seq_field_{id}` (created
    # in provisioning), not in this column — this just records the init
    # parameters for re-creating the sequence on revert / re-provision.
    sequence_config: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Per-column attachment storage mode for `file`/`svg` fields:
    # "blob" = upload to Azure Blob and store a `pikeblob:` reference;
    # null/"embedded" = store the file inline in the column (legacy default).
    attachment_storage: Mapped[str | None] = mapped_column(String(20), nullable=True)
