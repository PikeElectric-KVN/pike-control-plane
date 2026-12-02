from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


class ToolCreate(BaseModel):
    name: str
    description: Optional[str] = None
    code: str = ""
    input_schema: Optional[dict[str, Any]] = None


class ToolUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    code: Optional[str] = None
    input_schema: Optional[dict[str, Any]] = None


class ToolResponse(BaseModel):
    id: str
    app_id: Optional[str] = None
    is_system: bool = False
    name: str
    description: Optional[str] = None
    code: str
    input_schema: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ToolTestRequest(BaseModel):
    input: dict[str, Any] = {}
    code: Optional[str] = None  # if set, run this code instead of the saved tool.code
    runtime_id: Optional[str] = None  # None = Auto (run in-process); else run on this runtime


class ToolTestResponse(BaseModel):
    """Returned by POST /tools/{id}/test.

    mode='in_process' → result is filled inline (synchronous run).
    mode='queued'     → test was queued for an external runtime; poll
                         GET /tool-tests/{job_id} until status != 'pending'/'running'.
    """
    mode: str = "in_process"  # "in_process" | "queued"
    job_id: Optional[str] = None
    status: str = "done"      # "pending" | "running" | "done" | "failed" | "timeout"
    result: Any = None
    logs: str = ""
    error: Optional[str] = None
    duration_ms: int = 0


class ToolTestJobResponse(BaseModel):
    """State of a queued tool test job — used for polling."""
    id: str
    tool_id: str
    runtime_id: Optional[str] = None
    status: str
    result: Any = None
    logs: str = ""
    error: Optional[str] = None
    duration_ms: int = 0
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
