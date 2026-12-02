from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


class ViewCreate(BaseModel):
    name: str
    sql_query: str


class ViewUpdate(BaseModel):
    name: Optional[str] = None
    sql_query: Optional[str] = None


class ViewResponse(BaseModel):
    id: str
    app_id: str
    name: str
    sql_query: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ViewRunRequest(BaseModel):
    sql_query: str


class ViewRunResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    error: Optional[str] = None


class ViewCountResponse(BaseModel):
    count: int
    error: Optional[str] = None
