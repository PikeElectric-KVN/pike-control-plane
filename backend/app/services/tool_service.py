from __future__ import annotations
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError
from app.core.logger import get_logger
from app.models.tool import Tool
from app.repositories.tool_repo import ToolRepository
from app.schemas.tool import ToolCreate, ToolUpdate
from app.services import tool_executor

logger = get_logger(__name__)


async def _fetch_app_secrets(app_id: str) -> tuple[dict[str, str], list[str]]:
    """Load and decrypt all secrets for an app.

    Returns `(name → plaintext, failed_names)`. Decryption failures don't
    raise — they're returned so the caller can surface them to the user's
    log buffer instead of silently producing a `None`.
    """
    from sqlalchemy import select
    from app.db.session import AsyncSessionLocal
    from app.models.workflow_secret import WorkflowSecret
    from app.core.encryption import decrypt_secret

    out: dict[str, str] = {}
    failed: list[str] = []
    async with AsyncSessionLocal() as q_db:
        rows = (await q_db.execute(
            select(WorkflowSecret).where(WorkflowSecret.app_id == app_id)
        )).scalars().all()
    for row in rows:
        try:
            out[row.name] = decrypt_secret(row.encrypted_value)
        except Exception:
            failed.append(row.name)
            logger.warning(
                "run_tool_code: failed to decrypt secret",
                name=row.name, app_id=app_id,
            )
    return out, failed


async def run_tool_code(
    code: str,
    input_data: dict[str, Any],
    app_id: str | None = None,
    *,
    secrets: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Execute user-supplied tool code with full Python access.

    The user's code receives an `input` dict and is expected to assign the
    return value to a variable named `result`. `print()` output is captured.

    Secrets gate the `secrets` global — a read-only bag accessed as
    `secrets.get("QB_USER_TOKEN")` or `secrets["QB_USER_TOKEN"]`:
      - pass `secrets=` directly (e.g. a runtime that received them pre-decrypted
        in its job payload), or
      - pass `app_id` to have the app's `WorkflowSecret`s fetched and decrypted
        here (pre-fetched on the event loop because the DB session is async-only
        while the user code runs on a worker thread).
    When neither is supplied (e.g. test harness) the bag is empty.

    The actual `exec` lives in `tool_executor.run` (DB-free, shared with the
    standalone runtime image). RAISES on failure with captured logs on `.logs`.
    """
    failed_secrets: list[str] = []
    if secrets is None and app_id:
        secrets, failed_secrets = await _fetch_app_secrets(app_id)

    return await tool_executor.run(
        code, input_data, secrets or {}, failed_secret_names=failed_secrets
    )


class ToolService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.tool_repo = ToolRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def create_tool(self, app_id: str, data: ToolCreate, actor_id: str | None = None) -> Tool:
        tool = await self.tool_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            code=data.code,
            input_schema=data.input_schema,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.TOOL_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="tool", resource_id=tool.id,
            after={"name": tool.name},
        )
        return tool

    async def get_tool(self, tool_id: str) -> Tool:
        tool = await self.tool_repo.get_by_id(tool_id)
        if not tool:
            raise NotFoundError(f"Tool {tool_id} not found")
        return tool

    async def update_tool(self, tool_id: str, data: ToolUpdate, actor_id: str | None = None) -> Tool:
        tool = await self.get_tool(tool_id)
        before = {"name": tool.name}
        # exclude_unset → only fields the caller sent. None is a legal value (clears runtime_id).
        updates = data.model_dump(exclude_unset=True)
        updated = await self.tool_repo.update(tool, **updates)
        org_id = await self._get_org_id(tool.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.TOOL_UPDATED, actor_id=actor_id, app_id=tool.app_id,
            resource_type="tool", resource_id=tool_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_tool(self, tool_id: str, actor_id: str | None = None) -> None:
        tool = await self.get_tool(tool_id)
        org_id = await self._get_org_id(tool.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.TOOL_DELETED, actor_id=actor_id, app_id=tool.app_id,
            resource_type="tool", resource_id=tool_id,
            before={"name": tool.name},
        )
        await self.tool_repo.delete(tool)

    async def list_tools_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Tool], int]:
        return await self.tool_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)
