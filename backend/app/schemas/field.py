from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel


class AutoPopulateRule(BaseModel):
    """One "also fill" mapping: when this field gets a value, copy
    `source_column` of what it points at into `target_field_name`.

    - lookup fields: `source_column` is `value`, `label` or a lookup extra.
    - user fields (field_type 'user', or `source='user'` on a text/uuid column
      that stores a user id): `source_column` is `id`, `full_name` or `email`.
    """
    source_column: str
    target_field_name: str
    source: Optional[Literal["lookup", "user", "table"]] = None


class LinkConfig(BaseModel):
    """What a column links to and how it shows. See Field.link_config."""
    kind: Optional[Literal["user", "table", "lookup"]] = None
    table_id: Optional[str] = None
    lookup_id: Optional[str] = None
    display_field: Optional[str] = None


class SequenceConfig(BaseModel):
    """Init parameters for an auto-numbering `sequence` field. The actual
    counter lives in a Postgres SEQUENCE; these values are only used at
    field-create time to set START / INCREMENT."""
    prefix: str = ""
    start: int = 1
    increment: int = 1


class FieldCreate(BaseModel):
    name: str
    label: Optional[str] = None
    field_type: str
    is_required: bool = False
    is_unique: bool = False
    is_indexed: bool = False
    is_readonly: bool = False
    formula: Optional[str] = None
    related_table_id: Optional[str] = None
    linked_form_id: Optional[str] = None
    display_order: int = 0
    default_value: Optional[str] = None
    auto_populate: Optional[list[AutoPopulateRule]] = None
    link_config: Optional[LinkConfig] = None
    result_format: Optional[str] = None
    sequence_config: Optional[SequenceConfig] = None
    attachment_storage: Optional[str] = None  # "blob" | None (embedded)


class FieldUpdate(BaseModel):
    name: Optional[str] = None
    label: Optional[str] = None
    field_type: Optional[str] = None
    is_required: Optional[bool] = None
    is_unique: Optional[bool] = None
    is_indexed: Optional[bool] = None
    is_readonly: Optional[bool] = None
    formula: Optional[str] = None
    related_table_id: Optional[str] = None
    linked_form_id: Optional[str] = None
    display_order: Optional[int] = None
    default_value: Optional[str] = None
    auto_populate: Optional[list[AutoPopulateRule]] = None
    link_config: Optional[LinkConfig] = None
    result_format: Optional[str] = None
    sequence_config: Optional[SequenceConfig] = None
    attachment_storage: Optional[str] = None  # "blob" | None (embedded)


class FieldResponse(BaseModel):
    id: str
    table_id: str
    name: str
    label: Optional[str] = None
    field_type: str
    is_required: bool
    is_unique: bool
    is_indexed: bool
    is_readonly: bool = False
    is_system: bool = False
    is_primary_key: bool = False
    formula: Optional[str] = None
    related_table_id: Optional[str] = None
    linked_form_id: Optional[str] = None
    display_order: int
    default_value: Optional[str] = None
    auto_populate: Optional[list[AutoPopulateRule]] = None
    link_config: Optional[LinkConfig] = None
    result_format: Optional[str] = None
    sequence_config: Optional[SequenceConfig] = None
    attachment_storage: Optional[str] = None  # "blob" | None (embedded)
    created_at: datetime
    updated_at: datetime
    # Per-request, per-role field-security flags (not stored on the model).
    # Set by the fields-list endpoint from the caller's role permissions so the
    # frontend can mask hidden values and lock hidden/read-only cells on data
    # surfaces. Always False for admins/super-admins (exempt).
    restricted_hidden: bool = False
    restricted_readonly: bool = False

    model_config = {"from_attributes": True}
