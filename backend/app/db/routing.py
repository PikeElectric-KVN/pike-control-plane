"""Org → shard routing for the data plane.

An org's *record* data (physical tables, attachments, audit events, …) lives on
a **shard**: a Postgres server holding many orgs, each still in its own
`org_{slug}_{shortid}` schema. Its *configuration* (identity, tenancy, RBAC,
tables/fields/workflows) stays in the control database.

Why the routing unit is a shard and not an org
----------------------------------------------
A connection pool is per DATABASE. One database per org would cost
`orgs x pool x replicas` connections and exhaust a `D2s_v3`'s 844-connection
cap at roughly 50 orgs — long before its CPU. One engine per shard costs
`servers x pool x replicas`, independent of org count. An org that outgrows its
neighbours still gets a database to itself: point `orgs.shard_id` at a shard
nothing else is on. That is a row update, not a code change.

Where the DSNs come from
------------------------
`settings.DB_SHARD_DSNS` (a container-app secret), never the `shards` table.
The hot path must not touch Key Vault, and a leaked `shards` row must not leak
credentials. The table carries only descriptive metadata: label, and whether
the shard still accepts new orgs.

Read replicas
-------------
A shard may also have hot standbys (`DB_SHARD_REPLICA_DSNS`) serving reads that
tolerate replication lag. Routing to one requires three independent opt-ins —
a configured DSN, the shard's `reads_from_replica` policy row, and the handler
declaring `Depends(prefer_replica)` — and falls back to the writer on every
uncertainty, including a standby that is lagging, unreachable, or turns out to
be a primary. A replica session is held under its own key on the control
session so `commit_data_sessions` cannot reach it.

Default deployment
------------------
With `DB_SHARD_DSNS` unset, `DEFAULT_SHARD_ID` maps to `DATABASE_URL` and
`engine_for_shard` hands back the control engine itself — one database, one
pool, behaviour identical to before this module existed. With
`DB_SHARD_REPLICA_DSNS` also unset, no replica engine is ever built and no
probe ever runs.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import settings
from app.db.session import engine as control_engine, make_engine

log = logging.getLogger(__name__)


def _control_sessionmaker() -> async_sessionmaker[AsyncSession]:
    """Read `AsyncSessionLocal` off the module, never off a from-import.

    The qa conftest rebinds `app.db.session.AsyncSessionLocal` to a NullPool
    factory after this module is imported; a name bound at import time would
    keep the pooled original and hand tests connections on the wrong engine.
    """
    from app.db import session as _session

    return _session.AsyncSessionLocal

# Key under which a request's resolved org→shard answers live in `Session.info`,
# following the same request-scope convention as PermissionService._memo.
_SHARD_MEMO_KEY = "_shard_memo"

# shard_id -> engine / sessionmaker. Built lazily, then held for the process's
# life: an engine is a pool, and rebuilding one mid-flight would strand
# checked-out connections.
#
# Deliberately uncapped and never evicted, because it cannot grow on its own:
# `engine_for_shard` builds only for ids present in `settings.shard_dsns` and
# raises `UnknownShardError` for anything else, so the ceiling is the DSN string
# the deployment was configured with. `assert_connection_budget` measures that
# same configuration at boot and refuses to start if it over-commits any server
# — which is the cap, enforced before a single connection is opened rather than
# by evicting pools under the load that needed them.
_engines: dict[str, AsyncEngine] = {}
_sessionmakers: dict[str, async_sessionmaker[AsyncSession]] = {}
# Engines are created from inside async request handlers on multiple event
# loops in tests; a plain lock is enough because creation is non-blocking
# (asyncpg connects lazily on first checkout, not in create_async_engine).
_engine_lock = threading.Lock()

# org_id -> (shard_id, data_plane_status, expires_at). An org's shard changes
# only during a move, and a move quiesces the org first, so a short TTL is ample.
#
# The quiesce flag is cached in the SAME entry, and on purpose. It means a
# replica notices a move starting no faster than it notices the move finishing —
# both bounded by `SHARD_MAP_TTL_SECONDS` — so the mover must wait out one full
# TTL after setting `moving` before it copies anything. That wait is the drain,
# and paying for it buys the property that matters more: resolving an org costs
# zero queries in the steady state, move or no move.
_org_shard_cache: dict[str, tuple[str, str, float]] = {}
_org_shard_lock = threading.Lock()

# Lets the move tooling read and write an org's data plane while it is quiesced —
# the verification pass has to count rows on both shards, which is exactly what
# the flag forbids everyone else from doing. A ContextVar rather than a keyword
# argument so it does not have to be threaded through `data_db`, `data_db_for_app`
# and every other helper; it follows the async call stack on its own.
_quiesce_bypass: ContextVar[bool] = ContextVar("routing_quiesce_bypass", default=False)

# Set for the duration of a request whose handler declared `Depends(prefer_replica)`.
# A ContextVar for the same reason `_quiesce_bypass` is one: it has to reach
# `data_db` without being threaded through `data_db_for_app`, `data_db_for_table`
# and every service that calls them.
_prefer_replica: ContextVar[bool] = ContextVar("routing_prefer_replica", default=False)


@contextmanager
def allow_moving_orgs() -> Iterator[None]:
    """Suspend the quiesce check for this task. For move tooling only.

    Application code must never use this: the check is what stops a write from
    landing on a shard the mover has already finished copying, where it would be
    silently lost at the flip.
    """
    token = _quiesce_bypass.set(True)
    try:
        yield
    finally:
        _quiesce_bypass.reset(token)


async def prefer_replica() -> AsyncIterator[None]:
    """FastAPI dependency: route this request's data-plane READS to a standby.

    Declare it on a handler that issues no data-plane write and tolerates
    replication lag:

        @router.get("/audit/events", dependencies=[Depends(prefer_replica)])

    It is a request for routing, not a guarantee of it. The read still goes to
    the writer unless the shard's `reads_from_replica` policy is on and a
    standby is reachable, in recovery and inside the lag threshold.

    A handler that writes must NOT declare it. Replica sessions are held in
    their own bucket that `commit_data_sessions` never sees, so a write routed
    here would be rolled back at the end of the request — silently, since the
    standby would have rejected it anyway.
    """
    token = _prefer_replica.set(True)
    try:
        yield
    finally:
        _prefer_replica.reset(token)


class UnknownShardError(RuntimeError):
    """An org points at a shard with no DSN configured.

    Raised rather than silently falling back to the default shard: a fallback
    would send the org's writes to a database that does not hold its data, and
    the failure would surface later as missing rows instead of a failed request.
    """


# ── Engines ───────────────────────────────────────────────────────────────────

def _server_key(dsn: str) -> str:
    """`host:port` — the granularity Postgres enforces max_connections at."""
    url = make_url(dsn)
    return f"{url.host or 'localhost'}:{url.port or 5432}"


def _is_control_dsn(dsn: str) -> bool:
    """True if `dsn` addresses the same database the control engine holds.

    Compared on host/port/database rather than string equality so a DSN that
    differs only in query string or password still shares the control pool.
    """
    a, b = make_url(dsn), make_url(settings.DATABASE_URL)
    return (a.host, a.port, a.database) == (b.host, b.port, b.database)


def is_control_shard(shard_id: str) -> bool:
    """True if this shard is the control database itself.

    That is the default single-database deployment: `DEFAULT_SHARD_ID` maps to
    `DATABASE_URL`. Such a shard shares the control engine, and its Tier A
    tables are owned by the *control* Alembic history — so the data-plane
    baseline must be skipped there until Phase 5 hands those tables over.
    """
    dsn = settings.shard_dsns.get(shard_id)
    return dsn is not None and _is_control_dsn(dsn)


def engine_for_shard(shard_id: str) -> AsyncEngine:
    """The engine for `shard_id`, built on first use and cached thereafter.

    Built through `make_engine`, so a shard gets the identical DDL-at-runtime
    safety settings the control engine has (`statement_cache_size=0`,
    `prepared_statement_cache_size=0`, `plan_cache_mode=force_custom_plan`,
    `pool_pre_ping`). Those are not tuning knobs and they are not optional
    here: a shard is *precisely* where tables whose columns change mid-request
    live.

    Shards get a smaller pool than the control DB — the control DB serves every
    metadata and RBAC read for every request, a shard serves only the orgs
    placed on it.
    """
    existing = _engines.get(shard_id)
    if existing is not None:
        return existing

    dsn = settings.shard_dsns.get(shard_id)
    if dsn is None:
        raise UnknownShardError(
            f"No DSN configured for shard {shard_id!r}. Known shards: "
            f"{sorted(settings.shard_dsns)}. Set DB_SHARD_DSNS, or correct the "
            f"orgs.shard_id value pointing at it."
        )

    with _engine_lock:
        # Re-check: another thread may have built it while we waited.
        existing = _engines.get(shard_id)
        if existing is not None:
            return existing
        if _is_control_dsn(dsn):
            # Single-database deployment. Sharing the control engine keeps the
            # connection cost of "sharding turned on, nothing moved" at zero.
            built = control_engine
        else:
            built = make_engine(
                dsn,
                pool_size=settings.DB_SHARD_POOL_SIZE,
                max_overflow=settings.DB_SHARD_MAX_OVERFLOW,
            )
            log.info("routing: built engine for shard %s (%s)", shard_id, _server_key(dsn))
        _engines[shard_id] = built
        return built


def sessionmaker_for_shard(shard_id: str) -> async_sessionmaker[AsyncSession]:
    """One sessionmaker per shard, matching `get_db`'s session configuration."""
    eng = engine_for_shard(shard_id)
    if eng is control_engine:
        # Same database, same session semantics — reuse rather than create a
        # second sessionmaker with identical settings. Resolved fresh each call
        # and deliberately not cached: see `_control_sessionmaker`.
        return _control_sessionmaker()
    existing = _sessionmakers.get(shard_id)
    if existing is not None:
        return existing
    maker = async_sessionmaker(
        bind=eng,
        class_=AsyncSession,
        expire_on_commit=False,
        autocommit=False,
        autoflush=False,
    )
    _sessionmakers[shard_id] = maker
    return maker


