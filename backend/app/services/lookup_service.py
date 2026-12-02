import re
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lookup import Lookup
from app.repositories.lookup_repo import LookupRepository
from app.repositories.table_repo import TableRepository
from app.schemas.lookup import LookupCreate, LookupOption, LookupUpdate


class LookupService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = LookupRepository(db)

    async def list_by_app(self, app_id: str) -> list[Lookup]:
        """Lookups created in this app (its own editors' view)."""
        return await self.repo.list_by_app(app_id)

    async def list_for_app(self, app_id: str) -> list[Lookup]:
        """Lookups this app can use — org-wide, like tables."""
        return await self.repo.list_for_app(app_id)

    async def _org_of_app(self, app_id: str) -> str | None:
        from sqlalchemy import select
        from app.models.app import App
        return (await self.db.execute(select(App.org_id).where(App.id == app_id))).scalar_one_or_none()

    async def context_app_id(self, lookup: Lookup, app_id: str | None = None) -> str | None:
        """The app a lookup's SQL runs as: the caller's app, else the app it was
        created in, else any app of its org (the creating app may be gone)."""
        if app_id:
            return app_id
        if lookup.app_id:
            return lookup.app_id
        if lookup.org_id:
            from sqlalchemy import select
            from app.models.app import App
            return (await self.db.execute(
                select(App.id).where(App.org_id == lookup.org_id).order_by(App.created_at).limit(1)
            )).scalar_one_or_none()
        return None

    async def get(self, lookup_id: str) -> Lookup | None:
        return await self.repo.get(lookup_id)

    async def create(self, app_id: str, data: LookupCreate) -> Lookup:
        return await self.repo.create(
            app_id=app_id, org_id=await self._org_of_app(app_id), **data.model_dump(),
        )

    async def update(self, lookup: Lookup, data: LookupUpdate) -> Lookup:
        updates = {k: v for k, v in data.model_dump(exclude_unset=True).items()}
        return await self.repo.update(lookup, **updates)

    async def delete(self, lookup: Lookup) -> None:
        await self.repo.delete(lookup)

    async def rebuild_roles_lookup(self, app_id: str, roles: list) -> None:
        """Upsert the system Roles lookup for an app, keeping its options in
        sync with the current role list. Identified by the sentinel description
        '__system:roles__' so it survives renames and is never confused with
        user-created lookups."""
        all_lookups = await self.repo.list_by_app(app_id)
        existing = next((l for l in all_lookups if l.description == "__system:roles__"), None)
        options = [{"value": r.id, "label": r.name} for r in roles]
        if existing is None:
            await self.repo.create(
                app_id=app_id,
                org_id=await self._org_of_app(app_id),
                name="Roles",
                lookup_type="static",
                description="__system:roles__",
                options=options,
            )
        else:
            await self.repo.update(existing, options=options)

    async def _run_lookup_sql(
        self, app_id: str, sql: str, actor_id: str | None = None,
    ) -> tuple[list[str], list]:
        """Run lookup SQL the way AI-chat SQL runs: only this org's tables, one
        SELECT, in a read-only transaction with a timeout. It used to execute
        verbatim on the shard — and the preview endpoint that feeds it is open
        to any role that can view lookups, so a Viewer could run a DELETE.

        Given `actor_id`, the options are the ones that user may see: their
        row filters and hidden fields apply inside the query, so a pick list
        can't list (or carry in `extras`) rows the records API would hide.
        None runs as the app — server-side callers like auto-populate."""
        from app.services.ai_chat_service import AIChatService

        if not re.match(r"^\s*(select|with)\b", sql, re.IGNORECASE):
            from app.core.errors import ValidationError
            raise ValidationError("A lookup query must be a single SELECT.")
        return await AIChatService(self.db).run_guarded_select(sql, app_id, actor_id, max_rows=500)

    async def _sees_everything(self, actor_id: str | None, app_id: str) -> bool:
        if actor_id is None:
            return True
        from app.services.permission_service import PermissionService

        return await PermissionService(self.db).has_implicit_admin(actor_id, app_id)

    async def preview_sql(
        self,
        app_id: str,
        sql_query: str,
        value_field: str | None = None,
        label_field: str | None = None,
        actor_id: str | None = None,
    ) -> list[LookupOption]:
        """Run an arbitrary SQL lookup query without persisting it. Used by
        the lookup builder's "Test query" button so the user can iterate on
        the SQL before saving. Same shape as `resolve()`, but doesn't read
        from a stored Lookup row."""
        if not sql_query or not sql_query.strip():
            return []

        table_repo = TableRepository(self.db)
        tables = await table_repo.list_accessible_by_app(app_id)
        name_map = {t.name: t.physical_table_name for t in tables}

        def _replace(m: re.Match) -> str:
            display_name = m.group(1)
            return name_map.get(display_name, m.group(0))

        sql = re.sub(r"\{(\w[\w\s]*)\}", _replace, sql_query)

        try:
            keys, rows = await self._run_lookup_sql(app_id, sql, actor_id)
            value_col = value_field or (keys[0] if keys else "value")
            label_col = label_field or (keys[1] if len(keys) > 1 else keys[0] if keys else "label")

            options: list[LookupOption] = []
            for row in rows:
                row_dict = dict(zip(keys, row))
                extras: dict = {}
                for k, v in row_dict.items():
                    if v is None:
                        extras[k] = None
                    elif isinstance(v, (dict, list)):
                        extras[k] = v
                    else:
                        extras[k] = str(v)
                # A SQL lookup opts into chip colors by selecting a `color`
                # column. Unlike the static branch it stays in `extras` too —
                # extras is documented as carrying EVERY column so auto-populate
                # can map any of them by name.
                options.append(LookupOption(
                    value=str(row_dict.get(value_col, "")),
                    label=str(row_dict.get(label_col, "")),
                    color=(str(row_dict["color"]) if row_dict.get("color") else None),
                    extras=extras,
                ))
            return options
        except Exception as exc:
            # The Test button reports what broke, guard refusals included
            # ("references tables outside this organization: nowhere").
            from app.core.errors import PikeException, ValidationError
            detail = exc.message if isinstance(exc, PikeException) else str(exc)
            raise ValidationError(f"SQL error: {detail}") from exc

    async def resolve(
        self, lookup: Lookup, actor_id: str | None = None, app_id: str | None = None,
    ) -> list[LookupOption]:
        """Resolve a lookup into a flat list of options. Each option has a
        `value`, `label`, an optional `color`, and an `extras` dict carrying
        every other column from the underlying row (used by auto-populate).

        `app_id` is the app the caller is working in — SQL lookups run as that
        app (its row filters for `actor_id`). Lookups are org-wide, so it need
        not be the app the list was created in."""
        if lookup.lookup_type == "static":
            opts = lookup.options or []
            results: list[LookupOption] = []
            for o in opts:
                value = str(o.get("value", ""))
                label = str(o.get("label", ""))
                # `color` is a presentation hint, not a column the user
                # authored — keep it out of extras so the lookup editor and the
                # auto-populate picker don't offer it as a mappable column.
                color = o.get("color") or None
                extras = {k: v for k, v in o.items() if k not in ("value", "label", "color")}
                results.append(LookupOption(
                    value=value, label=label, color=color, extras=extras,
                ))
            return results

        # SQL type — substitute {table_name} placeholders with physical names
        if not lookup.sql_query:
            return []

        ctx_app = await self.context_app_id(lookup, app_id)
        if not ctx_app:
            return []
        table_repo = TableRepository(self.db)
        tables = await table_repo.list_accessible_by_app(ctx_app)
        name_map = {t.name: t.physical_table_name for t in tables}

        def _replace(m: re.Match) -> str:
            display_name = m.group(1)
            return name_map.get(display_name, m.group(0))

        sql = re.sub(r"\{(\w[\w\s]*)\}", _replace, lookup.sql_query)

        try:
            # Column names come from the cursor description — available even
            # when the query returns zero rows, so a fresh SQL lookup with no
            # matching data still records its schema for the auto-populate UI.
            keys, rows = await self._run_lookup_sql(ctx_app, sql, actor_id)
            value_col = lookup.value_field or (keys[0] if keys else "value")
            label_col = lookup.label_field or (keys[1] if len(keys) > 1 else keys[0] if keys else "label")

            # On the very first resolve of a SQL lookup that hasn't recorded its
            # column metadata yet, persist the discovered columns so the field
            # auto-populate UI can offer them without re-running the query.
            # Only from an unrestricted run: a viewer's hidden fields are
            # projected out, and recording THEIR column list would drop those
            # columns from the lookup's schema for everyone.
            if keys and not lookup.columns and await self._sees_everything(actor_id, ctx_app):
                lookup.columns = [{"name": k, "label": k} for k in keys]
                await self.db.flush()

            options: list[LookupOption] = []
            for row in rows:
                row_dict = dict(zip(keys, row))
                # extras carries EVERY column from the row (including the ones
                # used as value/label) so auto-populate can map any SQL column
                # by its real name. The semantic `value`/`label` keys live on
                # LookupOption itself and still work as aliases.
                extras: dict = {}
                for k, v in row_dict.items():
                    if v is None:
                        extras[k] = None
                    elif isinstance(v, (dict, list)):
                        extras[k] = v
                    else:
                        extras[k] = str(v)
                # A SQL lookup opts into chip colors by selecting a `color`
                # column. Unlike the static branch it stays in `extras` too —
                # extras is documented as carrying EVERY column so auto-populate
                # can map any of them by name.
                options.append(LookupOption(
                    value=str(row_dict.get(value_col, "")),
                    label=str(row_dict.get(label_col, "")),
                    color=(str(row_dict["color"]) if row_dict.get("color") else None),
                    extras=extras,
                ))
            return options
        except Exception:
            return []
