"""Super-admin view and control of the data plane.

Answers the three questions an operator currently opens psql for — which shard
holds this org, is that shard healthy and still taking new orgs, and how close
are we to the connection cap — and exposes the two switches that are safe to
flip from a web request: `is_accepting_new_orgs` and `reads_from_replica`.

What is deliberately NOT here
-----------------------------
Moving an org between shards. That is `scripts/move_org.py`: a minutes-long
`pg_dump`/`pg_restore` and binary-COPY pipeline with a quiesce window, a verify
pass and a rollback path. Fronting it with an HTTP request would need a job
table, a worker and progress streaming before it was any safer than the CLI,
and less inspectable when it went wrong.

Two things to read carefully
----------------------------
1. **Health answers describe ONE backend replica** — whichever served the
   request. Reachability, lag and latency are facts about the Postgres server
   being probed, so that is fine. The policy values are read through
   `shard_policy`'s in-process cache, so a change made here reaches other
   backend replicas within `SHARD_MAP_TTL_SECONDS`, not instantly.
2. **No response carries a DSN.** Servers are reported as `host:port`. The
   `shards` table never held credentials and neither does this API; the whole
   point of keeping DSNs in `DB_SHARD_REPLICA_DSNS` / `DB_SHARD_DSNS` is that a
   leak from the control plane leaks nothing.

Platform-level changes are logged, not audit-evented. `audit_events` lives on
an org's shard and `emit_event` requires an `org_id`; a shard has no org to
file under. The existing super-admin grant/revoke routes in `users.py` take the
same approach for the same reason.
"""
import logging
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.core.pagination import PaginatedResponse
from app.db.routing import (
    connection_budget,
    invalidate_shard_policy,
    is_control_shard,
    probe_replica,
    probe_shard_writer,
    replica_dsns_for_shard,
)
from app.models.org import Org
from app.models.shard import Shard
from app.models.user import User
from app.schemas.shard import (
    BudgetResponse,
    OrgPlacementResponse,
    ReplicaHealthResponse,
    ServerBudget,
    ShardResponse,
    ShardUpdate,
    WriterHealthResponse,
)

router = APIRouter()

log = logging.getLogger(__name__)


def _require_super_admin(user: User) -> None:
    """Fail closed. Matches the inline checks in users.py / orgs.py — there is
    no `require_super_admin` dependency in this codebase and adding one for a
    single module would leave two idioms for the same rule."""
    if not is_super_admin(user):
        raise ForbiddenError("Superadmin access required")


