"""Record CRUD actions — create_record, update_record, delete_record.

create_record / update_record route through `RecordService`, which coerces
string values from {{token}} templates to the physical column type (int /
float / bool / date / datetime). Without that coercion, a numeric field
that receives a rendered string like "42" would be sent straight to
asyncpg and rejected with a type-mismatch error. delete_record uses raw
SQL because there's nothing to coerce.

Field values support {{token}} template interpolation resolved against
record + context BEFORE coercion runs in the service layer.
"""
from __future__ import annotations

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logger import get_logger
from app.models.table import Table
from app.services.blob_cleanup_service import delete_record_attachments

logger = get_logger(__name__)


from app.workflow.template import render as _render  # noqa: E402,F401
from app.workflow.template import render_or_none as _render_or_none  # noqa: E402


async def _physical_table(db: AsyncSession, table_id: str) -> str:
    result = await db.execute(select(Table).where(Table.id == table_id))
    tbl = result.scalar_one_or_none()
    if tbl is None:
        raise ValueError(f"Table '{table_id}' not found")
    return tbl.physical_table_name


async def _data_session(db: AsyncSession, table_id: str) -> AsyncSession:
    """The shard session for this table's rows. `db` stays the control session
    (it owns the `tables` lookup above and the workflow run's own bookkeeping)."""
    from app.db.routing import data_db

    result = await db.execute(select(Table).where(Table.id == table_id))
    tbl = result.scalar_one_or_none()
    if tbl is None:
        raise ValueError(f"Table '{table_id}' not found")
    return await data_db(db, tbl.org_id)


async def _run_actor(record: dict, context: dict, db: AsyncSession):
    """The user this workflow run acts for — the manual runner, or whoever wrote
    the triggering record. Resolves ``{{current_user}}`` defaults and stamps
    created_by/updated_by; scheduled runs with no record act as the system."""
    from app.core.actor import load_actor
    from app.workflow.engine import _run_actor_id

    actor_id = context.get("_actor_id") or _run_actor_id(record)
    return await load_actor(db, actor_id, via="workflow")


async def create_record(action_config: dict, record: dict, context: dict, db: AsyncSession) -> dict:
    """Insert a new row into the target table.

    action_config:
      table_id  – target table ID
      fields    – {column_name: value_or_{{token}}, ...}
    """
    from app.services.record_service import RecordService

    table_id = action_config.get("table_id", "")
    if not table_id:
        raise ValueError("create_record: table_id is required")

    fields: dict = action_config.get("fields") or {}
    # Unresolved `{{trigger.foo}}` tokens become NULL (not the literal token
    # string). The literal string used to slip into typed columns as garbage —
    # a NULL surfaces as "missing" in the UI, which is the correct signal.
    rendered: dict = {col: _render_or_none(str(val), record, context) for col, val in fields.items()}
    unresolved = [k for k, v in rendered.items() if v is None and fields.get(k)]
    if unresolved:
        logger.warning(
            "create_record: unresolved templates → NULL",
            fields=unresolved, table_id=table_id,
        )

    # Workflow writes keep access to read-only columns (strip_readonly=False)
    # so background processes can populate computed / audit columns the user
    # can't edit — but still act *as* the run's user for defaults and audit.
    service = RecordService(db, acting_app_id=context.get("_app_id") or None)
    created = await service.create_record(
        table_id=table_id, data=rendered,
        actor=await _run_actor(record, context, db), strip_readonly=False,
    )

    row_id = created.get("id") or ""
    context["created_record_id"] = row_id
    physical = await _physical_table(db, table_id)
    logger.info("create_record: inserted", table=physical, record_id=row_id)
    return {"logs": f"Inserted row id={row_id} into {physical}"}


async def update_record(action_config: dict, record: dict, context: dict, db: AsyncSession) -> dict:
    """Update an existing row in the target table.

    action_config:
      table_id         – target table ID
      record_id_field  – template to resolve the row ID (e.g. '{{id}}' or literal UUID)
      fields           – {column_name: value_or_{{token}}, ...}
    """
    from app.services.record_service import RecordService

    table_id = action_config.get("table_id", "")
    if not table_id:
        raise ValueError("update_record: table_id is required")

    id_template = action_config.get("record_id_field", "") or "{{id}}"
    record_id = _render(id_template, record, context).strip()
    if not record_id or record_id.startswith("{{"):
        raise ValueError("update_record: could not resolve record ID")

    fields: dict = action_config.get("fields") or {}
    if not fields:
        return {"logs": "update_record: no fields specified — nothing to do"}

    # Same NULL-on-unresolved policy as create_record — see the comment there.
    rendered: dict = {col: _render_or_none(str(val_tpl), record, context) for col, val_tpl in fields.items()}
    unresolved = [k for k, v in rendered.items() if v is None and fields.get(k)]
    if unresolved:
        logger.warning(
            "update_record: unresolved templates → NULL",
            fields=unresolved, table_id=table_id, record_id=record_id,
        )

    service = RecordService(db, acting_app_id=context.get("_app_id") or None)
    await service.update_record(
        table_id=table_id, record_id=record_id, data=rendered,
        actor=await _run_actor(record, context, db), strip_readonly=False,
    )

    physical = await _physical_table(db, table_id)
    logger.info("update_record: updated", table=physical, record_id=record_id)
    return {"logs": f"Updated record id={record_id} in {physical}"}


async def delete_record(action_config: dict, record: dict, context: dict, db: AsyncSession) -> dict:
    """Delete a row from the target table.

    action_config:
      table_id         – target table ID
      record_id_field  – template to resolve the row ID
    """
    table_id = action_config.get("table_id", "")
    if not table_id:
        raise ValueError("delete_record: table_id is required")
    from app.services.share_guard import assert_not_replica
    await assert_not_replica(db, table_id, "delete records from this table")

    physical = await _physical_table(db, table_id)

    id_template = action_config.get("record_id_field", "") or "{{id}}"
    record_id = _render(id_template, record, context).strip()
    if not record_id or record_id.startswith("{{"):
        raise ValueError("delete_record: could not resolve record ID")

    # Attachments stamped to this record die with it (rows now, blobs via the
    # deletion outbox), committed with the queue worker's transaction.
    data_session = await _data_session(db, table_id)
    await delete_record_attachments(data_session, table_id, record_id, control_db=db)
    await data_session.execute(
        text(f"DELETE FROM {physical} WHERE id = :rid"), {"rid": record_id}
    )
    logger.info("delete_record: deleted", table=physical, record_id=record_id)
    return {"logs": f"Deleted record id={record_id} from {physical}"}
