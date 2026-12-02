from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.models.app import App
from app.models.field import Field
from app.models.org import Org
from app.models.relationship import TableRelationship
from app.models.table import Table
from app.repositories.relationship_repo import RelationshipRepository
from app.schemas.relationship import RelationshipCreate, RelationshipUpdate


class DesignerService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.relationship_repo = RelationshipRepository(db)

    async def get_designer_layout(self, app_id: str) -> dict[str, Any]:
        app_result = await self.db.execute(select(App).where(App.id == app_id))
        app = app_result.scalar_one_or_none()
        if not app:
            raise NotFoundError(f"App {app_id} not found")
        # The org's relationships, not just this app's: forms, grids and reports
        # read them from here, and one drawn in the org DB Designer is stamped
        # with whichever app granted the edit.
        relationships = await self._org_relationships(app.org_id)
        layout = await self._layout(app.org_id, app.designer_canvas, relationships)
        return {"app_id": app_id, **layout}

    async def get_org_designer_layout(self, org_id: str) -> dict[str, Any]:
        """The org's designer: every table, every relationship between them, and
        the org's own arrangement of the canvas.

        Relationships are taken by TABLE rather than by app, as the data model
        snapshot does — `TableRelationship.app_id` only records which app drew
        the edge, and the FK it provisions is in the shared schema either way.
        """
        org = await self.db.get(Org, org_id)
        if not org:
            raise NotFoundError(f"Org {org_id} not found")
        relationships = await self._org_relationships(org_id)
        layout = await self._layout(org_id, org.designer_canvas, relationships)
        return {"org_id": org_id, **layout}

    async def save_org_designer_layout(self, org_id: str, layout: dict[str, Any]) -> dict[str, Any]:
        org = await self.db.get(Org, org_id)
        if not org:
            raise NotFoundError(f"Org {org_id} not found")
        existing = org.designer_canvas or {}
        new_canvas = {
            **existing,
            "node_positions": layout.get("node_positions", existing.get("node_positions", {})),
            "viewport": layout.get("viewport", existing.get("viewport", {})),
        }
        # Direct UPDATE, as save_designer_layout does — avoids JSON dirty-tracking.
        await self.db.execute(
            update(Org).where(Org.id == org_id).values(designer_canvas=new_canvas)
        )
        await self.db.flush()
        self.db.expire(org)
        return await self.get_org_designer_layout(org_id)

    async def _org_relationships(self, org_id: str) -> list[TableRelationship]:
        org_tables = select(Table.id).where(Table.org_id == org_id)
        return list((await self.db.execute(
            select(TableRelationship).where(TableRelationship.from_table_id.in_(org_tables))
        )).scalars().all())

    async def _layout(
        self,
        org_id: str,
        canvas: dict[str, Any] | None,
        relationships: list[TableRelationship],
    ) -> dict[str, Any]:
        # Every table in the org is on the canvas — apps share one schema, so
        # there's nothing to link in. No table is "foreign" any more either:
        # tables have no owning app, so `is_linked` is always False and is kept
        # only so the canvas keeps rendering against an unchanged shape.
        tables_result = await self.db.execute(
            select(Table).where(Table.org_id == org_id)
        )
        tables = list(tables_result.scalars().all())

        # Fetch all fields for all tables in one query
        table_ids = [t.id for t in tables]
        fields_result = await self.db.execute(
            select(Field)
            .where(Field.table_id.in_(table_ids))
            .order_by(Field.display_order)
        )
        all_fields = fields_result.scalars().all()
        fields_by_table: dict[str, list] = {t.id: [] for t in tables}
        for f in all_fields:
            fields_by_table[f.table_id].append(f)

        canvas = canvas or {}
        node_positions = canvas.get("node_positions", {})
        viewport = canvas.get("viewport", {"x": 0, "y": 0, "zoom": 0.7})

        return {
            "node_positions": node_positions,
            "viewport": viewport,
            "tables": [
                {
                    "id": t.id,
                    "name": t.name,
                    "physical_table_name": t.physical_table_name,
                    "is_linked": False,
                    "fields": [
                        {
                            "id": f.id,
                            "name": f.name,
                            "field_type": f.field_type,
                            "is_required": f.is_required,
                            "is_unique": f.is_unique,
                            "is_indexed": f.is_indexed,
                            "is_system": f.is_system,
                            "is_primary_key": f.is_primary_key,
                            "display_order": f.display_order,
                            "related_table_id": f.related_table_id,
                        }
                        for f in fields_by_table[t.id]
                    ],
                }
                for t in tables
            ],
            "relationships": [
                {
                    "id": r.id,
                    "from_table_id": r.from_table_id,
                    "to_table_id": r.to_table_id,
                    "relationship_type": r.relationship_type,
                    "from_field_id": r.from_field_id,
                    "to_field_id": r.to_field_id,
                    "fk_column_name": r.fk_column_name,
                    "canvas_x": r.canvas_x,
                    "canvas_y": r.canvas_y,
                }
                for r in relationships
            ],
        }

    async def save_designer_layout(self, app_id: str, layout: dict[str, Any]) -> dict[str, Any]:
        app_result = await self.db.execute(select(App).where(App.id == app_id))
        app = app_result.scalar_one_or_none()
        if not app:
            raise NotFoundError(f"App {app_id} not found")

        # Persist node positions and viewport via direct UPDATE (avoids JSON dirty-tracking issues)
        existing = app.designer_canvas or {}
        new_canvas = {
            **existing,
            "node_positions": layout.get("node_positions", existing.get("node_positions", {})),
            "viewport": layout.get("viewport", existing.get("viewport", {})),
        }
        await self.db.execute(
            update(App).where(App.id == app_id).values(designer_canvas=new_canvas)
        )
        await self.db.flush()
        # Expire the cached ORM object so get_designer_layout re-reads from DB
        self.db.expire(app)

        return await self.get_designer_layout(app_id)

    async def _get_table(self, table_id: str) -> Table | None:
        result = await self.db.execute(select(Table).where(Table.id == table_id))
        return result.scalar_one_or_none()

    async def create_relationship(self, app_id: str | None, data: RelationshipCreate) -> TableRelationship:
        # Derive fk_column_name for edge-label display from whichever side holds
        # the FK column. For one_to_many the FK lives on the TARGET (the "many"
        # side → to_field_id); for every other type it lives on the SOURCE
        # (from_field_id). Previously this always preferred from_field_id, so a
        # one_to_many stored the parent's PK ("id") as the FK column name instead
        # of the real FK (e.g. emp.dept_id), making the relationship render as
        # "dept.id → emp.id" after creation.
        from app.models.field import Field as FieldModel
        fk_column_name = None
        if data.relationship_type == "one_to_many":
            fk_field_id = data.to_field_id or data.from_field_id
        else:
            fk_field_id = data.from_field_id or data.to_field_id
        if fk_field_id:
            result = await self.db.execute(
                select(FieldModel).where(FieldModel.id == fk_field_id)
            )
            field = result.scalar_one_or_none()
            if field:
                fk_column_name = field.name

        return await self.relationship_repo.create(
            app_id=app_id,
            from_table_id=data.from_table_id,
            to_table_id=data.to_table_id,
            relationship_type=data.relationship_type,
            from_field_id=data.from_field_id or None,
            to_field_id=data.to_field_id or None,
            fk_column_name=fk_column_name,
            junction_table_name=None,
            canvas_x=data.canvas_x,
            canvas_y=data.canvas_y,
        )

    async def update_relationship(
        self, relationship_id: str, data: RelationshipUpdate
    ) -> TableRelationship:
        rel = await self.relationship_repo.get_by_id(relationship_id)
        if not rel:
            raise NotFoundError(f"Relationship {relationship_id} not found")
        updates = data.model_dump(exclude_none=True)
        return await self.relationship_repo.update(rel, **updates)

    async def delete_relationship(self, relationship_id: str) -> None:
        rel = await self.relationship_repo.get_by_id(relationship_id)
        if not rel:
            raise NotFoundError(f"Relationship {relationship_id} not found")
        await self.relationship_repo.delete(rel)
