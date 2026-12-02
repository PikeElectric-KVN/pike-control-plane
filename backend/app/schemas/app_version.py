from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class AppVersionCreate(BaseModel):
    app_id: str
    version_number: int
    snapshot: dict
    release_notes: Optional[str] = None
    published_by: Optional[str] = None
    reverted_from: Optional[int] = None


class AppVersionUpdate(BaseModel):
    release_notes: Optional[str] = None


class AppVersionResponse(BaseModel):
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
