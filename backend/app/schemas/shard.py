"""Shapes for the super-admin data-plane screen (app/api/routes/shards.py).

No field here is a credential. Servers are reported as `host:port` — the same
`_server_key` granularity Postgres enforces `max_connections` at, and the same
string the connection budget is keyed by — never as a DSN. That is a hard rule:
a super admin needs to know *which machine*, never how to log into it.
"""
from typing import Optional

from pydantic import BaseModel, Field


class WriterHealthResponse(BaseModel):
    server: str
    reachable: bool
    latency_ms: Optional[float] = None
    server_version: Optional[str] = None
    # True means a failover left this shard's writer as a standby — every write
    # to the shard is currently failing.
    in_recovery: bool = False
    error: Optional[str] = None


class ReplicaHealthResponse(BaseModel):
    server: str
    reachable: bool
    # False on a reachable server means the DSN points at a primary, not a
    # standby. Reads are not routed there however healthy it looks.
    in_recovery: bool = False
    # None means the standby has replayed everything it has been sent, which is
    # zero lag, not unknown lag.
    lag_seconds: Optional[float] = None
    # Whether this replica would serve a read right now, given the shard's
    # effective lag threshold. Computed server-side so the UI and the router
    # can never disagree about it.
    usable: bool = False
    error: Optional[str] = None


class ShardResponse(BaseModel):
    id: str
    label: str = ""
    is_accepting_new_orgs: bool = True
    reads_from_replica: bool = False
    # None means "inherit REPLICA_MAX_LAG_SECONDS"; `effective_max_lag_seconds`
    # is what the router actually applies.
    max_replica_lag_seconds: Optional[int] = None
    effective_max_lag_seconds: int

    org_count: int = 0
    moving_org_count: int = 0

    # A shard id in DB_SHARD_DSNS with no row in `shards`. Orgs cannot be placed
    # there — `orgs.shard_id` is an FK — so this is a registry that needs a row.
    is_registered: bool = True
    # A row in `shards` with no DSN in this deployment. The dangerous direction:
    # orgs may already be placed there, and each one fails on its first record
    # request.
    is_configured: bool = True
    is_default: bool = False
    # The single-database deployment: this shard IS the control database and
    # shares its pool. Sharding is on; nothing has moved.
    is_control_db: bool = False

    writer: WriterHealthResponse
    replicas: list[ReplicaHealthResponse] = Field(default_factory=list)


class ShardUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=255)
    is_accepting_new_orgs: Optional[bool] = None
    reads_from_replica: Optional[bool] = None
    # ge=0 matches the CHECK constraint in migration 198. Zero is meaningful
    # ("only a standby that has replayed everything"); negative is not.
    max_replica_lag_seconds: Optional[int] = Field(default=None, ge=0)


class ServerBudget(BaseModel):
    server: str
    # Peak connections this deployment can open against the server:
    # (pool + overflow) x BACKEND_MAX_REPLICAS, summed over every engine that
    # resolves to it.
    peak_connections: int
    over_cap: bool


class BudgetResponse(BaseModel):
    servers: list[ServerBudget]
    # 0 means the boot check is disabled — only the operator knows the tier's
    # max-user-connections (Azure Flexible Server: B1ms 35, D2s_v3 844).
    max_user_connections: int
    backend_max_replicas: int


class OrgPlacementResponse(BaseModel):
    id: str
    name: str
    slug: str
    shard_id: Optional[str] = None
    data_plane_status: str = "active"
    db_schema: Optional[str] = None

    model_config = {"from_attributes": True}
