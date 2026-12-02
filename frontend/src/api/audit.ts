import { apiClient } from './client'
import type { PaginatedResponse } from './client'

export const auditApi = {
  list: (
    orgId: string,
    params?: {
      offset?: number
      limit?: number
      app_id?: string
      event_category?: string
      event_type?: string
      actor_id?: string
      resource_type?: string
      resource_id?: string
      status?: string
    },
  ) =>
    apiClient
      .get<PaginatedResponse<Record<string, unknown>>>('/audit/events', {
        params: { org_id: orgId, ...params },
      })
      .then((r) => r.data),

  export: (
    orgId: string,
    params?: {
      app_id?: string
      event_category?: string
      event_type?: string
      status?: string
    },
  ) =>
    apiClient
      .get<string>('/audit/events/export', {
        params: { org_id: orgId, ...params },
        responseType: 'blob',
      })
      .then((r) => {
        const url = URL.createObjectURL(new Blob([r.data], { type: 'text/csv' }))
        const a = document.createElement('a')
        a.href = url
        a.download = 'audit_events.csv'
        a.click()
        URL.revokeObjectURL(url)
      }),

  listApp: (
    appId: string,
    params?: {
      offset?: number
      limit?: number
      event_category?: string
      event_type?: string
      resource_type?: string
      actor_id?: string
      status?: string
      from_date?: string
      to_date?: string
    },
  ) =>
    apiClient
      .get<PaginatedResponse<Record<string, unknown>>>(`/apps/${appId}/audit`, { params })
      .then((r) => r.data),

  exportApp: (
    appId: string,
    params?: {
      event_category?: string
      event_type?: string
      status?: string
    },
  ) =>
    apiClient
      .get<string>(`/apps/${appId}/audit/export`, {
        params,
        responseType: 'blob',
      })
      .then((r) => {
        const url = URL.createObjectURL(new Blob([r.data], { type: 'text/csv' }))
        const a = document.createElement('a')
        a.href = url
        a.download = `audit_${appId}.csv`
        a.click()
        URL.revokeObjectURL(url)
      }),
}
