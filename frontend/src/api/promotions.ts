/**
 * Promotions between environments (Dev → QA → UAT → Prod).
 *
 * Source side: org admins request promotion of an app (with the data model it
 * binds to) or of the org's data model alone; bundles are frozen at request
 * time. Target side: the super admin of the next environment reviews what the
 * upstream offers and approves or rejects it. See docs/promotions.md.
 */
import { apiClient } from './client'
import type { ImportIssue, ImportPlan } from './apps'
import type { DataModelImportPlan } from '@/types/dataModel'

export type PromotionKind = 'app' | 'data_model'
export type PromotionStatus = 'pending' | 'in_progress' | 'approved' | 'rejected' | 'failed' | 'cancelled'

export interface PromotionRequest {
  id: string
  kind: PromotionKind
  org_id: string
  org_slug: string
  org_name: string
  app_id: string | null
  app_name: string | null
  lineage_id: string | null
  version_number: number | null
  model_version: number | null
  target_env: string
  reference_tables: Array<{ id: string; name: string }>
  note: string | null
  requester_email: string | null
  status: PromotionStatus
  decided_by: string | null
  decision_note: string | null
  decided_at: string | null
  target_version: number | null
  result: Record<string, unknown> | null
  created_at: string | null
}

export interface Blocker { code: string; message: string; fixable?: boolean }

export interface PromotionPreflight {
  kind: PromotionKind
  targets: string[]
  target_env: string | null
  app?: { latest_version: number | null; clean: boolean; changes: { added?: string[]; removed?: string[]; modified?: string[] } }
  data_model: { version_number: number | null; drifted: boolean }
  open_request?: PromotionRequest
  reference_tables: Array<{ id: string; name: string; display_name?: string | null; rows: number }>
  blockers: Blocker[]
  /** Things the request will do on the way, e.g. publish the next data model version. */
  notices?: Blocker[]
  max_bundle_mb: number
}

export interface PeerLink {
  id: string
  target_env: string
  key_prefix: string
  last_used_at: string | null
  revoked_at: string | null
  created_at: string | null
  key?: string
}

export interface Upstream {
  id: string
  name: string
  base_url: string
  key_prefix: string
  upstream_env: string | null
  last_error: string | null
  last_checked_at: string | null
}

export interface PromotionLog {
  id: string
  upstream_name: string
  source_request_id: string
  kind: PromotionKind
  source_org_slug: string | null
  app_name: string | null
  version_number: number | null
  model_version: number | null
  target_org_id: string | null
  target_app_id: string | null
  mode: 'create' | 'update' | 'model' | null
  status: 'applying' | 'applied' | 'failed' | 'rejected'
  decided_by_email: string | null
  decision_note: string | null
  result: {
    app_id?: string
    app_name?: string
    app_version?: number | null
    issues?: ImportIssue[]
    [k: string]: unknown
  } | null
  error: string | null
  report_status: string
  report_error: string | null
  created_at: string | null
}

export type InboxRequest = PromotionRequest & {
  bundles?: Record<string, { sha256: string; size_bytes: number }>
  local: PromotionLog | null
}

export interface WorkflowDiff {
  kept: Array<{ name: string; is_active: boolean }>
  new_off: string[]
  removed: string[]
  ambiguous: string[]
}

export interface PromotionPlan {
  request: InboxRequest
  org_candidates: Array<{ id: string; name: string; slug: string }>
  org: { id: string; name: string; slug: string } | null
  blockers: Blocker[]
  warnings: Blocker[]
  log: PromotionLog | null
  data_model?: {
    action: 'import' | 'records_only' | 'skip_ahead'
    incoming: number | null
    target_version: number | null
    plan: DataModelImportPlan
    reference_tables: Array<{ id: string; name: string }>
  }
  app?: {
    mode: 'create' | 'update'
    match: { id: string; name: string; how: 'lineage' | 'name' } | null
    plan: ImportPlan
    workflows: WorkflowDiff
    risky: { tools: string[]; agents: string[]; mcp_servers: string[] }
  }
}

export interface PromotionSettings {
  publish_via_promotion_only: boolean
  updated_by: string | null
  updated_at: string | null
}

/** The `{error: {message}}` body, or a fallback. */
export function apiError(err: unknown, fallback: string): string {
  const data = (err as { response?: { data?: { error?: { message?: string }; detail?: unknown } } })?.response?.data
  return data?.error?.message ?? (typeof data?.detail === 'string' ? data.detail : null) ?? fallback
}