# ── Read replicas ─────────────────────────────────────────────────────────────
#
# A shard's hot standbys, for reads that tolerate replication lag. Three things
# have to be true before one is used, and each is a separate opt-in:
#
#   1. a DSN exists for the shard in `DB_SHARD_REPLICA_DSNS`,
#   2. the shard's `reads_from_replica` policy row is on,
#   3. the handler declared `Depends(prefer_replica)`.
#
# Any of them false means the writer serves the read, which is what the whole
# deployment does today. That is also the failure mode when a replica is
# unreachable, is not actually a standby, or has fallen behind: fall back, do
# not fail, and never serve data from a shard we cannot vouch for.

# shard_id -> engines, in DB_SHARD_REPLICA_DSNS order. Same lifetime and same
# lock as `_engines`; a replica engine is a pool too.
_replica_engines: dict[str, list[AsyncEngine]] = {}
_replica_sessionmakers: dict[str, list[async_sessionmaker[AsyncSession]]] = {}
# shard_id -> next replica index, for round-robin across a shard's standbys.
# Plain int under `_engine_lock`; contention here is a dict lookup, and getting
# an exactly-even split matters far less than not holding a lock on the hot path.
_replica_cursor: dict[str, int] = {}


class ReplicaHealth:
    """A point-in-time reading of one standby, cached for REPLICA_HEALTH_TTL_SECONDS.

    `usable` is deliberately not stored: it depends on the *shard's* lag
    threshold, and the same physical standby can back more than one shard id.
    Ask `is_usable(max_lag)` instead.
    """

    __slots__ = ("server", "reachable", "in_recovery", "lag_seconds", "error", "checked_at")

    def __init__(
        self,
        server: str,
        *,
        reachable: bool,
        in_recovery: bool = False,
        lag_seconds: float | None = None,
        error: str | None = None,
    ) -> None:
        self.server = server
        self.reachable = reachable
        self.in_recovery = in_recovery
        # None means "this standby has replayed everything it has been sent" —
        # pg_last_xact_replay_timestamp() is NULL on an idle replica. Treated as
        # zero lag below, NOT as unknown: refusing an idle standby would route
        # every read on a quiet system to the writer.
        self.lag_seconds = lag_seconds
        self.error = error
        self.checked_at = time.monotonic()

    def is_usable(self, max_lag_seconds: int) -> bool:
        if not self.reachable:
            return False
        # A primary answers every read correctly, so this is not about
        # correctness of the rows — it is about not silently sending read
        # traffic to the machine we were trying to take load off, and about
        # catching a DSN typo that points "the replica" at the writer.
        if not self.in_recovery:
            return False
        return (self.lag_seconds or 0.0) <= max_lag_seconds


# `_server_key(dsn)` -> last reading. Keyed by server rather than by shard so
# one standby backing several shard ids is probed once.
_replica_health: dict[str, ReplicaHealth] = {}
_replica_health_lock = threading.Lock()

