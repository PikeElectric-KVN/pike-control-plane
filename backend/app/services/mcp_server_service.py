"""MCP server management + connector-payload builder.

`build_for_agent` produces the `mcp_servers` list passed to Anthropic's
beta.messages.create (the MCP connector). Auth tokens are resolved from
per-app WorkflowSecrets by name and never stored on the mcp_servers row.
"""
from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.encryption import decrypt_secret
from app.core.errors import NotFoundError, PikeException
from app.core.logger import get_logger
from app.models.agent_mcp_server import AgentMcpServer
from app.models.mcp_server import McpServer
from app.models.workflow_secret import WorkflowSecret

logger = get_logger(__name__)


class McpServerService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create(self, app_id: str, *, name: str, url: str, description: str | None,
                     secret_name: str | None, allowed_tools: list[str] | None, actor_id: str | None) -> McpServer:
        srv = McpServer(
            app_id=app_id, name=name.strip(), url=url.strip(),
            description=(description or None), secret_name=(secret_name or None),
            allowed_tools=allowed_tools or None, created_by_user_id=actor_id,
        )
        self.db.add(srv)
        await self.db.flush()
        return srv

    async def list_for_app(self, app_id: str) -> list[McpServer]:
        return list((await self.db.execute(
            select(McpServer).where(McpServer.app_id == app_id).order_by(McpServer.created_at)
        )).scalars().all())

    async def get(self, app_id: str, server_id: str) -> McpServer:
        srv = await self.db.get(McpServer, server_id)
        if not srv or srv.app_id != app_id:
            raise NotFoundError("MCP server not found")
        return srv

    async def update(self, app_id: str, server_id: str, **fields) -> McpServer:
        srv = await self.get(app_id, server_id)
        # name/url are required — only overwrite when a non-empty value is given.
        # description/secret_name/allowed_tools are nullable — allow clearing them.
        nullable = {"description", "secret_name", "allowed_tools"}
        for k, v in fields.items():
            if k in ("name", "url"):
                if v:
                    setattr(srv, k, v.strip())
            elif k in nullable:
                setattr(srv, k, v or None)
            elif v is not None:
                setattr(srv, k, v)
        await self.db.flush()
        return srv

    async def delete(self, app_id: str, server_id: str) -> None:
        srv = await self.get(app_id, server_id)
        await self.db.delete(srv)  # cascades agent links
        await self.db.flush()

    # ── Agent links ───────────────────────────────────────────────────────────
    async def get_for_agent(self, agent_id: str) -> list[McpServer]:
        return list((await self.db.execute(
            select(McpServer).join(AgentMcpServer, AgentMcpServer.mcp_server_id == McpServer.id)
            .where(AgentMcpServer.agent_id == agent_id)
            .order_by(McpServer.name)
        )).scalars().all())

    async def set_for_agent(self, agent_id: str, server_ids: list[str],
                            app_id: str | None = None) -> None:
        """Replace an agent's MCP server links.

        Validates the same two things `AgentService.set_tools` does, and for the
        same reasons: an id that matches nothing would otherwise reach the
        `agent_mcp_servers.mcp_server_id` foreign key and surface as a 500, and
        an id belonging to another app would link that app's server — whose URL,
        description and credential name then read back through
        `GET /agents/{id}/mcp-servers`. `build_for_agent` re-filters by app
        before resolving any secret, but that is the second line of defence;
        this is the first.
        """
        if server_ids:
            found = list((await self.db.execute(
                select(McpServer).where(McpServer.id.in_(server_ids))
            )).scalars().all())
            found_ids = {s.id for s in found}
            missing = [sid for sid in server_ids if sid not in found_ids]
            if missing:
                raise NotFoundError(f"MCP servers not found: {missing}")
            if app_id is not None:
                wrong_app = [s.id for s in found if s.app_id != app_id]
                if wrong_app:
                    raise PikeException(
                        code="MCP_SERVER_APP_MISMATCH",
                        message="MCP servers must belong to the same app as the agent.",
                        status_code=422,
                    )

        await self.db.execute(delete(AgentMcpServer).where(AgentMcpServer.agent_id == agent_id))
        for sid in server_ids:
            self.db.add(AgentMcpServer(agent_id=agent_id, mcp_server_id=sid))
        await self.db.flush()

    # ── Anthropic MCP connector payload ─────────────────────────────────────────
    async def build_for_agent(self, agent_id: str, app_id: str) -> list[dict]:
        """Return the `mcp_servers` list for Anthropic's beta connector, with
        each server's bearer token resolved from its WorkflowSecret."""
        servers = await self.get_for_agent(agent_id)
        servers = [s for s in servers if s.app_id == app_id]  # defense-in-depth
        if not servers:
            return []

        # Batch-resolve referenced secrets.
        names = [s.secret_name for s in servers if s.secret_name]
        secret_map: dict[str, str] = {}
        if names:
            rows = (await self.db.execute(
                select(WorkflowSecret).where(
                    WorkflowSecret.app_id == app_id, WorkflowSecret.name.in_(names)
                )
            )).scalars().all()
            for row in rows:
                try:
                    secret_map[row.name] = decrypt_secret(row.encrypted_value)
                except Exception:
                    logger.warning("mcp: failed to decrypt secret", name=row.name, app_id=app_id)

        out: list[dict] = []
        for s in servers:
            entry: dict = {"type": "url", "url": s.url, "name": s.name}
            if s.secret_name and secret_map.get(s.secret_name):
                entry["authorization_token"] = secret_map[s.secret_name]
            if s.allowed_tools:
                entry["tool_configuration"] = {"enabled": True, "allowed_tools": s.allowed_tools}
            out.append(entry)
        return out
