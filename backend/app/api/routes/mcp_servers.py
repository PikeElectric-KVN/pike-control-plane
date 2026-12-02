"""MCP server management — per-app remote MCP server configs.

Agents use these via Anthropic's MCP connector (Claude calls the server's tools
server-side). Auth tokens live in per-app Secrets and are referenced by name.
Permission-gated on the `tool` resource (MCP servers are tool-like).
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access
from app.core.errors import ForbiddenError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.mcp_server import McpServerCreate, McpServerResponse, McpServerUpdate
from app.services.mcp_server_service import McpServerService
from app.services.permission_service import PermissionService

router = APIRouter()


async def _require(perm: PermissionService, user_id: str, app_id: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, "tool", action):
        raise ForbiddenError(f"You do not have '{action}' permission on 'tool'")


@router.get("/apps/{app_id}/mcp-servers", response_model=list[McpServerResponse], tags=["mcp-servers"])
async def list_mcp_servers(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    return [McpServerResponse.model_validate(s) for s in await McpServerService(db).list_for_app(app_id)]


@router.post("/apps/{app_id}/mcp-servers", response_model=McpServerResponse, status_code=201, tags=["mcp-servers"])
async def create_mcp_server(
    app_id: str,
    data: McpServerCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "create")
    srv = await McpServerService(db).create(
        app_id, name=data.name, url=data.url, description=data.description,
        secret_name=data.secret_name, allowed_tools=data.allowed_tools, actor_id=current_user.id,
    )
    return McpServerResponse.model_validate(srv)


@router.patch("/apps/{app_id}/mcp-servers/{server_id}", response_model=McpServerResponse, tags=["mcp-servers"])
async def update_mcp_server(
    app_id: str,
    server_id: str,
    data: McpServerUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    srv = await McpServerService(db).update(app_id, server_id, **data.model_dump(exclude_unset=True))
    return McpServerResponse.model_validate(srv)


@router.delete("/apps/{app_id}/mcp-servers/{server_id}", status_code=204, tags=["mcp-servers"])
async def delete_mcp_server(
    app_id: str,
    server_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "delete")
    await McpServerService(db).delete(app_id, server_id)
