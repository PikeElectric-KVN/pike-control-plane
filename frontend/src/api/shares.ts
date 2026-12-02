/**
 * Shared tables between orgs: one org (the provider) shares a table — chosen
 * columns, a row filter — and other orgs get a read-only copy kept in sync.
 * See docs/shared-tables.md.
 */
import { apiClient } from './client'

export interface RowFilterCondition { field: string; op: string; value?: unknown }
export interface RowFilter { conditions: RowFilterCondition[]; logic: 'AND' | 'OR' }

export interface ShareField { id: string; name: string; label: string | null; field_type: string }

export type SubscriptionStatus = 'pending' | 'active' | 'rejected' | 'revoked' | 'ended'

export interface ShareSubscription {
  id: string
  share_id: string
  share_name: string | null
  provider_org_id: string | null
  provider_org_name: string | null
  subscriber_org_id: string
  subscriber_org_name: string | null
  status: SubscriptionStatus
  row_filter: RowFilter | null
  note: string | null
  requested_by: string | null
  decided_by: string | null
  decision_note: string | null
  decided_at: string | null
  replica_table_id: string | null
  replica_table_name: string | null
  last_synced_at: string | null
  last_error: string | null
  row_count: number
  created_at: string | null
}

export interface TableShare {
  id: string
  name: string
  description: string | null
  provider_org_id: string
  provider_org_name: string | null
  table_id: string
  table_name: string | null
  fields: ShareField[]
  default_row_filter: RowFilter | null
  listed: boolean
  status: 'active' | 'retired'
  created_at: string | null
  subscriptions?: ShareSubscription[]
  my_subscription?: ShareSubscription | null
}

export interface ShareableTable {
  id: string
  name: string
  display_name: string | null
  fields: ShareField[]
}

export const sharesApi = {
  // Provider
  list: (orgId: string) => apiClient.get<TableShare[]>(`/orgs/${orgId}/shares`).then((r) => r.data),
  shareableTables: (orgId: string) =>
    apiClient.get<ShareableTable[]>(`/orgs/${orgId}/shares/tables`).then((r) => r.data),
  publish: (orgId: string, body: { table_id: string; name: string; description?: string; field_ids: string[]; row_filter?: RowFilter | null; listed: boolean }) =>
    apiClient.post<TableShare>(`/orgs/${orgId}/shares`, body).then((r) => r.data),
  update: (shareId: string, body: Partial<{ name: string; description: string; field_ids: string[]; default_row_filter: RowFilter | null; listed: boolean }>) =>
    apiClient.patch<TableShare>(`/shares/${shareId}`, body).then((r) => r.data),
  retire: (shareId: string) => apiClient.delete<TableShare>(`/shares/${shareId}`).then((r) => r.data),
  approve: (subId: string, rowFilter?: RowFilter | null) =>
    apiClient.post<ShareSubscription>(`/share-subscriptions/${subId}/approve`, { row_filter: rowFilter ?? null }).then((r) => r.data),
  reject: (subId: string, note: string) =>
    apiClient.post<ShareSubscription>(`/share-subscriptions/${subId}/reject`, { note }).then((r) => r.data),
  revoke: (subId: string, note?: string) =>
    apiClient.post<ShareSubscription>(`/share-subscriptions/${subId}/revoke`, { note: note ?? null }).then((r) => r.data),

  // Subscriber
  catalog: (orgId: string) => apiClient.get<TableShare[]>(`/orgs/${orgId}/share-catalog`).then((r) => r.data),
  subscriptions: (orgId: string) =>
    apiClient.get<ShareSubscription[]>(`/orgs/${orgId}/share-subscriptions`).then((r) => r.data),
  request: (orgId: string, shareId: string, note?: string) =>
    apiClient.post<ShareSubscription>(`/orgs/${orgId}/share-subscriptions`, { share_id: shareId, note: note || null }).then((r) => r.data),
  resync: (subId: string) => apiClient.post<ShareSubscription>(`/share-subscriptions/${subId}/resync`).then((r) => r.data),
  unsubscribe: (subId: string) => apiClient.delete<ShareSubscription>(`/share-subscriptions/${subId}`).then((r) => r.data),
}
