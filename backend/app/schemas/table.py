from datetime import datetime
from typing import Optional
from pydantic import BaseModel
from app.schemas.field import FieldResponse


class TableCreate(BaseModel):
    name: str
    display_name: Optional[str] = None
    description: Optional[str] = None


class TableUpdate(BaseModel):
    name: Optional[str] = None
    display_name: Optional[str] = None
    description: Optional[str] = None
    # Title column for records ("" clears back to automatic).
    display_field: Optional[str] = None


class TableResponse(BaseModel):
    """A table is scoped to an org, not to an app — there is no owner to report.
    Every table in the org is equally available to every app in it."""

    id: str
    org_id: str
    name: str
    display_name: Optional[str] = None
    physical_table_name: str
    description: Optional[str] = None
    display_field: Optional[str] = None
    # Set when this is a READ-ONLY copy of another org's shared table.
    share_subscription_id: Optional[str] = None
    # {provider_org_name, share_name, status, last_synced_at, last_error} for a copy.
    replica: Optional[dict] = None
    fields: list[FieldResponse] = []
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class OrgTableResponse(BaseModel):
    id: str
    name: str
