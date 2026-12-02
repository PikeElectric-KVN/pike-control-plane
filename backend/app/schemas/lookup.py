from datetime import datetime
from typing import Any
from pydantic import BaseModel, model_validator


class LookupColumn(BaseModel):
    """Metadata for one column in a multi-column lookup."""
    name: str
    label: str | None = None


class LookupOption(BaseModel):
    """One row of a resolved lookup. `value` is the key (stored on the picking
    record), `label` is what humans see, and `extras` carries every other
    column from the lookup row keyed by column name.

    `color` is an optional "#RRGGBB" used to render this option as a colored
    status chip wherever it appears. It is a presentation hint, not data: for
    static lookups it is kept OUT of `extras` so it doesn't show up as a
    user-authored column in the lookup editor or the auto-populate picker."""
    value: str
    label: str
    color: str | None = None
    extras: dict[str, Any] = {}


class LookupCreate(BaseModel):
    name: str
    description: str | None = None
    lookup_type: str  # 'static' | 'sql'
    options: list[dict[str, Any]] | None = None
    sql_query: str | None = None
    value_field: str | None = None
    label_field: str | None = None
    columns: list[LookupColumn] | None = None


class LookupUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    lookup_type: str | None = None
    options: list[dict[str, Any]] | None = None
    sql_query: str | None = None
    value_field: str | None = None
    label_field: str | None = None
    columns: list[LookupColumn] | None = None


_SYSTEM_DESCRIPTIONS = {"__system:roles__"}


class LookupResponse(BaseModel):
    id: str
    # The app the list was created in (None once that app is deleted) — lists
    # themselves are org-wide and usable from every app in the org.
    app_id: str | None = None
    org_id: str | None = None
    app_name: str | None = None
    name: str
    description: str | None = None
    lookup_type: str
    options: list[dict[str, Any]] | None = None
    sql_query: str | None = None
    value_field: str | None = None
    label_field: str | None = None
    columns: list[LookupColumn] | None = None
    is_system: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @model_validator(mode="after")
    def _set_is_system(self) -> "LookupResponse":
        self.is_system = self.description in _SYSTEM_DESCRIPTIONS
        return self
