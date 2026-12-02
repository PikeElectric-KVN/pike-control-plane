"""Tests for ai_builder.create_record_page — the master-detail composite tool.

A parent table with one-to-many children should produce ONE record page (a
Details tab plus a child-grid tab per relationship) rather than a separate
top-level screen per table, and a list page whose rows open it.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401  — triggers handler registration
from app.core.errors import ValidationError
from app.models.app import App
from app.models.form import Form
from app.models.org import Org
from app.models.report import Dashboard
from app.models.user import User
from app.system_tools import builder_handlers

from ..planes import commit_all, data_for_org


# ── Helpers ────────────────────────────────────────────────────────────────


async def _seed_app(db: AsyncSession) -> tuple[str, str]:
    """Return (app_id, user_id) for an app whose physical schema exists, so
    create_table_with_fields can provision real tables into it."""
    schema = f"org_recpage_{uuid.uuid4().hex[:8]}"
    org = Org(
        id=str(uuid.uuid4()),
        name="RecordPage Org",
        slug=f"recpage-{uuid.uuid4().hex[:8]}",
        db_schema=schema,
    )
    db.add(org)
    await db.flush()
    app_row = App(
        id=str(uuid.uuid4()),
        org_id=org.id,
        name="RecordPage App",
        status="draft",
    )
    db.add(app_row)
    await db.flush()
    user = User(
        id=str(uuid.uuid4()),
        email=f"recpage-{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="x",
        full_name="Record Page User",
    )
    db.add(user)
    await db.flush()
    # The org schema has to exist where the physical tables are provisioned,
    # which is the org's shard — not the control database the `orgs` row is in.
    # `create_table_with_fields` below runs its DDL on the data session, so the
    # schema is created through the same one.
    data = await data_for_org(db, org.id)
    await data.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    await commit_all(db)
    return app_row.id, user.id


async def _make_table(db: AsyncSession, app_id: str, user_id: str, name: str) -> None:
    await builder_handlers.create_table_with_fields(
        db=db, app_id=app_id, actor_id=user_id,
        input_data={"name": name, "fields": [{"name": "title", "field_type": "text"}]},
    )


async def _link(db: AsyncSession, app_id: str, user_id: str, parent: str, child: str) -> None:
    await builder_handlers.create_relationship(
        db=db, app_id=app_id, actor_id=user_id,
        input_data={
            "from_table": parent, "to_table": child,
            "relationship_type": "one_to_many",
        },
    )


def _widgets_of_type(page: Dashboard, widget_type: str) -> list[dict]:
    return [
        cell["widget"]
        for tab in (page.layout or {}).get("tabs", [])
        for row in tab.get("rows", [])
        for cell in row.get("cells", [])
        if cell.get("widget") and cell["widget"]["type"] == widget_type
    ]


# ── Tests ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
class TestCreateRecordPage:
    async def test_validates_required_inputs(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        with pytest.raises(ValidationError):
            await builder_handlers.create_record_page(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"parent_table": "Companies"},  # no children
            )
        with pytest.raises(ValidationError):
            await builder_handlers.create_record_page(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"children": ["NDAs"]},  # no parent_table
            )

    async def test_builds_tabs_attachments_and_pages(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs", "Contacts"):
            await _make_table(db_session, app_id, user_id, t)
        for child in ("NDAs", "Contacts"):
            await _link(db_session, app_id, user_id, "Companies", child)

        result = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs", "Contacts"]},
        )

        assert result["skipped"] == []
        assert result["tabs"] == ["Details", "NDAs", "Contacts"]
        assert [a["tab_index"] for a in result["attached"]] == [1, 2]
        assert result["form_created"] is True
        # Page name defaults to the singular of the parent table.
        assert result["page_name"] == "Company"

        form = (await db_session.execute(
            select(Form).where(Form.id == result["form_id"])
        )).scalar_one()
        assert [t["label"] for t in form.steps_config] == ["Details", "NDAs", "Contacts"]
        assert len(form.data_grid_attachments) == 2
        for att in form.data_grid_attachments:
            assert att["relationship_id"]
            assert att["data_grid_id"]
            assert att["tab_index"] in (1, 2)

        # The record page's form widget hydrates from the ?record= URL param.
        page = (await db_session.execute(
            select(Dashboard).where(Dashboard.id == result["page_id"])
        )).scalar_one()
        form_widgets = _widgets_of_type(page, "form")
        assert len(form_widgets) == 1
        assert form_widgets[0]["config"]["record_source"] == "url"

        # The list page's grid widget points back at the record page.
        list_page = (await db_session.execute(
            select(Dashboard).where(
                Dashboard.app_id == app_id, Dashboard.name == result["list_page_name"]
            )
        )).scalar_one()
        grid_widgets = _widgets_of_type(list_page, "data_grid")
        assert len(grid_widgets) == 1
        assert grid_widgets[0]["config"]["record_page_id"] == result["page_id"]

    async def test_record_page_is_hidden_with_a_back_button(self, db_session: AsyncSession):
        """Opened from the nav, a record page is an empty form — its way in is a
        list row. So it stays out of the nav, and the way back to the rows is a
        Back button above the form, falling back to the list page on a deep
        link."""
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs"):
            await _make_table(db_session, app_id, user_id, t)
        await _link(db_session, app_id, user_id, "Companies", "NDAs")

        result = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs"]},
        )

        page = (await db_session.execute(
            select(Dashboard).where(Dashboard.id == result["page_id"])
        )).scalar_one()
        list_page = (await db_session.execute(
            select(Dashboard).where(
                Dashboard.app_id == app_id, Dashboard.name == result["list_page_name"]
            )
        )).scalar_one()
        await db_session.refresh(page)
        assert page.layout.get("hidden") is True
        assert "hidden" not in (list_page.layout or {})

        first_row = page.layout["tabs"][0]["rows"][0]
        [back] = [c["widget"] for c in first_row["cells"]]
        assert back["type"] == "link"
        assert back["config"]["link_type"] == "back"
        assert back["config"]["target_dashboard_id"] == list_page.id
        assert len(_widgets_of_type(page, "form")) == 1

    async def test_child_without_relationship_is_skipped_not_fatal(self, db_session: AsyncSession):
        """A child the user never linked must not sink the whole call — the
        others still get tabs and the response names what to fix."""
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs", "Orphans"):
            await _make_table(db_session, app_id, user_id, t)
        await _link(db_session, app_id, user_id, "Companies", "NDAs")

        result = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs", "Orphans"]},
        )

        assert [a["table_name"] for a in result["attached"]] == ["NDAs"]
        assert [s["table_name"] for s in result["skipped"]] == ["Orphans"]
        assert "create_relationship" in result["skipped"][0]["reason"]
        assert "create_relationship" in result["hint"]

    async def test_rerun_updates_in_place(self, db_session: AsyncSession):
        """Re-running (the refinement path) refines the existing form instead
        of stacking duplicate tabs / attachments."""
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs"):
            await _make_table(db_session, app_id, user_id, t)
        await _link(db_session, app_id, user_id, "Companies", "NDAs")

        first = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs"]},
        )
        form = (await db_session.execute(
            select(Form).where(Form.id == first["form_id"])
        )).scalar_one()
        tab_ids = [t["id"] for t in form.steps_config]
        attachment_ids = [a["id"] for a in form.data_grid_attachments]

        second = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs"]},
        )

        assert second["form_id"] == first["form_id"]
        assert second["page_id"] == first["page_id"]
        assert second["form_created"] is False
        await db_session.refresh(form)
        assert [t["id"] for t in form.steps_config] == tab_ids
        assert [a["id"] for a in form.data_grid_attachments] == attachment_ids
        assert len(form.data_grid_attachments) == 1

    async def test_child_tables_are_not_reported_as_unwidgeted(self, db_session: AsyncSession):
        """The todo list a new page returns must not name child tables that
        already live as tabs on a record page — following that nag is how the
        model ends up rebuilding the flat one-screen-per-table layout."""
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs", "Contacts"):
            await _make_table(db_session, app_id, user_id, t)
        for child in ("NDAs", "Contacts"):
            await _link(db_session, app_id, user_id, "Companies", child)
        await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Companies", "children": ["NDAs", "Contacts"]},
        )

        result = await builder_handlers.create_dashboard(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"name": "Analytics"},
        )
        pending_tables = {
            r["name"] for r in result.get("unwidgeted_resources", []) if r["kind"] == "table"
        }
        assert "NDAs" not in pending_tables
        assert "Contacts" not in pending_tables
        # The parent is still fair game — it isn't a tab on anything.
        assert "Companies" in pending_tables

    async def test_custom_labels_and_no_list_page(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        for t in ("Companies", "NDAs"):
            await _make_table(db_session, app_id, user_id, t)
        await _link(db_session, app_id, user_id, "Companies", "NDAs")

        result = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={
                "parent_table": "Companies",
                "children": [{"table_name": "NDAs", "label": "Agreements"}],
                "page_name": "Company Detail",
                "details_tab_label": "Overview",
                "list_page": False,
            },
        )

        assert result["tabs"] == ["Overview", "Agreements"]
        assert result["page_name"] == "Company Detail"
        assert result["list_page_name"] is None
        assert result["parent_grid_id"] is None

    async def _three_levels(self, db: AsyncSession):
        app_id, user_id = await _seed_app(db)
        for t in ("Orders", "Order Lines", "Line Splits"):
            await _make_table(db, app_id, user_id, t)
        await _link(db, app_id, user_id, "Orders", "Order Lines")
        await _link(db, app_id, user_id, "Order Lines", "Line Splits")
        return app_id, user_id

    async def _attachment(self, db: AsyncSession, form_id: str) -> dict:
        form = (await db.execute(select(Form).where(Form.id == form_id))).scalar_one()
        await db.refresh(form)
        (att,) = form.data_grid_attachments
        return att

    async def test_a_child_with_children_drills_into_its_own_record_page(
        self, db_session: AsyncSession,
    ):
        """Orders → Order Lines → Line Splits. The Order page's Lines rows had
        no drill-down in the portal: nothing told the grid where a line opens."""
        app_id, user_id = await self._three_levels(db_session)

        top = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        assert top["children_needing_record_page"] == ["Order Lines"]
        assert "Order Lines" in top["hint"] and "list_page=false" in top["hint"]
        assert "record_page_id" not in await self._attachment(db_session, top["form_id"])

        line = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Order Lines", "children": ["Line Splits"],
                        "list_page": False},
        )
        assert line["children_needing_record_page"] == []
        assert line["rows_drill_from"] == ["Orders"]
        att = await self._attachment(db_session, top["form_id"])
        assert att["record_page_id"] == line["page_id"]

    async def test_a_child_page_built_first_is_picked_up_by_the_parent(
        self, db_session: AsyncSession,
    ):
        app_id, user_id = await self._three_levels(db_session)
        line = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Order Lines", "children": ["Line Splits"],
                        "list_page": False},
        )
        top = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        assert top["children_needing_record_page"] == []
        att = await self._attachment(db_session, top["form_id"])
        assert att["record_page_id"] == line["page_id"]

        # Re-running the parent keeps the drill target.
        again = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        assert (await self._attachment(db_session, again["form_id"]))["record_page_id"] == line["page_id"]

    async def test_attach_data_grid_to_form_wires_the_drill_target(self, db_session: AsyncSession):
        app_id, user_id = await self._three_levels(db_session)
        line = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Order Lines", "children": ["Line Splits"],
                        "list_page": False},
        )
        await builder_handlers.create_form(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"table_name": "Orders", "name": "Order Entry"},
        )
        await builder_handlers._find_or_create_grid(
            db_session, app_id, user_id, table_name="Order Lines", grid_name="Order Lines",
        )
        result = await builder_handlers.attach_data_grid_to_form(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"form_name": "Order Entry", "grid_name": "Order Lines"},
        )
        assert result["rows_open"] == line["page_id"]

    async def test_a_record_page_built_by_hand_is_wired_too(self, db_session: AsyncSession):
        app_id, user_id = await self._three_levels(db_session)
        top = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        await builder_handlers.create_form(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"table_name": "Order Lines", "name": "Line"},
        )
        page = await builder_handlers.create_dashboard(
            db=db_session, app_id=app_id, actor_id=user_id, input_data={"name": "Line Page"},
        )
        result = await builder_handlers.add_dashboard_widget(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"dashboard_name": "Line Page", "widget_type": "form", "source_name": "Line",
                        "config": {"record_source": "url"}},
        )
        assert result["rows_drill_from"] == ["Orders"]
        att = await self._attachment(db_session, top["form_id"])
        assert att["record_page_id"] == result["dashboard_id"]
        assert page

    async def test_link_child_grids_repairs_and_explicit_targets_are_checked(
        self, db_session: AsyncSession,
    ):
        app_id, user_id = await self._three_levels(db_session)
        top = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        line = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Order Lines", "children": ["Line Splits"],
                        "list_page": False},
        )
        form = (await db_session.execute(select(Form).where(Form.id == top["form_id"]))).scalar_one()

        # A target that is not a record page for Order Lines (the Orders list page).
        list_page = (await db_session.execute(select(Dashboard).where(
            Dashboard.app_id == app_id, Dashboard.name == "Orders"))).scalar_one()
        form.data_grid_attachments = [{**form.data_grid_attachments[0], "record_page_id": list_page.id}]
        await db_session.commit()
        findings = await builder_handlers._child_grid_findings(db_session, app_id)
        assert [f["kind"] for f in findings if f["resource"]["name"] == "Orders"] == ["child_grid_wrong_target"]

        result = await builder_handlers.update_form_layout(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"form_name": "Orders", "link_child_grids": True},
        )
        assert result["child_grids"] == [{"grid": "Order Lines", "rows_open_on": line["page_name"]}]
        assert (await self._attachment(db_session, top["form_id"]))["record_page_id"] == line["page_id"]
        assert not [f for f in await builder_handlers._child_grid_findings(db_session, app_id)
                    if f["resource"]["name"] == "Orders"]

        with pytest.raises(ValidationError):
            await builder_handlers.update_form_layout(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"form_name": "Orders",
                            "child_grid_pages": [{"grid_name": "Order Lines", "page_name": "Orders"}]},
            )
        await builder_handlers.update_form_layout(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"form_name": "Orders",
                        "child_grid_pages": [{"grid_name": "Order Lines", "page_name": ""}]},
        )
        assert "record_page_id" not in await self._attachment(db_session, top["form_id"])
        assert [f["kind"] for f in await builder_handlers._child_grid_findings(db_session, app_id)
                if f["resource"]["name"] == "Orders"] == ["child_grid_no_target"]

    async def test_audit_flags_a_child_with_children_but_no_record_page(self, db_session: AsyncSession):
        app_id, user_id = await self._three_levels(db_session)
        await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Orders", "children": ["Order Lines"]},
        )
        kinds = [f["kind"] for f in await builder_handlers._child_grid_findings(db_session, app_id)]
        assert kinds == ["child_grid_no_record_page"]


def test_singular_handles_common_plurals():
    from app.system_tools.builder_handlers import _singular
    assert _singular("Companies") == "Company"
    assert _singular("NDAs") == "NDA"
    assert _singular("Addresses") == "Address"
    assert _singular("Opportunities") == "Opportunity"
    assert _singular("Contacts") == "Contact"
    assert _singular("Status") == "Status"   # -us is not a plural marker


@pytest.mark.asyncio
class TestRecordPicker:
    """A record page's "Switch record" list: configured by create_record_page,
    adjustable with update_form_layout(record_picker=…), searched
    case-insensitively over the configured columns."""

    async def _requests(self, db: AsyncSession):
        app_id, user_id = await _seed_app(db)
        await builder_handlers.create_table_with_fields(
            db=db, app_id=app_id, actor_id=user_id,
            input_data={"name": "Requests", "fields": [
                {"name": "requested_by", "field_type": "text"},
                {"name": "request_number", "field_type": "text"},
                {"name": "status", "field_type": "select"},
                {"name": "needed_on", "field_type": "date"},
                {"name": "notes", "field_type": "text"},
            ]},
        )
        await _make_table(db, app_id, user_id, "Request Lines")
        await _link(db, app_id, user_id, "Requests", "Request Lines")
        return app_id, user_id

    async def test_record_page_gets_a_picker_and_keeps_a_configured_one(self, db_session: AsyncSession):
        app_id, user_id = await self._requests(db_session)
        page = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Requests", "children": ["Request Lines"]},
        )
        picker = page["record_picker"]
        assert picker["title_field"] == "requested_by"  # the first text column
        # A status first, then the number, then the date tell requests apart.
        assert picker["detail_fields"] == ["status", "request_number", "needed_on"]
        assert "requested_by" in picker["search_fields"] and "request_number" in picker["search_fields"]

        changed = await builder_handlers.update_form_layout(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"form_name": "Requests", "record_picker": {"title_field": "Request_Number"}},
        )
        assert changed["record_picker"]["title_field"] == "request_number"
        assert changed["record_picker"]["detail_fields"] == picker["detail_fields"]  # kept

        again = await builder_handlers.create_record_page(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"parent_table": "Requests", "children": ["Request Lines"]},
        )
        assert again["record_picker"]["title_field"] == "request_number"

        auto = await builder_handlers.update_form_layout(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"form_name": "Requests", "record_picker": "auto"},
        )
        assert auto["record_picker"] == picker

    async def test_picker_columns_must_exist(self, db_session: AsyncSession):
        app_id, user_id = await self._requests(db_session)
        await builder_handlers.create_form(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"table_name": "Requests", "name": "Requests"},
        )
        with pytest.raises(ValidationError):
            await builder_handlers.update_form_layout(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"form_name": "Requests", "record_picker": {"detail_fields": ["nope"]}},
            )
        with pytest.raises(ValidationError):
            await builder_handlers.update_form_layout(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"form_name": "Requests",
                            "record_picker": {"detail_fields": ["status", "notes", "needed_on", "request_number"]}},
            )

    async def test_search_ignores_case_and_follows_the_configured_columns(self, db_session: AsyncSession):
        from app.models.table import Table
        from app.services.record_service import RecordService

        app_id, user_id = await self._requests(db_session)
        await builder_handlers.insert_records(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"table_name": "Requests", "records": [
                {"requested_by": "Michael Chen", "request_number": "SR-0001", "notes": "boots"},
                {"requested_by": "Ann Lee", "request_number": "SR-0002", "notes": "michael's gloves"},
            ]},
        )
        table_id = (await db_session.execute(select(Table.id).where(
            Table.display_name == "Requests").order_by(Table.created_at.desc()))).scalars().first()
        svc = RecordService(db_session, acting_app_id=app_id)

        rows, total = await svc.list_records(table_id, search="michael")
        assert total == 2  # every text column, any case

        rows, total = await svc.list_records(table_id, search="MICHAEL", search_fields=["requested_by"])
        assert [r["requested_by"] for r in rows] == ["Michael Chen"]

        rows, total = await svc.list_records(table_id, search="sr-0002", search_fields=["request_number"])
        assert [r["request_number"] for r in rows] == ["SR-0002"]
