import { apiClient } from './client'

export interface ViewRecord {
  id: string
  app_id: string
  name: string
  sql_query: string
  created_at: string
  updated_at: string
}

export interface ViewRunResult {
  columns: string[]
  rows: Record<string, unknown>[]
  row_count: number
  error?: string
}

export interface ViewCountResult {
  count: number
  error?: string
}

export const viewsApi = {
  list: (appId: string) =>
    apiClient.get<ViewRecord[]>(`/apps/${appId}/views`).then((r) => r.data),

  create: (appId: string, data: { name: string; sql_query: string }) =>
    apiClient.post<ViewRecord>(`/apps/${appId}/views`, data).then((r) => r.data),

  update: (viewId: string, data: { name?: string; sql_query?: string }) =>
    apiClient.patch<ViewRecord>(`/views/${viewId}`, data).then((r) => r.data),

  delete: (viewId: string) =>
    apiClient.delete(`/views/${viewId}`).then((r) => r.data),

  run: (appId: string, sql_query: string) =>
    apiClient.post<ViewRunResult>(`/apps/${appId}/views/run`, { sql_query }).then((r) => r.data),

  runSaved: (viewId: string) =>
    apiClient.post<ViewRunResult>(`/views/${viewId}/run`).then((r) => r.data),

  countSaved: (viewId: string) =>
    apiClient.get<ViewCountResult>(`/views/${viewId}/count`).then((r) => r.data),
}
