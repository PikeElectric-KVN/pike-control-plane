import uuid

from sqlalchemy import Boolean, Integer, String, false
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Shard(Base, TimestampMixin):
    """A Postgres server that holds the record data of one or more orgs.

    Descriptive metadata only. The authoritative shard list — and every DSN —
    is `settings.DB_SHARD_DSNS`, a container-app secret: the hot path must not
    touch Key Vault, and a leaked row from this table must not leak a
    credential. `id` is the shard id used in that setting and in
    `orgs.shard_id` (e.g. "shard0"), not a UUID, so the mapping is legible in
    a DSN string and in a support query.
    """

    __tablename__ = "shards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # Cleared to steer new orgs away from a shard that is full, being drained,
    # or dedicated to one large tenant. Placement reads it; routing does not —
    # an org already on the shard keeps resolving to it.
    is_accepting_new_orgs: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # ── Read-replica policy ──────────────────────────────────────────────────
    # Whether this shard's lag-tolerant reads may be served by one of its hot
    # standbys (`DB_SHARD_REPLICA_DSNS`). Off by default, and the weaker half of
    # a two-part opt-in: the route must also declare `Depends(prefer_replica)`.
    # An operator switch rather than a setting for the same reason
    # `is_accepting_new_orgs` is one — it is turned on and off per shard, during
    # an incident as often as during a rollout, and redeploying to flip it is
    # too slow to be useful.
    # `server_default` as well as `default`, matching migration 198: the ORM
    # default covers an INSERT built from this class, the server default covers
    # one that is not — a raw `INSERT INTO shards (id, label, ...)`, of which
    # the test harness's registry seed is one. Without it the column is NOT NULL
    # with no default on any `create_all` database, and every such insert fails.
    reads_from_replica: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    # Replication lag above which this shard's replicas are skipped and reads
    # fall back to the writer. NULL means "use REPLICA_MAX_LAG_SECONDS" — the
    # per-shard override exists because a shard carrying an analytics-heavy
    # tenant tolerates far more lag than one behind a live dashboard.
    max_replica_lag_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    @staticmethod
    def new_id() -> str:
        return f"shard_{uuid.uuid4().hex[:8]}"
