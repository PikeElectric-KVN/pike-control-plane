from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel


class RoleCreate(BaseModel):
    name: str
    description: Optional[str] = None
    is_builtin: bool = False


class RoleUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class RoleResponse(BaseModel):
    id: str
    app_id: str
    name: str
    is_builtin: bool
    description: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Permission Grants ─────────────────────────────────────────────────────────

class PermissionGrantCreate(BaseModel):
    resource_type: str          # table|form|report|dashboard|workflow
    resource_id: Optional[str] = None   # null = applies to all resources of that type
    action: str                 # view|create|edit|delete|export|manage
    allowed: bool


class PermissionGrantResponse(BaseModel):
    id: str
    role_id: str
    resource_type: str
    resource_id: Optional[str] = None
    action: str
    allowed: bool

    model_config = {"from_attributes": True}


class BatchGrantsRequest(BaseModel):
    grants: list[PermissionGrantCreate]


# ── Field Permissions ─────────────────────────────────────────────────────────

class FieldPermissionCreate(BaseModel):
    field_id: str
    is_hidden: bool = False
    is_readonly: bool = False


class FieldPermissionResponse(BaseModel):
    id: str
    role_id: str
    field_id: str
    is_hidden: bool
    is_readonly: bool

    model_config = {"from_attributes": True}


class BatchFieldPermissionsRequest(BaseModel):
    permissions: list[FieldPermissionCreate]


# ── Row Security Filters ──────────────────────────────────────────────────────

class RowFilterCondition(BaseModel):
    field: str
    op: str        # eq|neq|gt|lt|gte|lte|in|contains|starts_with|is_null|is_not_null
    value: Optional[Any] = None


class RowSecurityFilterCreate(BaseModel):
    table_id: str
    conditions: list[RowFilterCondition] = []
    logic: str = "AND"   # AND | OR


class RowSecurityFilterResponse(BaseModel):
    id: str
    role_id: str
    table_id: str
    filter_expr: dict

    model_config = {"from_attributes": True}


class BatchRowFiltersRequest(BaseModel):
    filters: list[RowSecurityFilterCreate]


# ── Clone ─────────────────────────────────────────────────────────────────────

class CloneRoleRequest(BaseModel):
    name: str
    description: Optional[str] = None