_REPLICA_PROBE_SQL = text(
    "SELECT pg_is_in_recovery(), "
    "EXTRACT(EPOCH FROM (now() - pg_last_xact_replay_timestamp()))"
)


def replica_dsns_for_shard(shard_id: str) -> list[str]:
    """Configured standby DSNs for `shard_id`. Empty when it has none."""
    return settings.shard_replica_dsns.get(shard_id, [])


def engines_for_shard_replicas(shard_id: str) -> list[AsyncEngine]:
    """Engines for `shard_id`'s standbys, built on first use and cached.

    Built through the same `make_engine` as the writer, because the settings
    that make a DDL-at-runtime table safe to query (`statement_cache_size=0`,
    `plan_cache_mode=force_custom_plan`, `pool_pre_ping`) are no less necessary
    on a copy of that table.

    The one difference from a writer engine is `default_transaction_read_only`.
    A real standby rejects writes on its own, so this changes nothing when the
    DSN is correct — it is here for when it is not. A replica DSN accidentally
    pointing at a primary would otherwise accept writes from a session this
    module never commits, turning a configuration error into lost data instead
    of an error message.
    """
    existing = _replica_engines.get(shard_id)
    if existing is not None:
        return existing

    dsns = replica_dsns_for_shard(shard_id)
    if not dsns:
        return []

    with _engine_lock:
        existing = _replica_engines.get(shard_id)
        if existing is not None:
            return existing
        built: list[AsyncEngine] = []
        for dsn in dsns:
            built.append(
                make_engine(
                    dsn,
                    pool_size=settings.DB_REPLICA_POOL_SIZE,
                    max_overflow=settings.DB_REPLICA_MAX_OVERFLOW,
                    server_settings={"default_transaction_read_only": "on"},
                )
            )
            log.info(
                "routing: built replica engine for shard %s (%s)", shard_id, _server_key(dsn)
            )
        _replica_engines[shard_id] = built
        _replica_sessionmakers[shard_id] = [
            async_sessionmaker(
                bind=eng,
                class_=AsyncSession,
                expire_on_commit=False,
                autocommit=False,
                autoflush=False,
            )
            for eng in built
        ]
        return built


async def probe_replica(shard_id: str, index: int) -> ReplicaHealth:
    """Health of one standby, from cache when the reading is fresh enough.

    Never raises. An unreachable standby is a `ReplicaHealth` with
    `reachable=False` and the driver's message, because every caller's correct
    response to a failed probe is the same one: use the writer.
    """
    dsns = replica_dsns_for_shard(shard_id)
    if index >= len(dsns):
        return ReplicaHealth("unknown", reachable=False, error="no such replica")
    server = _server_key(dsns[index])

    cached = _replica_health.get(server)
    if cached is not None and (
        time.monotonic() - cached.checked_at < settings.REPLICA_HEALTH_TTL_SECONDS
    ):
        return cached

    engines = engines_for_shard_replicas(shard_id)
    try:
        async with engines[index].connect() as conn:
            row = (await conn.execute(_REPLICA_PROBE_SQL)).first()
        health = ReplicaHealth(
            server,
            reachable=True,
            in_recovery=bool(row[0]) if row else False,
            lag_seconds=float(row[1]) if row and row[1] is not None else None,
        )
        if not health.in_recovery:
            # Loud, because it means reads believed to be offloaded are landing
            # on a primary — and if it is THIS shard's primary, the "replica"
            # is doubling the writer's load rather than relieving it.
            log.warning(
                "routing: replica %s for shard %s is not in recovery — "
                "it is a primary, not a standby; reads will use the writer",
                server, shard_id,
            )
    except Exception as exc:  # noqa: BLE001 — a failed probe must not fail a request
        health = ReplicaHealth(server, reachable=False, error=str(exc))
        # Once per TTL window, not once per request: the cache entry written
        # below is what rate-limits this.
        log.warning("routing: replica probe failed for %s (shard %s): %s", server, shard_id, exc)

    with _replica_health_lock:
        _replica_health[server] = health
    return health


class WriterHealth:
    """A point-in-time reading of a shard's writer. For the admin API only.

    Nothing on the request path consults this — a writer that is down fails the
    request that needed it, which is the correct behaviour and needs no probe.
    It exists so an operator can tell "shard2 is unreachable" from "shard2 has
    no orgs on it yet" without opening psql.
    """

    __slots__ = (
        "server", "reachable", "latency_ms", "server_version",
        "in_recovery", "error", "checked_at",
    )

    def __init__(
        self,
        server: str,
        *,
        reachable: bool,
        latency_ms: float | None = None,
        server_version: str | None = None,
        in_recovery: bool = False,
        error: str | None = None,
    ) -> None:
        self.server = server
        self.reachable = reachable
        self.latency_ms = latency_ms
        self.server_version = server_version
        # True here means a failover left the writer as a standby: every write
        # to this shard is failing. Reported rather than acted on — recovering
        # from it is an operator decision, not a routing one.
        self.in_recovery = in_recovery
        self.error = error
        self.checked_at = time.monotonic()


_writer_health: dict[str, WriterHealth] = {}

_WRITER_PROBE_SQL = text("SELECT pg_is_in_recovery(), version()")


async def probe_shard_writer(shard_id: str) -> WriterHealth:
    """Health of `shard_id`'s writer, cached for REPLICA_HEALTH_TTL_SECONDS.

    Never raises: an unconfigured or unreachable shard is a reading with
    `reachable=False` and the reason, which is exactly what the admin screen
    needs to show.
    """
    dsn = settings.shard_dsns.get(shard_id)
    if dsn is None:
        return WriterHealth(
            "unconfigured",
            reachable=False,
            error=(
                f"No DSN for shard {shard_id!r} in DB_SHARD_DSNS. Any org placed "
                f"here fails with UnknownShardError on its first record request."
            ),
        )
    server = _server_key(dsn)

    cached = _writer_health.get(server)
    if cached is not None and (
        time.monotonic() - cached.checked_at < settings.REPLICA_HEALTH_TTL_SECONDS
    ):
        return cached

    started = time.monotonic()
    try:
        async with engine_for_shard(shard_id).connect() as conn:
            row = (await conn.execute(_WRITER_PROBE_SQL)).first()
        health = WriterHealth(
            server,
            reachable=True,
            latency_ms=round((time.monotonic() - started) * 1000, 1),
            # "PostgreSQL 16.3 on x86_64…" — the first two words are the part
            # an operator wants; the rest is build noise.
            server_version=" ".join(str(row[1]).split()[:2]) if row and row[1] else None,
            in_recovery=bool(row[0]) if row else False,
        )
    except Exception as exc:  # noqa: BLE001 — a probe must not fail the admin page
        health = WriterHealth(server, reachable=False, error=str(exc))

    with _replica_health_lock:
        _writer_health[server] = health
    return health


