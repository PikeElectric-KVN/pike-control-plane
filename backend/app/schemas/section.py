from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, field_validator

# Reuse the custom-page content validator (size caps + chat-history trimming) so
# section content is bounded exactly like a custom page's.
from app.schemas.report import _validate_custom_content


class SectionCreate(BaseModel):
    name: str
    description: Optional[str] = None
    content: Optional[dict[str, Any]] = None
    display_order: int = 0

    _check_content = field_validator("content")(_validate_custom_content)


class SectionUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    content: Optional[dict[str, Any]] = None
    display_order: Optional[int] = None

    _check_content = field_validator("content")(_validate_custom_content)


class SectionReorderRequest(BaseModel):
    ordered_ids: list[str]


class SectionResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: Optional[str] = None
    content: Optional[dict[str, Any]] = None
    published_content: Optional[dict[str, Any]] = None
    display_order: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
