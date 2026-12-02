import { apiClient } from './client'

export interface LookupColumn {
  name: string
  label?: string | null
}

export interface LookupDef {
  id: string
  /** App the list was created in (null once that app is deleted). Lists are
   *  org-wide — usable from every app in the org, like tables. */
  app_id: string | null
  org_id?: string | null
  /** Name of the creating app (list endpoint only). */
  app_name?: string | null
  name: string
  description?: string
  lookup_type: 'static' | 'sql'
  // Each option may carry arbitrary extras alongside value/label
  options?: Array<{ value: string; label: string; [extraKey: string]: unknown }>
  sql_query?: string
  value_field?: string
  label_field?: string
  /** Multi-column lookup metadata. For SQL lookups this is auto-populated
   *  on first resolve from the SELECT's column list. */
  columns?: LookupColumn[]
  /** True for system-managed lookups (e.g. Roles). Cannot be deleted or
   *  have options edited directly — manage via the originating feature. */
  is_system?: boolean
  created_at: string
  updated_at: string
}

export interface LookupOption {
  value: string
  label: string
  /** Optional "#RRGGBB" for rendering this option as a colored status chip.
   *  A presentation hint, not data — static lookups keep it out of `extras`
   *  so it isn't offered as a mappable column. Unset = render as plain text. */
  color?: string | null
  /** Every column from the underlying lookup row keyed by column name,
   *  excluding `value` and `label`. Used by auto-populate. */
  extras?: Record<string, unknown>
}

export type LookupCreate = Omit<LookupDef, 'id' | 'app_id' | 'org_id' | 'app_name' | 'created_at' | 'updated_at'>
export type LookupUpdate = Partial<LookupCreate>

export const lookupsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient.get<LookupDef[]>(`/apps/${appId}/lookups`).then((r) => r.data),

  get: (lookupId: string) =>
    apiClient.get<LookupDef>(`/lookups/${lookupId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: LookupCreate) =>
    apiClient.post<LookupDef>(`/apps/${appId}/lookups`, data).then((r) => r.data),

  update: (lookupId: string, data: LookupUpdate) =>
    apiClient.patch<LookupDef>(`/lookups/${lookupId}`, data).then((r) => r.data),

  delete: (lookupId: string) =>
    apiClient.delete(`/lookups/${lookupId}`).then((r) => r.data),

  resolve: (lookupId: string) =>
    apiClient.get<LookupOption[]>(`/lookups/${lookupId}/resolve`).then((r) => r.data),

  /** Run a SQL lookup query against the app's tables without saving — used
   *  by the lookup builder's Test button so the user can iterate on the SQL
   *  before persisting. */
  previewSql: (appId: string, payload: { sql_query: string; value_field?: string; label_field?: string }) =>
    apiClient.post<LookupOption[]>(`/apps/${appId}/lookups/preview`, payload).then((r) => r.data),
}
