from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


class AppCreate(BaseModel):
    name: str
    description: Optional[str] = None


class AppUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    icon_color: Optional[str] = None
    status: Optional[str] = None
    config: Optional[dict[str, Any]] = None


class AppResponse(BaseModel):
    id: str
    org_id: str
    name: str
    description: Optional[str] = None
    icon: Optional[str] = None
    icon_color: Optional[str] = None
    status: str
    current_version_id: Optional[str] = None
    # The same app across environments (see App.lineage_id).
    lineage_id: Optional[str] = None
    created_by: Optional[str] = None
    config: dict[str, Any] = {}
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PublishRequest(BaseModel):
    release_notes: Optional[str] = None


class VersionResponse(BaseModel):
    id: str
    app_id: str
    version_number: int
    snapshot: dict
    release_notes: Optional[str] = None
    published_by: Optional[str] = None
    reverted_from: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DiffResponse(BaseModel):
    from_version: int
    to_version: int
    changes: dict[str, Any]
