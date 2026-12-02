import json
from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, field_validator


def _parse_snapshot(v: Any) -> Any:
    """Coerce JSON strings to dicts (handles any driver that returns JSON as text)."""
    if v is None:
        return None
    if isinstance(v, str):
        try:
            parsed = json.loads(v)
            return parsed if isinstance(parsed, dict) else None
        except (json.JSONDecodeError, ValueError):
            return None
    return v if isinstance(v, dict) else None


class AuditEventResponse(BaseModel):
    id: str
    org_id: str
    app_id: Optional[str] = None
    actor_id: Optional[str] = None
    actor_name: Optional[str] = None
    actor_email: Optional[str] = None
    actor_ip: Optional[str] = None
    trace_id: Optional[str] = None
    event_category: str
    event_type: str
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    before_snapshot: Optional[dict[str, Any]] = None
    after_snapshot: Optional[dict[str, Any]] = None
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("before_snapshot", "after_snapshot", mode="before")
    @classmethod
    def coerce_snapshot(cls, v: Any) -> Any:
        return _parse_snapshot(v)


class AuditFilterParams(BaseModel):
    org_id: Optional[str] = None
    app_id: Optional[str] = None
    actor_id: Optional[str] = None
    event_category: Optional[str] = None
    event_type: Optional[str] = None
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    status: Optional[str] = None
    from_date: Optional[datetime] = None
    to_date: Optional[datetime] = None
    offset: int = 0
    limit: int = 50