async def _pick_replica_sessionmaker(
    shard_id: str, max_lag_seconds: int
) -> async_sessionmaker[AsyncSession] | None:
    """A sessionmaker for a healthy standby of `shard_id`, or None.

    None is not an error — it is the answer for "no replica configured", "every
    replica is lagging" and "the probe failed" alike, and the caller's response
    to all three is to use the writer.
    """
    engines = engines_for_shard_replicas(shard_id)
    if not engines:
        return None

    # Round-robin start point, so a two-replica shard does not send everything
    # to the first one.
    with _engine_lock:
        start = _replica_cursor.get(shard_id, 0)
        _replica_cursor[shard_id] = (start + 1) % len(engines)

    for offset in range(len(engines)):
        index = (start + offset) % len(engines)
        health = await probe_replica(shard_id, index)
        if health.is_usable(max_lag_seconds):
            return _replica_sessionmakers[shard_id][index]
    return None


async def dispose_engines() -> None:
    """Close every shard and replica pool. For shutdown, and for tests between
    event loops.

    The control engine is never disposed here — it is owned by
    `app.db.session` and disposed with the rest of the control plane.
    """
    with _engine_lock:
        targets = [(sid, e) for sid, e in _engines.items() if e is not control_engine]
        targets += [
            (f"{sid} (replica)", e) for sid, es in _replica_engines.items() for e in es
        ]
        _engines.clear()
        _sessionmakers.clear()
        _replica_engines.clear()
        _replica_sessionmakers.clear()
        _replica_cursor.clear()
    # Health readings belong to pools that no longer exist; keeping them would
    # let a disposed engine's last "healthy" answer route the first read after
    # a rebuild.
    with _replica_health_lock:
        _replica_health.clear()
        _writer_health.clear()
    for shard_id, eng in targets:
        try:
            await eng.dispose()
        except Exception:  # noqa: BLE001 — shutdown must not raise
            log.warning("routing: failed to dispose engine for shard %s", shard_id, exc_info=True)


# ── org → shard ───────────────────────────────────────────────────────────────

async def shard_for_org(db: AsyncSession, org_id: str) -> str:
    """The shard holding `org_id`'s data. `db` must be a CONTROL session.

    Answers are pinned twice:

    * On `db.info` for the life of the request. Without this, a process-cache
      entry expiring mid-request could hand the first half of a write to one
      shard and the second half to another — the one failure mode that splits
      a single logical write across two databases.
    * In a process-wide TTL cache, so the common case costs no query at all.
      `SHARD_MAP_TTL_SECONDS` is the upper bound on how long a stale mapping
      can outlive a move; a move quiesces the org for longer than that.

    An org with no `shard_id` resolves to `DEFAULT_SHARD_ID`, which is how
    every org reads before the Phase 1 backfill and how a newly created org
    reads until it is placed.

    Raises `OrgMovingError` (503) if the org is quiesced for a move. This is the
    enforcement point for the whole quiesce, chosen because it is the one
    function every data-plane access already passes through: routes, services,
    the queue worker and the scheduler are all covered without knowing a move
    can happen. Control-plane reads never call it, so an org under migration
    stays visible and administrable.

    The request memo is checked BEFORE the flag. A request that has already
    routed this org once keeps going: it is in flight, the mover's drain wait
    exists precisely to let it finish, and failing it halfway is strictly worse
    than letting it complete.
    """
    memo: dict[str, str] = db.info.setdefault(_SHARD_MEMO_KEY, {})
    pinned = memo.get(org_id)
    if pinned is not None:
        return pinned

    now = time.monotonic()
    with _org_shard_lock:
        cached = _org_shard_cache.get(org_id)
    if cached is not None and cached[2] > now:
        shard_id, status = cached[0], cached[1]
    else:
        row = (await db.execute(
            text("SELECT shard_id, data_plane_status FROM orgs WHERE id = :id"),
            {"id": org_id},
        )).first()
        if row is None:
            # Not a routing problem — the caller is asking about an org that
            # does not exist. Say so here rather than routing the request
            # somewhere.
            raise UnknownShardError(f"No org {org_id!r}; cannot resolve a shard for it")
        shard_id = row[0] or settings.DEFAULT_SHARD_ID
        status = row[1] or "active"
        with _org_shard_lock:
            _org_shard_cache[org_id] = (
                shard_id, status, now + settings.SHARD_MAP_TTL_SECONDS
            )

    if status == "moving" and not _quiesce_bypass.get():
        from app.core.errors import OrgMovingError

        # Not memoized: the org must stay rejected for the rest of this request
        # too, and caching the shard would let a later call in the same request
        # slip through against the shard being copied away from.
        raise OrgMovingError(org_id, retry_after=settings.SHARD_MAP_TTL_SECONDS)

    memo[org_id] = shard_id
    return shard_id


def invalidate_org_shard(org_id: str | None = None) -> None:
    """Drop cached org→shard mappings. Call after writing `orgs.shard_id`.

    Only clears the process cache of the replica that runs it; other replicas
    converge within `SHARD_MAP_TTL_SECONDS`. That is why a move quiesces the
    org rather than relying on prompt invalidation.
    """
    with _org_shard_lock:
        if org_id is None:
            _org_shard_cache.clear()
        else:
            _org_shard_cache.pop(org_id, None)


# ── shard policy ──────────────────────────────────────────────────────────────

class ShardPolicy:
    """The operator switches on a `shards` row, cached in-process.

    Read on the request path, so it is cached on the same terms as the org→shard
    map and for the same reason: resolving where a read goes must cost zero
    queries in the steady state. A shard with no row gets the conservative
    default — no replica reads — rather than an error, because a missing row is
    a registry that has not been curated, not a reason to fail a request.
    """

    __slots__ = ("shard_id", "reads_from_replica", "max_lag_seconds", "expires_at")

    def __init__(
        self,
        shard_id: str,
        *,
        reads_from_replica: bool,
        max_lag_seconds: int,
        expires_at: float,
    ) -> None:
        self.shard_id = shard_id
        self.reads_from_replica = reads_from_replica
        self.max_lag_seconds = max_lag_seconds
        self.expires_at = expires_at


_shard_policy_cache: dict[str, ShardPolicy] = {}
_shard_policy_lock = threading.Lock()


