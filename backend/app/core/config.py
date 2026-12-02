from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    SECRET_KEY: str = "change-me-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    APP_NAME: str = "Pike"

    # When true, unhandled (500) exceptions return their real reason
    # (exception type + message) to the client instead of a bare
    # "Internal Server Error". Full tracebacks are always logged server-side,
    # never sent to the client. Set to false for hardened/public deployments
    # where leaking internal error details is a concern.
    EXPOSE_ERROR_DETAIL: bool = True

    # Microsoft SSO (Azure AD)
    MICROSOFT_CLIENT_ID: str = ""
    MICROSOFT_CLIENT_SECRET: str = ""
    MICROSOFT_TENANT_ID: str = "common"   # "common" = any Microsoft account; set to your tenant UUID for single-tenant

    # Azure Key Vault — if set, secrets are fetched from the vault at startup
    # using DefaultAzureCredential (az login locally, Managed Identity in production)
    AZURE_KEYVAULT_URL: str = ""

    # Base URL of this backend (used to build OAuth redirect URIs)
    BACKEND_URL: str = "http://localhost:8000"
    # Base URL of the frontend (used to redirect after SSO callback)
    FRONTEND_URL: str = "http://localhost:5173"

    # ── Environments & app promotion (docs/promotions.md) ──────────────────
    # The name of THIS install in the promotion chain — "Dev", "QA", "UAT",
    # "Prod". Shown as a badge, and checked when environments link up: a key
    # issued for "QA" only works for an install that calls itself QA.
    ENVIRONMENT_NAME: str = ""
    # Cap on a frozen promotion bundle (app + data model + reference rows).
    PROMOTION_MAX_BUNDLE_MB: int = 100
    # Peer calls go over HTTPS only; tests and local Docker may allow http.
    PEER_ALLOW_INSECURE_URLS: bool = False
    PEER_HTTP_TIMEOUT_SECONDS: int = 120

    # Comma-separated list of emails that can create organizations
    # e.g. SUPER_ADMIN_EMAILS=admin@company.com,ops@company.com
    SUPER_ADMIN_EMAILS: str = ""

    # Workflow runs stuck in "running" longer than this are auto-cancelled.
    # Set to 0 to disable auto-cancellation.
    WORKFLOW_RUN_TIMEOUT_MINUTES: int = 30

    # ── Scheduler (see app/workflow/scheduler.py) ────────────────────────────
    # Cron jobs must fire ONCE per tick, not once per replica, so replicas elect
    # a single leader via a Postgres advisory lock. Set False to keep a replica
    # out of the election entirely (e.g. to pin scheduling to its own deployment).
    SCHEDULER_ENABLED: bool = True
    # How often a non-leader retries the lock. Also how long scheduling pauses
    # after the leader dies, so keep it short.
    SCHEDULER_LEADER_RETRY_SECONDS: int = 30
    # How often the leader re-reads workflows/triggers from the database. This
    # is what makes a cron edit made on ANY replica reach the leader.
    SCHEDULER_RECONCILE_SECONDS: int = 60

    # ── Connection pool (see app/db/session.py) ──────────────────────────────
    # (pool_size + max_overflow) x replica count must stay under the server's
    # max-user-connections, or scale-out produces "sorry, too many clients".
    # Azure Flexible Server: B1ms = 35, D2s_v3 = 844.
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30

    # ── Shards / data plane (see app/db/routing.py) ──────────────────────────
    # An org's record data lives on a SHARD: a Postgres database holding many
    # orgs, each still in its own `org_{slug}_{shortid}` schema. The routing
    # unit is the shard, not the org, because a connection pool is per
    # DATABASE — one database per org would multiply the pool by org count and
    # exhaust the server's connection cap long before its CPU.
    #
    # Format: `id=dsn;id=dsn`, split on the FIRST `=` so DSN query strings
    # (`?ssl=require`) survive. Empty means single-shard: DEFAULT_SHARD_ID maps
    # to DATABASE_URL and the deployment behaves exactly as it does today.
    DB_SHARD_DSNS: str = ""
    # Shard an org resolves to when `orgs.shard_id` is NULL or unknown.
    DEFAULT_SHARD_ID: str = "shard0"
    # Shards get a smaller pool than the control DB: the control DB serves
    # every metadata/RBAC read for every request, a shard serves only the orgs
    # placed on it.
    DB_SHARD_POOL_SIZE: int = 3
    DB_SHARD_MAX_OVERFLOW: int = 5
    # Seconds an org -> shard mapping is cached in-process. Only changes when
    # an org is moved, and a move already quiesces the org, so this is the
    # upper bound on how long a stale mapping can survive a move.
    SHARD_MAP_TTL_SECONDS: int = 60

    # ── Read replicas (see app/db/routing.py) ────────────────────────────────
    # Hot standbys for a shard's lag-tolerant READS. Same `id=dsn` grammar as
    # DB_SHARD_DSNS, except the value is a comma-separated list so one shard can
    # have several: `shard0=dsn1,dsn2;shard1=dsn3`.
    #
    # Unlike DB_SHARD_DSNS this has no implicit default entry. Empty means no
    # replicas at all and the entire layer stays inert — no engine is built, no
    # probe runs, and every read goes to the writer exactly as it does today.
    # Routing to one is opt-in twice over: the route must declare
    # `Depends(prefer_replica)` AND the shard's `reads_from_replica` must be on.
    DB_SHARD_REPLICA_DSNS: str = ""
    # Smaller again than a shard pool: replicas serve only the subset of reads
    # that opted in, so sizing them like a writer would waste the connection
    # budget that `assert_connection_budget` polices.
    DB_REPLICA_POOL_SIZE: int = 2
    DB_REPLICA_MAX_OVERFLOW: int = 2
    # Replication lag above which a replica is skipped and the read falls back
    # to the writer. The deployment-wide default; `shards.max_replica_lag_seconds`
    # overrides it per shard.
    REPLICA_MAX_LAG_SECONDS: int = 10
    # Seconds a replica's health/lag probe is cached in-process. Short, because
    # lag is the thing it measures and a stale reading is what routes a read to
    # a standby that has fallen behind.
    REPLICA_HEALTH_TTL_SECONDS: int = 10
    # Opt-in for migration 196, which DROPS the Tier A row tables
    # (audit_events, attachments, record_comments, record_tombstones,
    # notifications, blob_deletion_queue) from the CONTROL database.
    #
    # Default false because every replica runs `alembic upgrade head` on boot,
    # and on a single-database deployment those tables are still the live data
    # plane — dropping them would delete the deployment's audit trail and
    # attachments. The migration is a logged no-op until an operator sets this,
    # which they do only after every org has been moved to a shard and soaked.
    # Even then the migration re-checks: see alembic/versions/196_*.py.
    DROP_CONTROL_TIER_A: bool = False
    # The same opt-in for migration 197 and the Tier B tables (workflow_runs,
    # workflow_step_runs, workflow_approvals, kb_documents, kb_chunks,
    # ai_chat_history, ai_build_logs, agent_chat_messages). Separate from the
    # flag above because the two tiers move in separate windows: Tier A can be
    # dropped and soaked long before anyone is ready to move workflow history
    # and KB indexes. `tool_test_jobs` is not in the set — it stays here, for
    # the reason `workflow_queue` does; see alembic_data/versions/d002_*.py.
    DROP_CONTROL_TIER_B: bool = False

    # Guardrails for the connection budget, checked at startup by
    # `app.db.routing.assert_connection_budget`. Set DB_MAX_USER_CONNECTIONS to
    # the tier's max-user-connections (Azure Flexible Server: B1ms 35,
    # D2s_v3 844) to turn the check on; 0 disables it.
    DB_MAX_USER_CONNECTIONS: int = 0
    BACKEND_MAX_REPLICAS: int = 1

    # Knowledge Base embeddings — Azure OpenAI (Azure AI Foundry). Each app
    # normally configures its own credentials via Integrations (AppIntegration,
    # type "azure_openai"); these platform-wide values are an optional fallback
    # for dev / single-tenant deploys. All four are required for the fallback to
    # be usable — a partial config is treated as "not configured".
    AZURE_OPENAI_API_KEY: str = ""
    AZURE_OPENAI_ENDPOINT: str = ""        # e.g. https://my-resource.openai.azure.com
    EMBEDDING_MODEL: str = ""              # the Azure embeddings *deployment* name
    AZURE_OPENAI_API_VERSION: str = "2023-05-15"

    # Azure Blob storage for file/SVG attachments. Each app normally configures
    # its own connection string + container via Integrations (AppIntegration,
    # type "azure_blob"); these platform-wide values are an optional fallback
    # for dev / single-tenant deploys.
    PLATFORM_AZURE_STORAGE_CONNECTION_STRING: str = ""
    PLATFORM_AZURE_STORAGE_CONTAINER: str = ""
    # Default TTL (seconds) for the short-lived SAS URLs handed to the browser.
    ATTACHMENT_SAS_TTL_SECONDS: int = 300

    @property
    def super_admin_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.SUPER_ADMIN_EMAILS.split(",") if e.strip()}

    @property
    def shard_dsns(self) -> dict[str, str]:
        """`{shard_id: dsn}`, always including DEFAULT_SHARD_ID.

        The default shard falls back to DATABASE_URL so a deployment that sets
        nothing keeps exactly one database and one pool.
        """
        out: dict[str, str] = {}
        for entry in self.DB_SHARD_DSNS.split(";"):
            entry = entry.strip()
            if not entry:
                continue
            shard_id, sep, dsn = entry.partition("=")
            if not sep or not shard_id.strip() or not dsn.strip():
                raise ValueError(
                    f"DB_SHARD_DSNS entry {entry!r} is not in `shard_id=dsn` form"
                )
            out[shard_id.strip()] = dsn.strip()
        out.setdefault(self.DEFAULT_SHARD_ID, self.DATABASE_URL)
        return out

    @property
    def shard_replica_dsns(self) -> dict[str, list[str]]:
        """`{shard_id: [replica dsn, ...]}` for shards that have standbys.

        Deliberately NOT defaulted the way `shard_dsns` is: a shard with no
        entry has no replica, and every read for it goes to the writer. A
        fallback here would be a fallback to the primary under a name that says
        "replica", which is the one thing this setting must never do silently.

        Shard ids are not validated against `shard_dsns` — an entry for an
        unknown shard is inert (nothing ever asks for its replicas) and the
        admin API reports the mismatch, which is more useful than refusing to
        boot over a typo in a read path.
        """
        out: dict[str, list[str]] = {}
        for entry in self.DB_SHARD_REPLICA_DSNS.split(";"):
            entry = entry.strip()
            if not entry:
                continue
            shard_id, sep, dsns = entry.partition("=")
            if not sep or not shard_id.strip() or not dsns.strip():
                raise ValueError(
                    f"DB_SHARD_REPLICA_DSNS entry {entry!r} is not in "
                    f"`shard_id=dsn[,dsn]` form"
                )
            parsed = [d.strip() for d in dsns.split(",") if d.strip()]
            if parsed:
                out.setdefault(shard_id.strip(), []).extend(parsed)
        return out

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()
