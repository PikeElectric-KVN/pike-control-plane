from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class OrgCreate(BaseModel):
    name: str
    slug: str


class OrgUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    members_can_create_apps: Optional[bool] = None
    app_creation_role: Optional[str] = None


class OrgResponse(BaseModel):
    id: str
    name: str
    slug: str
    members_can_create_apps: bool = True
    app_creation_role: str = "admin"
    # Postgres schema holding the physical tables of every app in this org
    # (e.g. `org_acme_a1b2c3`). NULL only for an org whose schema hasn't been
    # provisioned yet — `OrgService.ensure_org_schema` fills it in before any
    # table can be created.
    db_schema: Optional[str] = None
    # Which shard holds this org's records, and whether it is reachable right
    # now. `data_plane_status == "moving"` is why an otherwise healthy org
    # returns 503 from every record route — surfaced here so the UI can say so
    # instead of showing a generic outage. Neither field is a credential; DSNs
    # live only in the DB_SHARD_DSNS secret.
    shard_id: Optional[str] = None
    data_plane_status: str = "active"
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class OrgMembershipCreate(BaseModel):
    user_id: str
    role: str


class OrgMembershipUpdate(BaseModel):
    role: Optional[str] = None


class OrgMembershipResponse(BaseModel):
    id: str
    org_id: str
    user_id: str
    role: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