async def shard_policy(db: AsyncSession, shard_id: str) -> ShardPolicy:
    """`shard_id`'s replica policy. `db` must be a CONTROL session.

    Shares `SHARD_MAP_TTL_SECONDS` with the org→shard map deliberately: both
    are operator-set values that converge across backend replicas rather than
    propagating instantly, and giving them one number to reason about is worth
    more than tuning them apart.
    """
    now = time.monotonic()
    with _shard_policy_lock:
        cached = _shard_policy_cache.get(shard_id)
    if cached is not None and cached.expires_at > now:
        return cached

    row = (await db.execute(
        text(
            "SELECT reads_from_replica, max_replica_lag_seconds "
            "FROM shards WHERE id = :id"
        ),
        {"id": shard_id},
    )).first()
    policy = ShardPolicy(
        shard_id,
        reads_from_replica=bool(row[0]) if row else False,
        # NULL inherits the deployment default; 0 does not — see migration 198.
        max_lag_seconds=(
            row[1] if row and row[1] is not None else settings.REPLICA_MAX_LAG_SECONDS
        ),
        expires_at=now + settings.SHARD_MAP_TTL_SECONDS,
    )
    with _shard_policy_lock:
        _shard_policy_cache[shard_id] = policy
    return policy


def invalidate_shard_policy(shard_id: str | None = None) -> None:
    """Drop cached shard policies. Call after writing a `shards` row.

    Like `invalidate_org_shard`, this clears only the process that runs it —
    the replica serving the admin PATCH. Others converge within
    `SHARD_MAP_TTL_SECONDS`, which is acceptable here in a way it would not be
    for placement: the worst outcome of a stale policy is that a read goes to
    the writer, or to a healthy standby, for up to one more TTL.
    """
    with _shard_policy_lock:
        if shard_id is None:
            _shard_policy_cache.clear()
        else:
            _shard_policy_cache.pop(shard_id, None)


async def pick_shard_for_new_org(db: AsyncSession) -> str:
    """Choose a shard to place a newly created org on. `db` is a CONTROL session.

    Least-loaded among the shards that are both registered as accepting new
    orgs *and* actually configured with a DSN in this deployment — a row
    without a DSN is a shard this process cannot reach, and placing an org
    there would break it on creation.

    Falls back to `DEFAULT_SHARD_ID` when nothing qualifies, which is the
    single-database case and the case where the registry has not been curated.
    """
    configured = set(settings.shard_dsns)
    rows = (await db.execute(text(
        "SELECT s.id, count(o.id) AS n "
        "FROM shards s LEFT JOIN orgs o ON o.shard_id = s.id "
        "WHERE s.is_accepting_new_orgs "
        "GROUP BY s.id ORDER BY n ASC, s.id ASC"
    ))).all()
    for shard_id, _count in rows:
        if shard_id in configured:
            return shard_id
    return settings.DEFAULT_SHARD_ID


# ── Request-scoped data sessions ──────────────────────────────────────────────
#
# One data session per SHARD per request, hung off the control session's
# `info` — the same request-scope trick as PermissionService._memo. Per shard
# and not per org so that two orgs sharing a shard also share one transaction,
# which is what makes a multi-org request a single commit instead of N.
#
# These are NOT committed where they are used. `get_db` commits them, before
# the control session, giving every write path the same ordering:
#
#     data plane commits  ->  control plane commits
#
# A crash between the two leaves an orphaned physical object or row whose
# metadata never appeared: invisible, harmless, reclaimable. The reverse order
# would leave metadata pointing at something that does not exist, which is a
# broken app. Config/DDL paths depend on exactly this.

_DATA_SESSIONS_KEY = "_data_sessions"

# Replica sessions live under their OWN key, and that separation is the safety
# property of the whole read-replica layer: `commit_data_sessions` iterates
# `_DATA_SESSIONS_KEY` only, so it is structurally incapable of committing a
# session opened against a standby. `rollback_data_sessions` and
# `close_data_sessions` iterate both.
_REPLICA_SESSIONS_KEY = "_replica_sessions"


async def data_db(control_db: AsyncSession, org_id: str) -> AsyncSession:
    """The session to run `org_id`'s RECORD-plane statements on.

    `control_db` is the request's control session. The returned session is
    reused for the rest of the request and must not be committed by the caller.

    In a single-database deployment this returns `control_db` itself. That is
    not an optimisation — it is what keeps routing a genuine no-op until an org
    moves: one connection, one transaction, identical behaviour and identical
    locking to before this module existed. Opening a second session against the
    same database would double the per-request connection cost and let a
    request block on locks it holds itself.

    Under `Depends(prefer_replica)` this may return a session on one of the
    shard's standbys instead — see `_read_session_for_shard`. Every other
    data-plane accessor in this module funnels through here, so the audit
    routes get replica routing without naming it and the multi-shard helpers
    (`data_dbs_for_orgs` and friends) inherit it too.
    """
    return await _read_session_for_shard(
        control_db, await shard_for_org(control_db, org_id)
    )


async def _read_session_for_shard(control_db: AsyncSession, shard_id: str) -> AsyncSession:
    """`_session_for_shard`, except reads may be answered by a standby.

    Falls through to the writer on every uncertainty — flag unset, policy off,
    no replica configured, probe failed, not in recovery, lag over the
    threshold. There is no path here that fails a request: the worst outcome of
    a sick replica is the behaviour this deployment had before replicas
    existed.
    """
    if not _prefer_replica.get():
        return _session_for_shard(control_db, shard_id)

    # Checked before the engines are built: a shard whose policy is off must
    # never pay for a pool it will not use.
    policy = await shard_policy(control_db, shard_id)
    if not policy.reads_from_replica:
        return _session_for_shard(control_db, shard_id)

    sessions: dict[str, AsyncSession] = control_db.info.setdefault(_REPLICA_SESSIONS_KEY, {})
    existing = sessions.get(shard_id)
    if existing is not None:
        return existing

    maker = await _pick_replica_sessionmaker(shard_id, policy.max_lag_seconds)
    if maker is None:
        return _session_for_shard(control_db, shard_id)

    # Memoized like the writer session, so a request that reads the same shard
    # twice sees one consistent snapshot rather than two standbys at different
    # points in the WAL.
    session = maker()
    sessions[shard_id] = session
    return session


def _session_for_shard(control_db: AsyncSession, shard_id: str) -> AsyncSession:
    """The one WRITER data session for `shard_id`, memoized on the control session."""
    if is_control_shard(shard_id):
        return control_db

    sessions: dict[str, AsyncSession] = control_db.info.setdefault(_DATA_SESSIONS_KEY, {})
    existing = sessions.get(shard_id)
    if existing is not None:
        return existing
    session = sessionmaker_for_shard(shard_id)()
    sessions[shard_id] = session
    return session


