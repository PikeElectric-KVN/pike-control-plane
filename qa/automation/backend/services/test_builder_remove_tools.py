"""The App Builder can take back what it creates: delete_relationship,
update_tool and delete_tool.

It could create relationships and tools but not remove them, so a wrong link or
a stale tool had to be cleaned up by hand. Assertions are on the database — the
relationship row, the FK field, the physical column and constraint, the form's
child grids, the agent links — since those are what the user is left with.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

import app.system_tools  # noqa: F401  — triggers handler registration
from app.core.errors import NotFoundError, ValidationError
from app.models.agent import Agent
from app.models.agent_tool import AgentTool
from app.models.field import Field
from app.models.form import Form
from app.models.relationship import TableRelationship
from app.models.table import Table
from app.models.tool import Tool
from app.models.workflow import Workflow, WorkflowStep
from app.system_tools import builder_handlers as h

from ..planes import data_for_app
from .test_create_record_page import _link, _make_table, _seed_app


async def _orders_with_lines(db: AsyncSession):
    app_id, user_id = await _seed_app(db)
    for t in ("Orders", "Order Lines"):
        await _make_table(db, app_id, user_id, t)
    await _link(db, app_id, user_id, "Orders", "Order Lines")
    page = await h.create_record_page(
        db=db, app_id=app_id, actor_id=user_id,
        input_data={"parent_table": "Orders", "children": ["Order Lines"]},
    )
    return app_id, user_id, page


async def _lines(db: AsyncSession, app_id: str) -> Table:
    return (await db.execute(
        select(Table).where(Table.display_name == "Order Lines")
        .where(Table.id.in_(select(Field.table_id).where(Field.name == "title")))
        .order_by(Table.created_at.desc())
    )).scalars().first()


async def _column_and_fk(db: AsyncSession, app_id: str, table: Table, col: str) -> tuple[bool, bool]:
    data = await data_for_app(db, app_id)
    schema, name = table.physical_table_name.split(".", 1)
    has_col = (await data.execute(text(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_schema=:s AND table_name=:t AND column_name=:c"
    ), {"s": schema, "t": name, "c": col})).first() is not None
    has_fk = (await data.execute(text(
        "SELECT 1 FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid "
        "JOIN pg_namespace ns ON ns.oid = rel.relnamespace "
        "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY(con.conkey) "
        "WHERE con.contype='f' AND ns.nspname=:s AND rel.relname=:t AND att.attname=:c"
    ), {"s": schema, "t": name, "c": col})).first() is not None
    return has_col, has_fk


@pytest.mark.asyncio
class TestDeleteRelationship:
    async def test_removes_the_link_its_column_and_the_forms_child_grid(self, db_session: AsyncSession):
        app_id, user_id, page = await _orders_with_lines(db_session)
        lines = await _lines(db_session, app_id)
        assert await _column_and_fk(db_session, app_id, lines, "order_id") == (True, True)

        # Table order does not matter.
        result = await h.delete_relationship(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"from_table": "Order Lines", "to_table": "Orders"},
        )

        assert result["fk_column"] == "dropped"
        assert result["detached_from_forms"] == [page["form_name"]]
        assert (await db_session.execute(select(TableRelationship).where(
            TableRelationship.to_table_id == lines.id))).scalars().all() == []
        assert (await db_session.execute(select(Field).where(
            Field.table_id == lines.id, Field.name == "order_id"))).scalar_one_or_none() is None
        assert await _column_and_fk(db_session, app_id, lines, "order_id") == (False, False)
        form = (await db_session.execute(select(Form).where(Form.id == page["form_id"]))).scalar_one()
        await db_session.refresh(form)
        assert not form.data_grid_attachments

    async def test_keep_column_keeps_the_values_as_a_plain_column(self, db_session: AsyncSession):
        app_id, user_id, _ = await _orders_with_lines(db_session)
        lines = await _lines(db_session, app_id)

        result = await h.delete_relationship(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"from_table": "Orders", "to_table": "Order Lines", "keep_column": True},
        )

        assert result["fk_column"] == "kept"
        field = (await db_session.execute(select(Field).where(
            Field.table_id == lines.id, Field.name == "order_id"))).scalar_one()
        assert field.related_table_id is None
        assert await _column_and_fk(db_session, app_id, lines, "order_id") == (True, False)

    async def test_unknown_link_is_reported(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        for t in ("Vendors", "Parts"):
            await _make_table(db_session, app_id, user_id, t)
        with pytest.raises(NotFoundError):
            await h.delete_relationship(
                db=db_session, app_id=app_id, actor_id=user_id,
                input_data={"from_table": "Vendors", "to_table": "Parts"},
            )
        with pytest.raises(ValidationError):
            await h.delete_relationship(
                db=db_session, app_id=app_id, actor_id=user_id, input_data={"from_table": "Vendors"},
            )


@pytest.mark.asyncio
class TestToolLifecycle:
    async def _tool(self, db: AsyncSession):
        app_id, user_id = await _seed_app(db)
        created = await h.create_tool(
            db=db, app_id=app_id, actor_id=user_id,
            input_data={"name": "fetch_rates", "description": "old", "code": "return 1"},
        )
        return app_id, user_id, created["tool_id"]

    async def test_update_tool_changes_only_what_is_passed(self, db_session: AsyncSession):
        app_id, user_id, tool_id = await self._tool(db_session)
        result = await h.update_tool(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"name": "FETCH_RATES", "description": "Daily FX rates", "new_name": "fx_rates"},
        )
        assert result["updated"] == ["description", "name"]
        tool = await db_session.get(Tool, tool_id)
        await db_session.refresh(tool)
        assert (tool.name, tool.description, tool.code) == ("fx_rates", "Daily FX rates", "return 1")

    async def test_delete_tool_unlinks_agents(self, db_session: AsyncSession):
        app_id, user_id, tool_id = await self._tool(db_session)
        agent = Agent(app_id=app_id, name="Rates bot")
        db_session.add(agent)
        await db_session.flush()
        db_session.add(AgentTool(agent_id=agent.id, tool_id=tool_id))
        await db_session.flush()

        result = await h.delete_tool(
            db=db_session, app_id=app_id, actor_id=user_id, input_data={"name": "fetch_rates"},
        )

        assert result["removed_from_agents"] == ["Rates bot"]
        assert await db_session.get(Tool, tool_id) is None
        assert (await db_session.execute(
            select(AgentTool).where(AgentTool.tool_id == tool_id))).scalars().all() == []

    async def test_a_tool_a_workflow_calls_needs_force(self, db_session: AsyncSession):
        app_id, user_id, tool_id = await self._tool(db_session)
        wf = Workflow(app_id=app_id, name="Nightly rates")
        db_session.add(wf)
        await db_session.flush()
        db_session.add(WorkflowStep(workflow_id=wf.id, label="Get rates", action_type="tool",
                                    action_config={"tool_id": tool_id}))
        await db_session.flush()

        with pytest.raises(ValidationError) as exc:
            await h.delete_tool(db=db_session, app_id=app_id, actor_id=user_id,
                                input_data={"name": "fetch_rates"})
        assert "Nightly rates › Get rates" in exc.value.message
        assert await db_session.get(Tool, tool_id) is not None

        result = await h.delete_tool(db=db_session, app_id=app_id, actor_id=user_id,
                                     input_data={"name": "fetch_rates", "force": True})
        assert result["workflow_steps_now_broken"] == ["Nightly rates › Get rates"]

    async def test_system_tools_are_not_the_builders_to_delete(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        with pytest.raises(NotFoundError):
            await h.delete_tool(db=db_session, app_id=app_id, actor_id=user_id,
                                input_data={"name": "ai_builder.create_tool"})


@pytest.mark.asyncio
class TestBuilderSeesTools:
    """inspect_schema listed no tools, so asked to fix one the App Builder
    could not find it and created a second beside it."""

    async def test_inspect_schema_lists_tools_and_agents_with_their_use(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        made = await h.create_tool(
            db=db_session, app_id=app_id, actor_id=user_id,
            input_data={"name": "fetch_rates", "description": "Daily FX rates",
                        "code": "a = 1\nreturn a",
                        "input_schema": {"type": "object", "properties": {"currency": {"type": "string"}}}},
        )
        agent = Agent(app_id=app_id, name="Rates bot")
        db_session.add(agent)
        await db_session.flush()
        db_session.add(AgentTool(agent_id=agent.id, tool_id=made["tool_id"]))
        wf = Workflow(app_id=app_id, name="Nightly rates")
        db_session.add(wf)
        await db_session.flush()
        db_session.add(WorkflowStep(workflow_id=wf.id, label="Get rates", action_type="tool",
                                    action_config={"tool_id": made["tool_id"]}))
        await db_session.flush()

        schema = await h.inspect_schema(db=db_session, app_id=app_id, actor_id=user_id, input_data={})

        assert schema["tools"] == [{
            "id": made["tool_id"], "name": "fetch_rates", "description": "Daily FX rates",
            "inputs": ["currency"], "code_lines": 2,
            "agents": ["Rates bot"], "workflow_steps": ["Nightly rates › Get rates"],
        }]
        assert schema["agents"][0]["tools"] == ["fetch_rates"]
        assert schema["counts"]["tools"] == 1 and schema["counts"]["agents"] == 1

        tool = await h.get_tool(db=db_session, app_id=app_id, actor_id=user_id,
                                input_data={"name": "FETCH_RATES"})
        assert tool["code"] == "a = 1\nreturn a"
        assert tool["input_schema"]["properties"] == {"currency": {"type": "string"}}
        assert tool["agents"] == ["Rates bot"]

    async def test_get_tool_names_a_missing_tool(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        with pytest.raises(NotFoundError):
            await h.get_tool(db=db_session, app_id=app_id, actor_id=user_id, input_data={"name": "nope"})


@pytest.mark.asyncio
class TestRemovals:
    """delete_agent / delete_lookup / delete_data_grid / delete_saved_view /
    delete_custom_role: each refuses while still in use and names the uses."""

    async def test_delete_agent_guards_workflow_steps(self, db_session: AsyncSession):
        app_id, user_id = await _seed_app(db_session)
        agent = Agent(app_id=app_id, name="Summariser")
        db_session.add(agent)
        wf = Workflow(app_id=app_id, name="Digest")
        db_session.add(wf)
        await db_session.flush()
        db_session.add(WorkflowStep(workflow_id=wf.id, label="Summarise", action_type="agent",
                                    action_config={"agent_id": agent.id}))
        await db_session.flush()

        with pytest.raises(ValidationError) as exc:
            await h.delete_agent(db=db_session, app_id=app_id, actor_id=user_id, input_data={"name": "summariser"})
        assert "workflow Digest › Summarise" in exc.value.message
        out = await h.delete_agent(db=db_session, app_id=app_id, actor_id=user_id,
                                   input_data={"name": "Summariser", "force": True})
        assert out["now_broken"] == ["workflow Digest › Summarise"]
        assert await db_session.get(Agent, agent.id) is None

    async def test_delete_lookup_guards_columns(self, db_session: AsyncSession):
        from app.models.lookup import Lookup

        app_id, user_id = await _seed_app(db_session)
        await _make_table(db_session, app_id, user_id, "Tickets")
        await h.create_lookup(db=db_session, app_id=app_id, actor_id=user_id,
                              input_data={"name": "Priority", "lookup_type": "static",
                                          "options": [{"value": "hi", "label": "High"}]})
        await h.add_link_field(db=db_session, app_id=app_id, actor_id=user_id,
                               input_data={"table_name": "Tickets", "field_name": "priority",
                                           "links_to": "lookup", "target": "Priority"})
        with pytest.raises(ValidationError) as exc:
            await h.delete_lookup(db=db_session, app_id=app_id, actor_id=user_id, input_data={"name": "Priority"})
        assert "column" in exc.value.message and "priority" in exc.value.message

        out = await h.delete_lookup(db=db_session, app_id=app_id, actor_id=user_id,
                                    input_data={"name": "Priority", "force": True})
        assert out["deleted"] and out["now_broken"]
        assert (await db_session.execute(select(Lookup).where(
            Lookup.app_id == app_id, Lookup.name == "Priority"))).scalar_one_or_none() is None

    async def test_delete_data_grid_force_cleans_pages_and_forms(self, db_session: AsyncSession):
        from app.models.data_grid import DataGrid
        from app.models.report import Dashboard

        app_id, user_id, page = await _orders_with_lines(db_session)
        lines_grid = (await db_session.execute(select(DataGrid).where(
            DataGrid.app_id == app_id, DataGrid.name == "Order Lines"))).scalar_one()
        with pytest.raises(ValidationError) as exc:
            await h.delete_data_grid(db=db_session, app_id=app_id, actor_id=user_id,
                                     input_data={"name": "Order Lines"})
        assert f"form {page['form_name']} (child grid)" in exc.value.message

        orders_grid = await h.delete_data_grid(db=db_session, app_id=app_id, actor_id=user_id,
                                               input_data={"name": "Orders", "force": True})
        assert orders_grid["removed_from"] == ["page Orders"]
        list_page = (await db_session.execute(select(Dashboard).where(
            Dashboard.app_id == app_id, Dashboard.name == "Orders"))).scalar_one()
        await db_session.refresh(list_page)
        assert not any((c.get("widget") or {}).get("type") == "data_grid"
                       for t in list_page.layout["tabs"] for r in t["rows"] for c in r["cells"])
        assert await db_session.get(DataGrid, lines_grid.id) is not None

    async def test_delete_saved_view(self, db_session: AsyncSession):
        from app.models.saved_view import TableSavedView

        app_id, user_id = await _seed_app(db_session)
        await _make_table(db_session, app_id, user_id, "Tickets")
        await h.create_saved_view(db=db_session, app_id=app_id, actor_id=user_id,
                                  input_data={"table_name": "Tickets", "name": "Open", "view_type": "grid"})
        out = await h.delete_saved_view(db=db_session, app_id=app_id, actor_id=user_id,
                                        input_data={"table_name": "Tickets", "view_name": "open"})
        assert out["deleted"]
        assert (await db_session.execute(select(TableSavedView).where(
            TableSavedView.app_id == app_id))).scalars().all() == []

    async def test_delete_custom_role_moves_members_first(self, db_session: AsyncSession):
        from app.models.app_membership import AppMembership
        from app.models.role import Role

        app_id, user_id = await _seed_app(db_session)
        for builtin in ("Viewer", "Contributor", "Admin"):
            db_session.add(Role(app_id=app_id, name=builtin, is_builtin=True))
        await db_session.flush()
        await h.create_custom_role(db=db_session, app_id=app_id, actor_id=user_id,
                                   input_data={"name": "Auditor"})
        roles = {r.name: r for r in (await db_session.execute(
            select(Role).where(Role.app_id == app_id))).scalars().all()}
        db_session.add(AppMembership(app_id=app_id, user_id=user_id, role_id=roles["Auditor"].id))
        await db_session.flush()

        with pytest.raises(ValidationError):
            await h.delete_custom_role(db=db_session, app_id=app_id, actor_id=user_id,
                                       input_data={"name": "Viewer"})
        with pytest.raises(ValidationError) as exc:
            await h.delete_custom_role(db=db_session, app_id=app_id, actor_id=user_id,
                                       input_data={"name": "Auditor"})
        assert "reassign_to" in exc.value.message

        out = await h.delete_custom_role(db=db_session, app_id=app_id, actor_id=user_id,
                                         input_data={"name": "Auditor", "reassign_to": "Viewer"})
        assert out["members_moved"] == 1 and out["moved_to"] == "Viewer"
        m = (await db_session.execute(select(AppMembership).where(
            AppMembership.app_id == app_id, AppMembership.user_id == user_id))).scalar_one()
        assert m.role_id == roles["Viewer"].id
