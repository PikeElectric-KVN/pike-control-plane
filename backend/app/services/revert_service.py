from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError
from app.models.app_invite import AppInvite
from app.models.app_membership import AppMembership
from app.models.app_version import AppVersion
from app.models.data_grid import DataGrid
from app.models.field import Field
from app.models.form import Form, FormField
from app.models.report import Report, Dashboard, Section
from app.models.role import Role, PermissionGrant
from app.models.table import Table
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.app_repo import AppRepository
from app.repositories.version_repo import AppVersionRepository
from app.services.provisioning_service import ProvisioningService


class RevertService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.app_repo = AppRepository(db)
        self.version_repo = AppVersionRepository(db)
        self.provisioning = ProvisioningService(db)

    async def revert_to_version(self, app_id: str, version_number: int, actor_id: str) -> AppVersion:
        from app.services.platform_settings import assert_manual_publishing_allowed
        await assert_manual_publishing_allowed(self.db, "revert to an earlier version")
        app = await self.app_repo.get_by_id(app_id)
        if not app:
            raise NotFoundError(f"App {app_id} not found")

        target_version = await self.version_repo.get_by_app_and_number(app_id, version_number)
        if not target_version:
            raise NotFoundError(f"Version {version_number} not found for app {app_id}")

        snapshot = target_version.snapshot

        # Determine current version number for "reverted_from"
        current_version_number = await self.version_repo.get_latest_version_number(app_id)

        # Re-apply schema from snapshot: delete existing, recreate from snapshot
        await self._apply_snapshot(app_id, app.org_id, snapshot)

        # Create a new version entry marking it as a revert
        new_version_number = current_version_number + 1
        new_version = await self.version_repo.create(
            app_id=app_id,
            version_number=new_version_number,
            snapshot=snapshot,
            release_notes=f"Reverted to version {version_number}",
            published_by=actor_id,
            reverted_from=version_number,
        )

        await self.app_repo.update(app, current_version_id=new_version.id, status="published")

        await emit_event(
            db=self.db,
            org_id=app.org_id,
            event_category=EventCategory.SCHEMA,
            event_type=EventType.APP_REVERTED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="app_version",
            resource_id=new_version.id,
            after={"reverted_from": version_number, "new_version": new_version_number},
        )

        return new_version

    async def _apply_snapshot(self, app_id: str, org_id: str, snapshot: dict) -> None:
        # Delete existing schema objects for this app
        await self.db.execute(delete(DataGrid).where(DataGrid.app_id == app_id))
        await self.db.execute(delete(WorkflowStep).where(
            WorkflowStep.workflow_id.in_(
                select(Workflow.id).where(Workflow.app_id == app_id)
            )
        ))
        await self.db.execute(delete(Workflow).where(Workflow.app_id == app_id))
        await self.db.execute(delete(FormField).where(
            FormField.form_id.in_(
                select(Form.id).where(Form.app_id == app_id)
            )
        ))
        await self.db.execute(delete(Form).where(Form.app_id == app_id))
        await self.db.execute(delete(Report).where(Report.app_id == app_id))
        await self.db.execute(delete(Dashboard).where(Dashboard.app_id == app_id))
        await self.db.execute(delete(Section).where(Section.app_id == app_id))
        # Save memberships before deleting roles (role_id FK is NOT NULL / RESTRICT)
        memberships_result = await self.db.execute(
            select(AppMembership).where(AppMembership.app_id == app_id)
        )
        saved_memberships = [
            {"id": m.id, "user_id": m.user_id, "role_id": m.role_id}
            for m in memberships_result.scalars().all()
        ]
        await self.db.execute(delete(AppMembership).where(AppMembership.app_id == app_id))
        await self.db.execute(delete(AppInvite).where(AppInvite.app_id == app_id))

        await self.db.execute(delete(PermissionGrant).where(
            PermissionGrant.role_id.in_(
                select(Role.id).where(Role.app_id == app_id)
            )
        ))
        await self.db.execute(delete(Role).where(Role.app_id == app_id))

        # Tables are reconciled, never wiped and rebuilt.
        #
        # This used to delete every table owned by the app and recreate it from
        # the snapshot. With ownership gone the equivalent scope would be the
        # whole org — i.e. reverting one app would drop every other app's tables
        # — so the delete is removed outright rather than widened. It was always
        # heavier than it needed to be: the physical tables and their rows were
        # never dropped here anyway, so this only ever rewrote metadata.
        #
        # Upsert by id instead: snapshot tables that still exist are updated in
        # place, missing ones are recreated, and anything the snapshot does not
        # mention is left alone because another app may be using it.
        for table_data in snapshot.get("tables", []):
            table = (await self.db.execute(
                select(Table).where(Table.id == table_data["id"])
            )).scalar_one_or_none()
            if table is not None and table.share_subscription_id:
                continue  # a shared copy's schema comes only from its share
            if table is None:
                table = Table(id=table_data["id"], org_id=org_id)
                self.db.add(table)
            table.name = table_data["name"]
            table.physical_table_name = table_data["physical_table_name"]
            table.description = table_data.get("description")
            await self.db.flush()

            # Ensure physical table exists
            await self.provisioning.create_physical_table(table_data["physical_table_name"])

            # Fields ARE scoped to one table, so replacing them wholesale stays
            # correct — the blast radius is this table, which the snapshot names.
            await self.db.execute(delete(Field).where(Field.table_id == table_data["id"]))
            await self.db.flush()
            for field_data in table_data.get("fields", []):
                field = Field(
                    id=field_data["id"],
                    table_id=table_data["id"],
                    name=field_data["name"],
                    field_type=field_data["field_type"],
                    is_required=field_data.get("is_required", False),
                    is_unique=field_data.get("is_unique", False),
                    is_indexed=field_data.get("is_indexed", False),
                    formula=field_data.get("formula"),
                    display_order=field_data.get("display_order", 0),
                    related_table_id=field_data.get("related_table_id"),
                    default_value=field_data.get("default_value"),
                    auto_populate=field_data.get("auto_populate"),
                    link_config=field_data.get("link_config"),
                )
                self.db.add(field)

        # Recreate forms
        for form_data in snapshot.get("forms", []):
            form = Form(
                id=form_data["id"],
                app_id=app_id,
                table_id=form_data["table_id"],
                name=form_data["name"],
                description=form_data.get("description"),
                is_public=form_data.get("is_public", False),
                # These were left out, so reverting a version stripped every
                # form's tabs, success behaviour and related grids.
                steps_config=form_data.get("steps_config"),
                success_config=form_data.get("success_config"),
                data_grid_attachments=form_data.get("data_grid_attachments"),
                layout_config=form_data.get("layout_config"),
            )
            self.db.add(form)
            await self.db.flush()

            for ff_data in form_data.get("fields", []):
                ff = FormField(
                    id=ff_data["id"],
                    form_id=form_data["id"],
                    field_id=ff_data["field_id"],
                    display_order=ff_data.get("display_order", 0),
                    is_required=ff_data.get("is_required", False),
                    is_readonly=ff_data.get("is_readonly", False),
                    label=ff_data.get("label"),
                    col_span=ff_data.get("col_span", 2),
                    field_type_override=ff_data.get("field_type_override"),
                    visibility_condition=ff_data.get("visibility_condition"),
                    step_number=ff_data.get("step_number", 0),
                    validation_rules=ff_data.get("validation_rules"),
                    lookup_id=ff_data.get("lookup_id"),
                    lookup_field_map=ff_data.get("lookup_field_map"),
                    relation_display_field=ff_data.get("relation_display_field"),
                    relation_field_map=ff_data.get("relation_field_map"),
                    relation_table_id=ff_data.get("relation_table_id"),
                )
                self.db.add(ff)

        # Recreate reports
        for report_data in snapshot.get("reports", []):
            report = Report(
                id=report_data["id"],
                app_id=app_id,
                table_id=report_data["table_id"],
                name=report_data["name"],
                report_type=report_data["report_type"],
                config=report_data.get("config", {}),
            )
            self.db.add(report)

        # Recreate dashboards
        for dash_data in snapshot.get("dashboards", []):
            dashboard = Dashboard(
                id=dash_data["id"],
                app_id=app_id,
                name=dash_data["name"],
                layout=dash_data.get("layout", {}),
                page_kind=dash_data.get("page_kind", "standard"),
                custom_content=dash_data.get("custom_content"),
            )
            self.db.add(dashboard)

        # Recreate sections (reusable AI-built UI blocks). The snapshot stores
        # the published content under `content`; restore it as both the draft
        # and published content so the reverted app renders identically.
        for sec_data in snapshot.get("sections", []):
            section = Section(
                id=sec_data["id"],
                app_id=app_id,
                name=sec_data["name"],
                content=sec_data.get("content"),
                published_content=sec_data.get("content"),
            )
            self.db.add(section)

        # Recreate data grids
        for dg_data in snapshot.get("data_grids", []):
            dg = DataGrid(
                id=dg_data["id"],
                app_id=app_id,
                table_id=dg_data["table_id"],
                name=dg_data["name"],
                description=dg_data.get("description"),
                column_overrides=dg_data.get("column_overrides", {}),
                is_editable=dg_data.get("is_editable", True),
                save_mode=dg_data.get("save_mode", "batch"),
                # Snapshots taken before these settings existed carry neither
                # key; reverting to one restores the grid with both off.
                freeze_first_column=dg_data.get("freeze_first_column", False),
                show_totals_row=dg_data.get("show_totals_row", False),
            )
            self.db.add(dg)

        # Recreate workflows and steps
        for wf_data in snapshot.get("workflows", []):
            workflow = Workflow(
                id=wf_data["id"],
                app_id=app_id,
                name=wf_data["name"],
                is_active=wf_data.get("is_active", True),
                trigger_type=wf_data["trigger_type"],
                trigger_config=wf_data.get("trigger_config", {}),
            )
            self.db.add(workflow)
            await self.db.flush()

            for step_data in wf_data.get("steps", []):
                step = WorkflowStep(
                    id=step_data["id"],
                    workflow_id=wf_data["id"],
                    node_type=step_data.get("node_type", "action"),
                    label=step_data.get("label"),
                    action_type=step_data.get("action_type"),
                    action_config=step_data.get("action_config", {}),
                    next_step_id=step_data.get("next_step_id"),
                    branches=step_data.get("branches"),
                )
                self.db.add(step)

            # The snapshot carries steps, not the canvas drawing; without one
            # the editor shows an empty workflow (and its Save would wipe the
            # steps). Draw it from the restored steps.
            from app.services.workflow_service import WorkflowService
            await WorkflowService(self.db).redraw_flow_graph(workflow)

        # Recreate roles and grants
        for role_data in snapshot.get("roles", []):
            role = Role(
                id=role_data["id"],
                app_id=app_id,
                name=role_data["name"],
                is_builtin=role_data.get("is_builtin", False),
                description=role_data.get("description"),
            )
            self.db.add(role)
            await self.db.flush()

            for grant_data in role_data.get("grants", []):
                grant = PermissionGrant(
                    id=grant_data["id"],
                    role_id=role_data["id"],
                    resource_type=grant_data["resource_type"],
                    resource_id=grant_data.get("resource_id"),
                    action=grant_data["action"],
                    allowed=grant_data["allowed"],
                )
                self.db.add(grant)

        # Restore memberships — keep original role_id if it still exists, else use first built-in role
        snapshot_role_ids = {r["id"] for r in snapshot.get("roles", [])}
        fallback_role_id = next(
            (r["id"] for r in snapshot.get("roles", []) if r.get("is_builtin")),
            next((r["id"] for r in snapshot.get("roles", [])), None),
        )
        for m in saved_memberships:
            role_id = m["role_id"] if m["role_id"] in snapshot_role_ids else fallback_role_id
            if role_id:
                self.db.add(AppMembership(id=m["id"], app_id=app_id, user_id=m["user_id"], role_id=role_id))

        await self.db.flush()