# app/table → org resolution. Both are immutable for the life of a row — an app
# never changes org, and a table never leaves the org whose schema holds it — so
# a request-scoped memo is enough and never goes stale. It is NOT promoted to a
# process cache: the key space is every app and table in the deployment, which is
# unbounded, whereas `org_id → shard_id` is bounded by org count.
_ORG_OF_KEY = "_org_of_memo"

# The lookup per kind. `workflow` goes through `apps` because `workflows` has no
# `org_id` of its own; both it and `apps` are control-plane, so this is still a
# single statement on the control session and not a cross-plane join.
_ORG_OF_SQL = {
    "app": "SELECT org_id FROM apps WHERE id = :id",
    "table": "SELECT org_id FROM tables WHERE id = :id",
    "workflow": (
        "SELECT a.org_id FROM workflows w JOIN apps a ON a.id = w.app_id WHERE w.id = :id"
    ),
}


async def _org_of(control_db: AsyncSession, kind: str, row_id: str) -> str:
    memo: dict[tuple[str, str], str] = control_db.info.setdefault(_ORG_OF_KEY, {})
    cached = memo.get((kind, row_id))
    if cached is not None:
        return cached
    row = (await control_db.execute(
        text(_ORG_OF_SQL[kind]), {"id": row_id}
    )).first()
    if row is None:
        raise UnknownShardError(f"No {kind} {row_id!r}; cannot resolve a shard for it")
    org_id = str(row[0])
    memo[(kind, row_id)] = org_id
    return org_id


async def data_db_for_app(control_db: AsyncSession, app_id: str) -> AsyncSession:
    """`data_db`, for callers that hold an `app_id` instead of an `org_id`."""
    return await data_db(control_db, await _org_of(control_db, "app", app_id))


async def data_db_for_table(control_db: AsyncSession, table_id: str) -> AsyncSession:
    """`data_db`, for callers that hold a `table_id` instead of an `org_id`."""
    return await data_db(control_db, await _org_of(control_db, "table", table_id))


async def data_db_for_workflow(control_db: AsyncSession, workflow_id: str) -> AsyncSession:
    """`data_db`, for the Tier B tables keyed by workflow.

    `workflow_runs`, `workflow_step_runs` and `workflow_approvals` are on the
    org's shard (migration d002) while `workflows` itself is configuration and
    stays here — so the engine needs this to find the run's home from the only
    id it always has.
    """
    return await data_db(control_db, await _org_of(control_db, "workflow", workflow_id))


async def engine_for_org(control_db: AsyncSession, org_id: str) -> AsyncEngine:
    """The ENGINE holding `org_id`'s data — for the `*_safe` DDL statics.

    Those run each statement on their own connection, outside the request's
    transaction, so a DDL failure cannot abort it. They therefore need an
    engine, not a session; this is the routed equivalent of importing
    `app.db.session.engine` directly.
    """
    return engine_for_shard(await shard_for_org(control_db, org_id))


async def engine_for_app(control_db: AsyncSession, app_id: str) -> AsyncEngine:
    """`engine_for_org`, for callers that hold an `app_id`."""
    return await engine_for_org(control_db, await _org_of(control_db, "app", app_id))


async def data_db_for_schema(control_db: AsyncSession, schema: str) -> AsyncSession:
    """`data_db`, keyed by an org's Postgres schema name (`orgs.db_schema`).

    The DDL layer identifies its targets by qualified object name, never by
    org id, so the schema prefix is the only routing key it has. A schema no
    org claims resolves to the control session: that is the legacy `public.*`
    and bootstrap case, and those objects genuinely do live there.
    """
    memo: dict[str, str | None] = control_db.info.setdefault("_schema_org_memo", {})
    if schema in memo:
        org_id = memo[schema]
    else:
        row = (await control_db.execute(
            text("SELECT id FROM orgs WHERE db_schema = :s"), {"s": schema}
        )).first()
        org_id = str(row[0]) if row else None
        memo[schema] = org_id
    if org_id is None:
        return control_db
    return await data_db(control_db, org_id)


async def data_dbs_for_orgs(
    control_db: AsyncSession, org_ids: Sequence[str]
) -> list[tuple[AsyncSession, list[str]]]:
    """Group `org_ids` by the shard holding them: `[(session, orgs_on_it), …]`.

    For the few queries that are legitimately scoped to a SET of orgs — audit
    listings across a user's memberships, admin rollups — where one statement
    can no longer see them all. The caller runs its query once per returned
    session, restricted to that session's org ids, and merges the results.

    Length is bounded by shard count, not org count, and is exactly 1 in a
    single-database deployment. Order is stable (first appearance in `org_ids`)
    so a caller that merges deterministically stays deterministic.
    """
    grouped: dict[str, list[str]] = {}
    for org_id in org_ids:
        grouped.setdefault(await shard_for_org(control_db, org_id), []).append(org_id)
    return [(await data_db(control_db, orgs[0]), orgs) for orgs in grouped.values()]


async def data_dbs_for_user(
    control_db: AsyncSession, user_id: str
) -> list[AsyncSession]:
    """Every shard holding data for an org this user belongs to.

    Users are control-plane and global; their notifications are data-plane and
    per shard. A user in orgs on two shards therefore has two notification
    tables, and a user-scoped read has to visit both. Returns one session per
    shard (deduplicated), which is one session in a single-database deployment.

    A user in no org gets an empty list — correct, since no shard can hold a
    notification addressed to them. Super admins are the exception: they hold
    *implicit* membership in every org and deliberately have no
    `org_memberships` row (`org_service.create_org` skips creating one), so
    reading literal rows alone would return [] and make their notification
    inbox — and any other user-scoped data-plane read — permanently empty while
    the rows themselves sit on a shard, written and unreachable.
    """
    if await _is_super_admin(control_db, user_id):
        return await data_dbs_all(control_db)

    rows = (await control_db.execute(
        text("SELECT org_id FROM org_memberships WHERE user_id = :u"), {"u": user_id}
    )).all()
    grouped = await data_dbs_for_orgs(control_db, [str(r[0]) for r in rows])
    return [session for session, _orgs in grouped]


