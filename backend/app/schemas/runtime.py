from datetime import datetime
from pydantic import BaseModel, Field


class RuntimeCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class RuntimeUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    is_default: bool | None = None


class RuntimeResponse(BaseModel):
    id: str
    org_id: str | None
    name: str
    key_prefix: str
    is_default: bool
    status: str
    last_heartbeat: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class RuntimeCreatedResponse(RuntimeResponse):
    key: str = ""  # plain-text key shown exactly once at creation time


class RuntimeQueueItem(BaseModel):
    id: str
    table_id: str
    trigger_type: str
    record: dict
    before_record: dict | None
    attempt: int


class RuntimeQueueResponse(BaseModel):
    items: list[RuntimeQueueItem]


class JobCompleteRequest(BaseModel):
    pass


class JobFailRequest(BaseModel):
    error: str
    attempt: int


class ToolTestResultRequest(BaseModel):
    """Result of a tool-exec job that a runtime executed locally."""
    status: str  # "done" | "failed"
    result: object | None = None
    logs: str = ""
    error: str | None = None
    duration_ms: int = 0
