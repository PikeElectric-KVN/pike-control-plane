from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, field_validator

# MCP connector `name` must be a simple slug (shown to Claude / used in tool ids).
_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


class McpServerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    url: str = Field(min_length=1, max_length=2048)
    description: Optional[str] = None
    secret_name: Optional[str] = None          # references a WorkflowSecret
    allowed_tools: Optional[list[str]] = None

    @field_validator("name")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not _NAME_RE.match(v):
            raise ValueError("name must be 1-64 chars of letters, digits, '_' or '-'")
        return v


class McpServerUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    description: Optional[str] = None
    secret_name: Optional[str] = None
    allowed_tools: Optional[list[str]] = None

    @field_validator("name")
    @classmethod
    def _slug(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _NAME_RE.match(v):
            raise ValueError("name must be 1-64 chars of letters, digits, '_' or '-'")
        return v


class McpServerResponse(BaseModel):
    id: str
    app_id: str
    name: str
    url: str
    description: Optional[str] = None
    secret_name: Optional[str] = None
    allowed_tools: Optional[list[str]] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