async def _is_super_admin(control_db: AsyncSession, user_id: str) -> bool:
    """Mirror of `PermissionService._is_super_admin`, as raw SQL.

    Duplicated rather than imported: `PermissionService` pulls in the model and
    service layers, and this module sits underneath both. The OR with the
    `SUPER_ADMIN_EMAILS` env list matters — that list is never synced into
    `users.is_super_admin`, so the column alone misses env-listed admins.
    """
    row = (await control_db.execute(
        text("SELECT is_super_admin, email FROM users WHERE id = :u"), {"u": user_id}
    )).first()
    if row is None:
        return False
    if row[0]:
        return True
    allowed = settings.super_admin_email_set
    return bool(allowed) and (row[1] or "").lower() in allowed


async def data_dbs_all(control_db: AsyncSession) -> list[AsyncSession]:
    """One session per configured shard, deduplicated, control session included.

    For sweeps and for `data_db_holding` below. Bounded by shard count — the
    plan's own justification for the blob sweeper and the stuck-run cleanup
    iterating shards — and exactly one session in a single-database deployment.
    """
    out: list[AsyncSession] = []
    for shard_id in sorted(settings.shard_dsns):
        session = _session_for_shard(control_db, shard_id)
        if session not in out:
            out.append(session)
    return out


async def owns_workflow(
    control_db: AsyncSession, session: AsyncSession, workflow_id: str
) -> bool:
    """True if `session` is the shard that CURRENTLY owns `workflow_id`'s org.

    `session` must be one `data_dbs_all(control_db)` returned for this same
    `control_db`: the comparison is by identity, against the session memoized
    on that control session. A freshly made session on the right shard is still
    a different object and answers False.

    The filter for fan-out reads. `data_dbs_all` visits every configured shard,
    and for the length of a move's soak period two of them answer for the same
    org: the target, which is live, and the source, whose copy Phase 4 leaves in
    place so a rollback stays possible. Rows from the source are stale by
    definition — nothing has read or written them since the flip — so a listing
    that merges both shows every row twice, and a lookup that takes the first
    hit can land on the copy nobody reads.

    A workflow that no longer exists control-side is owned by no shard, so this
    is False rather than an error: its rows are already condemned and waiting
    for `DataPlaneSweeper`, and a listing must not fail because of them.
    """
    try:
        return (await data_db_for_workflow(control_db, workflow_id)) is session
    except UnknownShardError:
        return False


# The control-plane key each `data_db_holding` table is routed by. Membership is
# the permission to use that table here at all: a table with no entry cannot be
# placement-checked, and silently skipping the check is how the soak window
# becomes a data-loss window again.
_HOLDING_OWNER_COLUMN = {
    "workflow_runs": "workflow_id",
    "workflow_approvals": "workflow_id",
}


async def data_db_holding(
    control_db: AsyncSession, table: str, row_id: str
) -> AsyncSession | None:
    """The session for the shard that LIVES `table.row_id`, or None.

    The escape hatch for the handful of routes whose only key is the id of a
    data-plane row that has no control-plane parent to resolve it from — an
    approval id in a URL is the whole of the case. Every other caller should use
    `data_db_for_app` / `data_db_for_table` / `data_db_for_workflow`, which
    answer in one indexed lookup instead of up to one per shard.

    "Lives", not "holds": finding the row is only the first half. During a
    move's soak the source shard still holds a full copy of the org, and it
    sorts BEFORE the target for the ordinary `shard1` -> `shard2` move, so a
    first-hit search returns the stale copy by default rather than by accident.
    Deciding an approval against it would write the decision to a shard nothing
    reads, leave the live copy pending, and then lose the decision entirely to
    `purge-source`. So the candidate's owning workflow is resolved on the
    control plane and the answer re-routed through it — the same rule the rest
    of the application reads by.

    A row that exists ONLY on a stale shard returns None. That is a 404 for
    something that is genuinely not part of the live org's data, and it is the
    loud outcome the split is designed around.

    `table` is interpolated into the statement and must be a key of
    `_HOLDING_OWNER_COLUMN`, never a value from a request.
    """
    owner_column = _HOLDING_OWNER_COLUMN.get(table)
    if owner_column is None:
        raise UnknownShardError(
            f"data_db_holding cannot place rows of {table!r}: no owning column is "
            f"registered for it. Add one to _HOLDING_OWNER_COLUMN, so the row can "
            f"be checked against the org's CURRENT shard."
        )
    for session in await data_dbs_all(control_db):
        found = (await session.execute(
            text(f"SELECT {owner_column} FROM {table} WHERE id = :id"), {"id": row_id}
        )).first()
        if found is None:
            continue
        if await owns_workflow(control_db, session, str(found[0])):
            return session
        # A stale copy. The live shard is the authority, but it has to actually
        # have the row: one written to the source after the flip exists here and
        # nowhere else, and must not be served as though it were live.
        live = await data_db_for_workflow(control_db, str(found[0]))
        present = (await live.execute(
            text(f"SELECT 1 FROM {table} WHERE id = :id"), {"id": row_id}
        )).first()
        return live if present else None
    return None


async def commit_data_sessions(control_db: AsyncSession) -> None:
    """Commit every data session opened during this request. Call BEFORE the
    control commit — see the ordering note above.

    Exceptions propagate: a data-plane commit that fails must abort the
    control commit too, or the metadata would outlive the write it describes.

    Replica sessions are deliberately absent. They live under
    `_REPLICA_SESSIONS_KEY` and are only ever rolled back and closed — a
    standby has nothing to commit, and not looking at them is a stronger
    guarantee than checking a flag before committing them.
    """
    for session in control_db.info.get(_DATA_SESSIONS_KEY, {}).values():
        await session.commit()


async def rollback_data_sessions(control_db: AsyncSession) -> None:
    for key in (_DATA_SESSIONS_KEY, _REPLICA_SESSIONS_KEY):
        for session in control_db.info.get(key, {}).values():
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 — already unwinding
                log.warning("routing: data session rollback failed", exc_info=True)


async def recover_sessions(control_db: AsyncSession) -> None:
    """Make every session usable again after a statement has failed.

    For callers that CATCH a database error and keep going rather than letting
    the request unwind — the agent loop continuing to the next tool, a bulk
    insert continuing to the next row. Postgres marks the whole transaction
    aborted on any failed statement, so without this the next statement comes
    back `InFailedSQLTransactionError: current transaction is aborted` and every
    later operation fails for a reason unrelated to its own correctness.

    Data plane before control, matching `get_db`'s failure path — either half
    can be the aborted one, and recovering only one leaves the other dead.

    Only uncommitted work is lost, so this is safe exactly where the caller
    commits as it goes; a caller batching many writes into one transaction
    would lose the batch and should let the error propagate instead.
    """
    await rollback_data_sessions(control_db)
    try:
        await control_db.rollback()
    except Exception:  # noqa: BLE001 — the original error is the one that matters
        log.warning("routing: control session rollback failed", exc_info=True)


