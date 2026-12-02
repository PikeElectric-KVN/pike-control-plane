from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException
from app.models.app import App
from app.models.app_version import AppVersion
from app.models.data_grid import DataGrid
from app.models.field import Field
from app.models.form import Form, FormField
from app.models.rule import RuleBinding
from app.models.report import Report, Dashboard, Section
from app.models.role import Role, PermissionGrant
from app.models.table import Table
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.app_repo import AppRepository
from app.repositories.version_repo import AppVersionRepository


def _without_runtimes(obj):
    """`obj` with every `runtime_id` / `runtime_name` key removed (recursively)."""
    if isinstance(obj, list):
        return [_without_runtimes(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _without_runtimes(v) for k, v in obj.items() if k not in ("runtime_id", "runtime_name")}
    return obj


class PublishingService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.app_repo = AppRepository(db)
        self.version_repo = AppVersionRepository(db)

    async def _snapshot_app(self, app_id: str) -> dict:
        # Every table in the org. Tables have no owning app, and this snapshot is
        # what gates non-admin field visibility (`_published_field_ids`): if a
        # table the app reads were missing from it, the gate would resolve to
        # "no published fields" and strip every column from that table.
        org_id = (await self.db.execute(
            select(App.org_id).where(App.id == app_id)
        )).scalar_one()
        tables_result = await self.db.execute(select(Table).where(Table.org_id == org_id))
        tables = tables_result.scalars().all()

        tables_data = []
        for table in tables:
            fields_result = await self.db.execute(
                select(Field).where(Field.table_id == table.id).order_by(Field.display_order)
            )
            fields = fields_result.scalars().all()
            tables_data.append({
                "id": table.id,
                "name": table.name,
                "physical_table_name": table.physical_table_name,
                "description": table.description,
                "fields": [
                    {
                        "id": f.id,
                        "name": f.name,
                        "field_type": f.field_type,
                        "is_required": f.is_required,
                        "is_unique": f.is_unique,
                        "is_indexed": f.is_indexed,
                        "formula": f.formula,
                        "display_order": f.display_order,
                        # Link / default settings — without these a revert
                        # silently wiped what a column links to and fills.
                        "related_table_id": f.related_table_id,
                        "default_value": f.default_value,
                        "auto_populate": f.auto_populate,
                        "link_config": f.link_config,
                    }
                    for f in fields
                ],
            })

        # Fetch forms and form fields
        forms_result = await self.db.execute(select(Form).where(Form.app_id == app_id).order_by(Form.id))
        forms = forms_result.scalars().all()

        forms_data = []
        for form in forms:
            form_fields_result = await self.db.execute(
                select(FormField).where(FormField.form_id == form.id).order_by(FormField.display_order)
            )
            form_fields = form_fields_result.scalars().all()

            # Collect rule bindings for all form fields in one query
            ff_ids = [ff.id for ff in form_fields]
            bindings_by_ff: dict[str, list[str]] = {ff_id: [] for ff_id in ff_ids}
            if ff_ids:
                bindings_result = await self.db.execute(
                    select(RuleBinding.scope_id, RuleBinding.rule_id)
                    .where(RuleBinding.scope == "form_field", RuleBinding.scope_id.in_(ff_ids))
                    .order_by(RuleBinding.rule_id)
                )
                for scope_id, rule_id in bindings_result:
                    bindings_by_ff[scope_id].append(rule_id)

            forms_data.append({
                "id": form.id,
                "name": form.name,
                "table_id": form.table_id,
                "description": form.description,
                "is_public": form.is_public,
                "steps_config": form.steps_config,
                "success_config": form.success_config,
                "data_grid_attachments": form.data_grid_attachments,
                "layout_config": form.layout_config,
                "fields": [
                    {
                        "id": ff.id,
                        "field_id": ff.field_id,
                        "display_order": ff.display_order,
                        "is_required": ff.is_required,
                        "is_readonly": ff.is_readonly,
                        "label": ff.label,
                        "col_span": ff.col_span,
                        "field_type_override": ff.field_type_override,
                        "visibility_condition": ff.visibility_condition,
                        "step_number": ff.step_number,
                        "validation_rules": ff.validation_rules,
                        "lookup_id": ff.lookup_id,
                        "lookup_field_map": ff.lookup_field_map,
                        "relation_display_field": ff.relation_display_field,
                        "relation_field_map": ff.relation_field_map,
                        "relation_table_id": ff.relation_table_id,
                        "bound_rule_ids": bindings_by_ff.get(ff.id, []),
                    }
                    for ff in form_fields
                ],
            })

        # Fetch reports
        reports_result = await self.db.execute(select(Report).where(Report.app_id == app_id).order_by(Report.id))
        reports = reports_result.scalars().all()
        reports_data = [
            {
                "id": r.id,
                "name": r.name,
                "table_id": r.table_id,
                "report_type": r.report_type,
                "config": r.config,
            }
            for r in reports
        ]

        # Fetch dashboards
        dashboards_result = await self.db.execute(select(Dashboard).where(Dashboard.app_id == app_id).order_by(Dashboard.display_order, Dashboard.created_at))
        dashboards = dashboards_result.scalars().all()
        dashboards_data = [
            {
                "id": d.id,
                "name": d.name,
                "layout": d.layout,
                "page_kind": getattr(d, "page_kind", "standard"),
                "custom_content": getattr(d, "custom_content", None),
            }
            for d in dashboards
        ]

        # Fetch Sections — reusable AI-built UI blocks embedded into Pages via
        # the `section` widget. Snapshot the draft `content` so APP-PUBLISH is the
        # single freeze point (matching how custom pages snapshot `custom_content`
        # above). The portal reads this frozen copy, so live section edits never
        # leak into the published app until the next app publish.
        sections_result = await self.db.execute(
            select(Section).where(Section.app_id == app_id).order_by(Section.display_order, Section.created_at)
        )
        sections = sections_result.scalars().all()
        sections_data = [
            {
                "id": s.id,
                "name": s.name,
                "content": s.content,
            }
            for s in sections
        ]

        # Fetch DataGrids — these are the wrappers that Pages embed via the
        # `data_grid` widget type. The snapshot includes every grid's column
        # overrides, default-view link, save mode, and editability so the
        # published portal renders the exact same configuration the author
        # saw at publish time. Runtime record data is still fetched live.
        data_grids_result = await self.db.execute(
            select(DataGrid).where(DataGrid.app_id == app_id)
        )
        data_grids = data_grids_result.scalars().all()
        data_grids_data = [
            {
                "id": dg.id,
                "table_id": dg.table_id,
                "default_view_id": dg.default_view_id,
                "name": dg.name,
                "description": dg.description,
                "column_overrides": dg.column_overrides,
                "is_editable": dg.is_editable,
                "save_mode": dg.save_mode,
                "freeze_first_column": dg.freeze_first_column,
                "show_totals_row": dg.show_totals_row,
            }
            for dg in data_grids
        ]

        # Fetch workflows and steps
        workflows_result = await self.db.execute(select(Workflow).where(Workflow.app_id == app_id))
        workflows = workflows_result.scalars().all()
        workflows_data = []
        for wf in workflows:
            steps_result = await self.db.execute(
                select(WorkflowStep).where(WorkflowStep.workflow_id == wf.id).order_by(WorkflowStep.position_y)
            )
            steps = steps_result.scalars().all()
            workflows_data.append({
                "id": wf.id,
                "name": wf.name,
                "is_active": wf.is_active,
                "trigger_type": wf.trigger_type,
                "trigger_config": wf.trigger_config,
                "steps": [
                    {
                        "id": s.id,
                        "node_type": s.node_type,
                        "label": s.label,
                        "action_type": s.action_type,
                        "action_config": s.action_config,
                        "next_step_id": s.next_step_id,
                        "branches": s.branches,
                    }
                    for s in steps
                ],
            })

        # Fetch roles and grants
        roles_result = await self.db.execute(select(Role).where(Role.app_id == app_id).order_by(Role.id))
        roles = roles_result.scalars().all()
        roles_data = []
        for role in roles:
            grants_result = await self.db.execute(
                select(PermissionGrant).where(PermissionGrant.role_id == role.id).order_by(PermissionGrant.id)
            )
            grants = grants_result.scalars().all()
            roles_data.append({
                "id": role.id,
                "name": role.name,
                "is_builtin": role.is_builtin,
                "description": role.description,
                "grants": [
                    {
                        "id": g.id,
                        "resource_type": g.resource_type,
                        "resource_id": g.resource_id,
                        "action": g.action,
                        "allowed": g.allowed,
                    }
                    for g in grants
                ],
            })

        return {
            "tables": tables_data,
            "forms": forms_data,
            "reports": reports_data,
            "dashboards": dashboards_data,
            "sections": sections_data,
            "data_grids": data_grids_data,
            "workflows": workflows_data,
            "roles": roles_data,
        }

    async def unpublished_changes(self, app_id: str, *, include_tables: bool = True) -> dict:
        """The draft vs the latest published version, as labelled lists.

        ``clean`` is True when nothing changed. `include_tables=False` ignores
        tables — they are org-wide (another app's edit would show here) and
        promotion carries them through the separately published data model.
        """
        from app.repositories.version_repo import AppVersionRepository
        from app.services.diff_service import compute_diff

        labels = {
            "tables": "Table", "forms": "Form", "reports": "Report",
            "dashboards": "Page", "data_grids": "Data Grid",
            "workflows": "Workflow", "roles": "Role",
        }
        repo = AppVersionRepository(self.db)
        current = await self._snapshot_app(app_id)
        if not include_tables:
            current = {k: v for k, v in current.items() if k != "tables"}
        latest_n = await repo.get_latest_version_number(app_id)
        if latest_n == 0:
            added = [
                f"{labels.get(rt, rt.rstrip('s').capitalize())}: {i.get('name', i.get('id', '?'))}"
                for rt, items in current.items() for i in items
            ]
            return {"clean": not added, "never_published": True, "added": added, "removed": [], "modified": []}
        latest = await repo.get_by_app_and_number(app_id, latest_n)
        published = dict(latest.snapshot or {})
        if not include_tables:
            published.pop("tables", None)
        added, removed, modified = [], [], []
        # Which runtime a step / agent widget runs on is ENVIRONMENT
        # configuration, not app design: it differs between Dev, QA and Prod,
        # and re-picking one after a promotion must not demand a new version.
        published, current = _without_runtimes(published), _without_runtimes(current)
        for rt, diff in compute_diff(published, current).items():
            label = labels.get(rt, rt.rstrip("s").capitalize())
            added += [f"{label}: {i.get('name', i.get('id', '?'))}" for i in diff.get("added", [])]
            removed += [f"{label}: {i.get('name', i.get('id', '?'))}" for i in diff.get("removed", [])]
            modified += [f"{label}: {i.get('after', {}).get('name', i.get('id', '?'))}" for i in diff.get("modified", [])]
        return {
            "clean": not (added or removed or modified), "never_published": False,
            "added": added, "removed": removed, "modified": modified,
        }

    async def publish(self, app_id: str, actor_id: str, release_notes: str | None = None) -> AppVersion:
        """Publish the app as the next version up from whatever it has reached.

        Refused when the install publishes only through promotion; promotion
        stamps versions with `publish_at`, which stays open."""
        from app.services.platform_settings import assert_manual_publishing_allowed
        await assert_manual_publishing_allowed(self.db, "publish a new version")
        latest_version_number = await self.version_repo.get_latest_version_number(app_id)
        return await self.publish_at(
            app_id, latest_version_number + 1,
            actor_id=actor_id, release_notes=release_notes,
        )

    async def publish_at(
        self, app_id: str, version_number: int, actor_id: str,
        release_notes: str | None = None,
    ) -> AppVersion:
        """Publish `app_id` as exactly `version_number` rather than as the next
        one up.

        Import needs this. A bundle carries the version its source app was
        published at, and the target has to land on that same number — a
        version is only useful if "version 4" names the same app in staging,
        in production and in every customer org, and it would not if each
        install re-numbered from its own counter.

        `version_number` must be free. There is no unique index behind
        (app_id, version_number), so this check is the only thing stopping two
        rows from claiming the same version and making the number ambiguous in
        precisely the way it exists to avoid.
        """
        app = await self.app_repo.get_by_id(app_id)
        if not app:
            raise NotFoundError(f"App {app_id} not found")

        clash = await self.version_repo.get_by_app_and_number(app_id, version_number)
        if clash:
            raise PikeException(
                code="APP_VERSION_CONFLICT",
                message=f"'{app.name}' already has a version {version_number}.",
                status_code=409,
            )

        snapshot = await self._snapshot_app(app_id)

        version = await self.version_repo.create(
            app_id=app_id,
            version_number=version_number,
            snapshot=snapshot,
            release_notes=release_notes,
            published_by=actor_id,
        )

        # Update app's current_version_id and status
        await self.app_repo.update(app, current_version_id=version.id, status="published")

        await emit_event(
            db=self.db,
            org_id=app.org_id,
            event_category=EventCategory.SCHEMA,
            event_type=EventType.APP_PUBLISHED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="app_version",
            resource_id=version.id,
            after={"version_number": version_number, "release_notes": release_notes},
        )

        return version

    async def list_versions(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[AppVersion], int]:
        return await self.version_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def get_version(self, app_id: str, version_number: int) -> AppVersion:
        version = await self.version_repo.get_by_app_and_number(app_id, version_number)
        if not version:
            raise NotFoundError(f"Version {version_number} not found for app {app_id}")
        return version
