from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class DataGridCreate(BaseModel):
    table_id: str
    name: str
    description: str | None = None
    default_view_id: str | None = None
    column_overrides: dict | None = None
    is_editable: bool = True
    save_mode: str = "batch"  # "cell" | "row" | "batch"
    # Both default OFF — a new grid gets neither the pinned leading column nor
    # the totals band until an author asks for them.
    freeze_first_column: bool = False
    show_totals_row: bool = False


class DataGridUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    default_view_id: str | None = None
    column_overrides: dict | None = None
    is_editable: bool | None = None
    save_mode: str | None = None
    freeze_first_column: bool | None = None
    show_totals_row: bool | None = None


class DataGridResponse(BaseModel):
    id: str
    app_id: str
    table_id: str
    default_view_id: str | None
    name: str
    description: str | None
    column_overrides: dict
    is_editable: bool
    save_mode: str
    freeze_first_column: bool
    show_totals_row: bool
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True