@asynccontextmanager
async def step_savepoint(control_db: AsyncSession) -> AsyncIterator[None]:
    """Run one step of a larger transaction so that its failure undoes only
    its own writes — for callers that catch the error and carry on.

    `recover_sessions` is for callers that commit as they go; a workflow run
    doesn't: a whole segment of steps shares one transaction. A step whose
    INSERT failed (a value too long for its column) was caught and recorded as
    failed, but left that transaction aborted — so the run's own bookkeeping
    right after failed with `InFailedSQLTransactionError`, hiding the real
    error, and rolling everything back would have lost the earlier steps' work.

    A SAVEPOINT on every session open when the step starts; on failure each
    rolls back to it, and a data session the step opened itself (it holds only
    this step's work) is rolled back whole. A handler that commits ends the
    savepoints early; that's fine — there's nothing left of them to undo.
    """
    data = control_db.info.get(_DATA_SESSIONS_KEY, {})
    sessions = [control_db, *data.values()]
    before = {id(s) for s in sessions}
    savepoints = [await s.begin_nested() for s in sessions]
    try:
        yield
    except BaseException:
        for sp in reversed(savepoints):
            try:
                if sp.is_active:
                    await sp.rollback()
            except Exception:  # noqa: BLE001 — the step's own error is the one to report
                log.warning("routing: savepoint rollback failed", exc_info=True)
        for session in control_db.info.get(_DATA_SESSIONS_KEY, {}).values():
            if id(session) not in before:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001
                    log.warning("routing: data session rollback failed", exc_info=True)
        raise
    for sp in savepoints:
        if sp.is_active:
            await sp.commit()


async def close_data_sessions(control_db: AsyncSession) -> None:
    for key in (_DATA_SESSIONS_KEY, _REPLICA_SESSIONS_KEY):
        for session in control_db.info.pop(key, {}).values():
            try:
                await session.close()
            except Exception:  # noqa: BLE001 — teardown must not raise
                log.warning("routing: data session close failed", exc_info=True)


@asynccontextmanager
async def control_session() -> AsyncIterator[AsyncSession]:
    """A control session for code that runs outside a request — `get_db` for workers.

    Background workers (queue worker, scheduler, branch execution) call into the
    same services a request does, and those services open data sessions off
    `Session.info`. With a bare `AsyncSessionLocal()` those sessions are never
    committed and never closed: the shard half of the work silently rolls back
    and a connection leaks per job.

    Commits on clean exit — data plane first, then control, the same ordering
    and for the same reason as `get_db`. So the caller must NOT commit the
    control session itself; doing so would put the control commit first and
    invert the failure direction.
    """
    async with _control_sessionmaker()() as session:
        try:
            yield session
            await commit_data_sessions(session)
            await session.commit()
        except Exception:
            await rollback_data_sessions(session)
            await session.rollback()
            raise
        finally:
            await close_data_sessions(session)


@asynccontextmanager
async def data_session_for_org(db: AsyncSession, org_id: str) -> AsyncIterator[AsyncSession]:
    """Open a session on the shard that holds `org_id`'s data.

    `db` is the request's CONTROL session, used only to resolve the shard.

    The data session is committed on clean exit and rolled back on any
    exception — it is a second, independent transaction, so ordering against
    the control transaction is the caller's responsibility. For config/DDL
    paths the required order is: control writes metadata (uncommitted) → data
    session commits → control commits, which fails toward an orphaned physical
    object rather than metadata pointing at something that does not exist.
    """
    shard_id = await shard_for_org(db, org_id)
    maker = sessionmaker_for_shard(shard_id)
    async with maker() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


# ── Connection budget ─────────────────────────────────────────────────────────

def connection_budget() -> dict[str, int]:
    """Peak connections this deployment can open, per Postgres server.

    Keyed by `host:port`, because `max_connections` is enforced per server, not
    per database — two shards on one server share one cap. Engines that resolve
    to the control database are not counted twice: they *are* the control pool.

    Read replicas are counted in full and unconditionally, even for a shard
    whose `reads_from_replica` policy is currently off. The policy is a runtime
    switch an operator can flip at 3am; the budget has to hold when they do.
    A standby is normally its own server and gets its own cap line, but a
    replica colocated with a writer sums onto that server's line like any other
    pool.
    """
    backend_replicas = max(1, settings.BACKEND_MAX_REPLICAS)
    per_server: dict[str, int] = {}

    def add(dsn: str, size: int) -> None:
        key = _server_key(dsn)
        per_server[key] = per_server.get(key, 0) + size * backend_replicas

    add(settings.DATABASE_URL, settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)
    for dsn in settings.shard_dsns.values():
        if _is_control_dsn(dsn):
            continue  # shares the control engine; already counted
        add(dsn, settings.DB_SHARD_POOL_SIZE + settings.DB_SHARD_MAX_OVERFLOW)
    for dsns in settings.shard_replica_dsns.values():
        for dsn in dsns:
            add(dsn, settings.DB_REPLICA_POOL_SIZE + settings.DB_REPLICA_MAX_OVERFLOW)
    return per_server


def assert_connection_budget() -> None:
    """Fail the boot if any server's pools can exceed its connection cap.

    The alternative is discovering it as `FATAL: sorry, too many clients
    already` during a scale-out under load, when the deployment is least able
    to absorb it. Off by default: `DB_MAX_USER_CONNECTIONS` has to be set to
    the tier's limit (Azure Flexible Server: B1ms 35, D2s_v3 844) to turn the
    check on, because only the operator knows the tier.
    """
    cap = settings.DB_MAX_USER_CONNECTIONS
    if cap <= 0:
        return
    budget = connection_budget()
    over = {server: n for server, n in budget.items() if n > cap}
    if over:
        detail = ", ".join(f"{server} needs {n}" for server, n in sorted(over.items()))
        raise RuntimeError(
            f"Connection budget exceeded: {detail}, but DB_MAX_USER_CONNECTIONS is {cap}. "
            f"Lower DB_POOL_SIZE/DB_MAX_OVERFLOW/DB_SHARD_POOL_SIZE/DB_SHARD_MAX_OVERFLOW/"
            f"DB_REPLICA_POOL_SIZE/DB_REPLICA_MAX_OVERFLOW or BACKEND_MAX_REPLICAS, "
            f"or spread shards across more servers."
        )
    log.info(
        "routing: connection budget OK (cap %d): %s",
        cap, ", ".join(f"{s}={n}" for s, n in sorted(budget.items())),
    )
