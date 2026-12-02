from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class RelationshipCreate(BaseModel):
    from_table_id: str
    to_table_id: str
    relationship_type: str
    fk_column_name: Optional[str] = None   # name for the FK column to create (1:1 / 1:N)
    from_field_id: Optional[str] = None
    to_field_id: Optional[str] = None
    canvas_x: float = 0.0
    canvas_y: float = 0.0


class RelationshipUpdate(BaseModel):
    relationship_type: Optional[str] = None
    canvas_x: Optional[float] = None
    canvas_y: Optional[float] = None


class RelationshipResponse(BaseModel):
    id: str
    app_id: str | None = None
    from_table_id: str
    to_table_id: str
    relationship_type: str
    from_field_id: Optional[str] = None
    to_field_id: Optional[str] = None
    fk_column_name: Optional[str] = None
    junction_table_name: Optional[str] = None
    canvas_x: float
    canvas_y: float
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
