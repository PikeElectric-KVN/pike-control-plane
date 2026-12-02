from datetime import datetime
from pydantic import BaseModel


class AICheckpointCreate(BaseModel):
    resource_type: str  # "dashboard" | "section"
    resource_id: str
    label: str
    content: dict  # {html, css, js}


class AICheckpointResponse(BaseModel):
    id: str
    app_id: str
    user_id: str
    resource_type: str
    resource_id: str
    label: str
    content: dict
    created_at: datetime

    model_config = {"from_attributes": True}
