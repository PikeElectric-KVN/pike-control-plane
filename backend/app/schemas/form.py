from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


class FormCreate(BaseModel):
    table_id: str
    name: str
    description: Optional[str] = None
    is_public: bool = False


class FormUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    is_public: Optional[bool] = None
    steps_config: Optional[list[dict[str, Any]]] = None
    success_config: Optional[dict[str, Any]] = None
    child_sections: Optional[list[dict[str, Any]]] = None
    data_grid_attachments: Optional[list[dict[str, Any]]] = None
    layout_config: Optional[dict[str, Any]] = None


class FormResponse(BaseModel):
    id: str
    app_id: str
    table_id: str
    name: str
    description: Optional[str] = None
    is_public: bool
    steps_config: Optional[list[dict[str, Any]]] = None
    success_config: Optional[dict[str, Any]] = None
    child_sections: Optional[list[dict[str, Any]]] = None
    data_grid_attachments: Optional[list[dict[str, Any]]] = None
    layout_config: Optional[dict[str, Any]] = None
    field_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FormFieldCreate(BaseModel):
    field_id: str
    display_order: int = 0
    is_required: bool = False
    is_readonly: bool = False
    label: Optional[str] = None
    visibility_condition: Optional[dict[str, Any]] = None
    step_number: int = 0
    validation_rules: Optional[list[dict[str, Any]]] = None


class FormFieldUpdate(BaseModel):
    display_order: Optional[int] = None
    is_required: Optional[bool] = None
    is_readonly: Optional[bool] = None
    label: Optional[str] = None
    col_span: Optional[int] = None
    field_type_override: Optional[str] = None
    visibility_condition: Optional[dict[str, Any]] = None
    step_number: Optional[int] = None
    validation_rules: Optional[list[dict[str, Any]]] = None
    lookup_id: Optional[str] = None
    relation_display_field: Optional[str] = None
    lookup_field_map: Optional[list[dict[str, Any]]] = None
    relation_field_map: Optional[list[dict[str, Any]]] = None
    relation_table_id: Optional[str] = None


class FormFieldResponse(BaseModel):
    id: str
    form_id: str
    field_id: str
    display_order: int
    is_required: bool
    is_readonly: bool = False
    label: Optional[str] = None
    col_span: int = 2
    field_type_override: Optional[str] = None
    visibility_condition: Optional[dict[str, Any]] = None
    step_number: int = 0
    validation_rules: Optional[list[dict[str, Any]]] = None
    lookup_id: Optional[str] = None
    relation_display_field: Optional[str] = None
    lookup_field_map: Optional[list[dict[str, Any]]] = None
    relation_field_map: Optional[list[dict[str, Any]]] = None
    relation_table_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class FormSubmitRequest(BaseModel):
    data: dict[str, Any] = {}
    # child_records: per-section list of rows. Each row is a dict of column→value.
    # If a row has an "id" key matching an existing child record, it's UPDATED.
    # Rows without an "id" are INSERTED.
    child_records: dict[str, list[dict[str, Any]]] = {}
    # child_deletes: per-section list of record_ids to DELETE.
    child_deletes: dict[str, list[str]] = {}
    record_id: Optional[str] = None  # if set → update existing record instead of creating
    context_values: dict[str, Any] = {}  # field name → value, applied regardless of form fields