@router.get("/admin/shards", response_model=list[ShardResponse], tags=["admin"])
async def list_shards(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[ShardResponse]:
    """Every shard this deployment knows about, with live health.

    The id set is the UNION of the `shards` registry and the configured DSNs,
    not either one alone. Each side-only case is a real misconfiguration worth
    showing rather than hiding:

    * registered, no DSN — orgs may already be placed there and every record
      request for them raises `UnknownShardError`;
    * DSN, no row — `orgs.shard_id` is a foreign key, so nothing can ever be
      placed there until someone inserts the row.
    """
    _require_super_admin(current_user)

    rows = (await db.execute(select(Shard))).scalars().all()
    registry = {s.id: s for s in rows}
    configured = settings.shard_dsns

    counts: dict[str, tuple[int, int]] = {}
    for shard_id, total, moving in (await db.execute(text(
        "SELECT COALESCE(shard_id, :default_shard) AS sid, "
        "       count(*) AS n, "
        "       count(*) FILTER (WHERE data_plane_status = 'moving') AS n_moving "
        "FROM orgs GROUP BY 1"
    ), {"default_shard": settings.DEFAULT_SHARD_ID})).all():
        counts[str(shard_id)] = (int(total), int(moving))

    out: list[ShardResponse] = []
    for shard_id in sorted(set(registry) | set(configured)):
        row = registry.get(shard_id)
        org_count, moving_count = counts.get(shard_id, (0, 0))
        max_lag = row.max_replica_lag_seconds if row else None

        writer = await probe_shard_writer(shard_id)
        effective_lag = (
            max_lag if max_lag is not None else settings.REPLICA_MAX_LAG_SECONDS
        )
        replicas: list[ReplicaHealthResponse] = []
        for index in range(len(replica_dsns_for_shard(shard_id))):
            health = await probe_replica(shard_id, index)
            replicas.append(ReplicaHealthResponse(
                server=health.server,
                reachable=health.reachable,
                in_recovery=health.in_recovery,
                lag_seconds=health.lag_seconds,
                usable=health.is_usable(effective_lag),
                error=health.error,
            ))

        out.append(ShardResponse(
            id=shard_id,
            label=row.label if row else "",
            is_accepting_new_orgs=row.is_accepting_new_orgs if row else False,
            reads_from_replica=row.reads_from_replica if row else False,
            max_replica_lag_seconds=max_lag,
            effective_max_lag_seconds=effective_lag,
            org_count=org_count,
            moving_org_count=moving_count,
            is_registered=row is not None,
            is_configured=shard_id in configured,
            is_default=shard_id == settings.DEFAULT_SHARD_ID,
            is_control_db=is_control_shard(shard_id),
            writer=WriterHealthResponse(
                server=writer.server,
                reachable=writer.reachable,
                latency_ms=writer.latency_ms,
                server_version=writer.server_version,
                in_recovery=writer.in_recovery,
                error=writer.error,
            ),
            replicas=replicas,
        ))
    return out


@router.get("/admin/shards/budget", response_model=BudgetResponse, tags=["admin"])
async def get_connection_budget(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> BudgetResponse:
    """Peak connections per Postgres server, against the configured cap.

    Reuses the exact function `assert_connection_budget` checks at boot, so the
    screen and the boot check cannot disagree — a deployment showing green here
    is a deployment that will start.
    """
    _require_super_admin(current_user)
    cap = settings.DB_MAX_USER_CONNECTIONS
    return BudgetResponse(
        servers=[
            ServerBudget(server=server, peak_connections=n, over_cap=cap > 0 and n > cap)
            for server, n in sorted(connection_budget().items())
        ],
        max_user_connections=cap,
        backend_max_replicas=settings.BACKEND_MAX_REPLICAS,
    )


@router.patch("/admin/shards/{shard_id}", response_model=ShardResponse, tags=["admin"])
async def update_shard(
    shard_id: str,
    data: ShardUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ShardResponse:
    """Edit a shard's operator switches.

    Two refusals, both for changes that would look like they worked:

    * `reads_from_replica` on a shard with no replica DSN. The switch would
      have no effect and the screen would show reads being served from a
      standby that does not exist.
    * clearing `is_accepting_new_orgs` on the last shard that accepts orgs.
      `pick_shard_for_new_org` falls back to `DEFAULT_SHARD_ID` when nothing
      qualifies, so the next org would be placed on a shard the operator just
      tried to close — silently, and possibly the one they were draining.
    """
    _require_super_admin(current_user)

    shard = (
        await db.execute(select(Shard).where(Shard.id == shard_id))
    ).scalar_one_or_none()
    if shard is None:
        raise NotFoundError(f"Shard {shard_id!r} is not registered")

    if data.reads_from_replica and not replica_dsns_for_shard(shard_id):
        raise ValidationError(
            f"Shard {shard_id!r} has no replica configured. Add it to "
            f"DB_SHARD_REPLICA_DSNS as `{shard_id}=<dsn>` and redeploy first — "
            f"DSNs are a secret, not a database row."
        )

    if data.is_accepting_new_orgs is False and shard.is_accepting_new_orgs:
        others = (await db.execute(text(
            "SELECT count(*) FROM shards WHERE is_accepting_new_orgs AND id <> :id"
        ), {"id": shard_id})).scalar_one()
        if not others:
            raise ValidationError(
                f"Shard {shard_id!r} is the last one accepting new orgs. Closing it "
                f"would not stop org creation — placement falls back to "
                f"{settings.DEFAULT_SHARD_ID!r}. Open another shard first."
            )

    before = {
        "label": shard.label,
        "is_accepting_new_orgs": shard.is_accepting_new_orgs,
        "reads_from_replica": shard.reads_from_replica,
        "max_replica_lag_seconds": shard.max_replica_lag_seconds,
    }
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(shard, field, value)
    await db.flush()

    # Only clears this backend replica's cache; the others converge within
    # SHARD_MAP_TTL_SECONDS. Doing it here is what makes the screen's own
    # refetch show the new value rather than the one it just replaced.
    invalidate_shard_policy(shard_id)
    log.info(
        "admin: shard %s updated by %s — %s -> %s",
        shard_id, current_user.email, before,
        {k: getattr(shard, k) for k in before},
    )

    # Re-list rather than hand-build the response: health, counts and the
    # effective lag threshold all have to come from the same place the list
    # endpoint gets them, or the row the UI swaps in would differ from the row
    # its next refetch brings back.
    updated = await list_shards(db=db, current_user=current_user)
    return next(s for s in updated if s.id == shard_id)


@router.get(
    "/admin/orgs/placement",
    response_model=PaginatedResponse[OrgPlacementResponse],
    tags=["admin"],
)
async def list_org_placement(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    shard_id: Optional[str] = Query(None, description="Only orgs on this shard"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[OrgPlacementResponse]:
    """Which shard every org sits on, and whether it is quiesced for a move.

    `OrgResponse` has carried `shard_id` and `data_plane_status` since the shard
    registry landed; this is the cross-org roll-up, which `GET /orgs` cannot be
    because it is scoped to the caller's memberships.

    A NULL `shard_id` is reported as NULL, not as the default shard it would
    resolve to. "Unplaced" and "placed on shard0" are the same thing to the
    router and different things to an operator deciding what still needs
    moving.
    """
    _require_super_admin(current_user)

    stmt = select(Org)
    if shard_id is not None:
        stmt = stmt.where(
            Org.shard_id == shard_id
            # An unplaced org resolves to the default shard, so filtering for
            # the default shard has to include them or the counts on this page
            # will not match the counts on the shard list.
            if shard_id != settings.DEFAULT_SHARD_ID
            else (Org.shard_id == shard_id) | (Org.shard_id.is_(None))
        )

    total = (await db.execute(
        select(text("count(*)")).select_from(stmt.subquery())
    )).scalar_one()
    orgs = (await db.execute(
        stmt.order_by(Org.name).offset(offset).limit(limit)
    )).scalars().all()

    return PaginatedResponse(
        items=[OrgPlacementResponse.model_validate(o) for o in orgs],
        total=int(total),
        offset=offset,
        limit=limit,
    )
