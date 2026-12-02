/**
 * Data-plane admin: shards, read replicas, org placement.
 *
 * Mirrors `backend/app/schemas/shard.py`. Every endpoint is super-admin only.
 *
 * `server` is always `host:port` and never a DSN — the backend will not return
 * a credential, and nothing here should be written expecting one.
 */
import { apiClient } from './client'

export interface WriterHealth {
  server: string
  reachable: boolean
  latency_ms: number | null
  server_version: string | null
  /** True means a failover left this shard's writer as a standby — every write
   *  to the shard is currently failing. */
  in_recovery: boolean
  error: string | null
}

export interface ReplicaHealth {
  server: string
  reachable: boolean
  /** False on a reachable server means the DSN points at a primary, not a
   *  standby. Reads are not routed there however healthy it looks. */
  in_recovery: boolean
  /** Null means the standby has replayed everything it has been sent — zero
   *  lag, not unknown lag. */
  lag_seconds: number | null
  /** Whether this replica would serve a read right now. Computed server-side,
   *  so the screen and the router cannot disagree about it. */
  usable: boolean
  error: string | null
}

export interface Shard {
  id: string
  label: string
  is_accepting_new_orgs: boolean
  reads_from_replica: boolean
  /** Null means "inherit REPLICA_MAX_LAG_SECONDS". */
  max_replica_lag_seconds: number | null
  /** What the router actually applies — the override, or the deployment default. */
  effective_max_lag_seconds: number

  org_count: number
  moving_org_count: number

  /** In DB_SHARD_DSNS but with no row in `shards`. Nothing can be placed there:
   *  `orgs.shard_id` is a foreign key. */
  is_registered: boolean
  /** A row in `shards` with no DSN in this deployment. The dangerous direction —
   *  orgs may already be placed there, and each fails on its first record read. */
  is_configured: boolean
  is_default: boolean
  /** The single-database deployment: this shard IS the control database. */
  is_control_db: boolean

  writer: WriterHealth
  replicas: ReplicaHealth[]
}

export interface ShardUpdate {
  label?: string
  is_accepting_new_orgs?: boolean
  reads_from_replica?: boolean
  max_replica_lag_seconds?: number | null
}

export interface ServerBudget {
  server: string
  peak_connections: number
  over_cap: boolean
}

export interface ConnectionBudget {
  servers: ServerBudget[]
  /** 0 means the boot check is disabled — only the operator knows the tier's
   *  max-user-connections. */
  max_user_connections: number
  backend_max_replicas: number
}

export interface OrgPlacement {
  id: string
  name: string
  slug: string
  shard_id: string | null
  data_plane_status: string
  db_schema: string | null
}

/** The backend's `PaginatedResponse` — offset/limit, not the page/page_size
 *  shape declared in client.ts. */
export interface OffsetPage<T> {
  items: T[]
  total: number
  offset: number
  limit: number
}

export const shardsApi = {
  list: () => apiClient.get<Shard[]>('/admin/shards').then((r) => r.data),

  budget: () =>
    apiClient.get<ConnectionBudget>('/admin/shards/budget').then((r) => r.data),

  update: (shardId: string, data: ShardUpdate) =>
    apiClient.patch<Shard>(`/admin/shards/${shardId}`, data).then((r) => r.data),

  orgPlacement: (params?: { shard_id?: string; offset?: number; limit?: number }) =>
    apiClient
      .get<OffsetPage<OrgPlacement>>('/admin/orgs/placement', { params })
      .then((r) => r.data),
}
