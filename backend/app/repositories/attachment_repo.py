from __future__ import annotations

from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.attachment import Attachment


class AttachmentRepository:
    """`attachments` rows live on the org's SHARD; `apps`/`tables` stay on the
    control DB.

    `self.db` is always the CONTROL session — every caller hands it one, and it
    is what resolves which shard a given app or table belongs to. Statements
    against `attachments` go through `_data_db_for_app` / `_data_db_for_table`.
    In a single-database deployment both are the same session, so this costs
    nothing until an org moves.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _data_db_for_app(self, app_id: str) -> AsyncSession:
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def _data_db_for_table(self, table_id: str) -> AsyncSession:
        from app.db.routing import data_db_for_table

        return await data_db_for_table(self.db, table_id)

    async def create(self, **kwargs) -> Attachment:
        data_db = await self._data_db_for_app(kwargs["app_id"])
        row = Attachment(**kwargs)
        data_db.add(row)
        await data_db.flush()
        await data_db.refresh(row)
        return row

    async def get_for_app(self, attachment_id: str, app_id: str) -> Attachment | None:
        data_db = await self._data_db_for_app(app_id)
        row = await data_db.get(Attachment, attachment_id)
        if not row or row.app_id != app_id:
            return None
        return row

    async def get_accessible(self, attachment_id: str, app_id: str) -> Attachment | None:
        """Return the attachment if `app_id` is allowed to reach it.

        Allowed when either:
          - the attachment was stored under this app (`attachment.app_id`), or
          - the attachment's table is in this app's org. Apps in an org share
            one schema and may all reference each other's tables, so a file on
            such a row is reachable from any app in that org — not just the app
            that uploaded it.

        Returns None otherwise (caller maps that to 404, avoiding cross-app id
        probing). Row-/table-level authorization is enforced separately by the
        route against the CURRENT app.

        The org check is `tables` JOIN `apps` — both control-plane, so it stays
        one query. Only the attachment fetch moved to the shard.
        """
        data_db = await self._data_db_for_app(app_id)
        row = await data_db.get(Attachment, attachment_id)
        if not row:
            return None
        if row.app_id == app_id:
            return row
        # Sibling app in the same org: the attachment's table is org-visible.
        if row.table_id:
            same_org = await self.db.execute(
                text(
                    "SELECT 1 FROM tables t JOIN apps a ON a.org_id = t.org_id "
                    "WHERE t.id = :tid AND a.id = :aid LIMIT 1"
                ),
                {"aid": app_id, "tid": row.table_id},
            )
            if same_org.first():
                return row
        return None

    async def link_to_table(
        self, attachment_ids: list[str], table_id: str, record_id: str | None = None
    ) -> None:
        """Stamp `table_id` (and, first-link-wins, `record_id`) on attachments.

        Called when a `pikeblob:` ref is written into a record cell. An
        attachment is only stamped if its OWN app is allowed to reference this
        table — i.e. the attachment's app is in the table's org. This lets a
        shared-table file uploaded under any app in the org link correctly,
        while still refusing a forged id that belongs to an app in a DIFFERENT
        org. Idempotent; no-op on an empty list.

        `record_id` is set only where it's currently NULL (first-link-wins), so
        the owning row is captured on the initial write and not churned by later
        edits that merely re-save the same ref. `table_id` is always (re)set —
        it's stable for a given attachment.

        This used to be one UPDATE whose WHERE clause subqueried `apps`/`tables`.
        Those are control-plane and `attachments` is not, so the allowed-app set
        is now materialised from the control DB first and passed to the shard as
        a bound list. The set is one org's apps — bounded and small.
        """
        if not attachment_ids:
            return
        allowed_app_ids = [
            str(r[0]) for r in (await self.db.execute(
                text(
                    "SELECT a.id FROM apps a "
                    "JOIN tables t ON t.org_id = a.org_id "
                    "WHERE t.id = :link_tid"
                ),
                {"link_tid": table_id},
            )).all()
        ]
        if not allowed_app_ids:
            return

        values: dict = {"table_id": table_id}
        if record_id is not None:
            # COALESCE keeps an already-set record_id (first-link-wins) while
            # populating it for rows that don't have one yet.
            values["record_id"] = text("COALESCE(attachments.record_id, :link_rid)").bindparams(
                link_rid=record_id
            )
        data_db = await self._data_db_for_table(table_id)
        await data_db.execute(
            update(Attachment)
            .where(
                Attachment.id.in_(attachment_ids),
                Attachment.app_id.in_(allowed_app_ids),
            )
            .values(**values)
        )

    async def delete(self, row: Attachment) -> None:
        data_db = await self._data_db_for_app(row.app_id)
        await data_db.delete(row)
        await data_db.flush()