export const promotionsApi = {
  targets: () =>
    apiClient.get<{ environment_name: string | null; targets: string[] }>('/promotion-targets').then((r) => r.data),

  appPreflight: (appId: string, targetEnv?: string) =>
    apiClient.get<PromotionPreflight>(`/apps/${appId}/promotions/preflight`, { params: { target_env: targetEnv || undefined } }).then((r) => r.data),

  requestApp: (appId: string, body: { target_env: string; reference_table_ids: string[]; note?: string; version_number?: number; publish_first?: boolean }) =>
    apiClient.post<PromotionRequest>(`/apps/${appId}/promotions`, body).then((r) => r.data),

  listForApp: (appId: string) =>
    apiClient.get<PromotionRequest[]>(`/apps/${appId}/promotions`).then((r) => r.data),

  modelPreflight: (orgId: string, targetEnv?: string) =>
    apiClient.get<PromotionPreflight>(`/orgs/${orgId}/data-model/promotions/preflight`, { params: { target_env: targetEnv || undefined } }).then((r) => r.data),

  requestModel: (orgId: string, body: { target_env: string; reference_table_ids: string[]; note?: string }) =>
    apiClient.post<PromotionRequest>(`/orgs/${orgId}/data-model/promotions`, body).then((r) => r.data),

  listForOrg: (orgId: string, kind?: PromotionKind) =>
    apiClient.get<PromotionRequest[]>(`/orgs/${orgId}/promotions`, { params: { kind } }).then((r) => r.data),

  cancel: (requestId: string) =>
    apiClient.post<PromotionRequest>(`/promotions/${requestId}/cancel`).then((r) => r.data),
}

/** Super admin only. */
export const promotionAdminApi = {
  // Source side — keys for the environment above.
  listLinks: () => apiClient.get<PeerLink[]>('/admin/peer-links').then((r) => r.data),
  createLink: (targetEnv: string) => apiClient.post<PeerLink>('/admin/peer-links', { target_env: targetEnv }).then((r) => r.data),
  rotateLink: (id: string) => apiClient.post<PeerLink>(`/admin/peer-links/${id}/rotate`).then((r) => r.data),
  revokeLink: (id: string) => apiClient.delete(`/admin/peer-links/${id}`).then((r) => r.data),

  // Target side — the environment below, and decisions.
  getUpstream: () =>
    apiClient.get<{ environment_name: string | null; upstream: Upstream | null }>('/admin/promotions/upstream').then((r) => r.data),
  setUpstream: (body: { name: string; base_url: string; key?: string }) =>
    apiClient.put<{ upstream: Upstream }>('/admin/promotions/upstream', body).then((r) => r.data),
  deleteUpstream: () => apiClient.delete('/admin/promotions/upstream').then((r) => r.data),
  testUpstream: () =>
    apiClient.post<{ ok: boolean; upstream: Upstream; meta: { environment_name: string | null; link: { target_env: string } } }>('/admin/promotions/upstream/test').then((r) => r.data),
  inbox: () =>
    apiClient.get<{ upstream: Upstream | null; requests: InboxRequest[]; error: string | null }>('/admin/promotions/inbox').then((r) => r.data),
  inboxCount: () => apiClient.get<{ count: number }>('/admin/promotions/inbox/count').then((r) => r.data),
  plan: (rid: string, targetOrgId?: string | null) =>
    apiClient.post<PromotionPlan>(`/admin/promotions/requests/${rid}/plan`, { target_org_id: targetOrgId || null }).then((r) => r.data),
  approve: (rid: string, targetOrgId?: string | null) =>
    apiClient.post<PromotionLog>(`/admin/promotions/requests/${rid}/approve`, { target_org_id: targetOrgId || null }).then((r) => r.data),
  reject: (rid: string, note: string) =>
    apiClient.post<PromotionLog>(`/admin/promotions/requests/${rid}/reject`, { note }).then((r) => r.data),
  history: () => apiClient.get<PromotionLog[]>('/admin/promotions/history').then((r) => r.data),
  getSettings: () =>
    apiClient.get<PromotionSettings>('/admin/promotions/settings').then((r) => r.data),
  setSettings: (body: { publish_via_promotion_only: boolean }) =>
    apiClient.put<PromotionSettings>('/admin/promotions/settings', body).then((r) => r.data),
  retryReport: (id: string) => apiClient.post<PromotionLog>(`/admin/promotions/history/${id}/retry-report`).then((r) => r.data),
}

export const metaApi = {
  get: () => apiClient.get<{ environment_name: string | null; app_name: string; publish_via_promotion_only?: boolean }>('/meta').then((r) => r.data),
}
