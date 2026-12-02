import { apiClient } from './client'
import type { Tool } from '@/types/tool'
import type { PaginatedResponse } from './client'

export const toolsApi = {
  list: (_orgId: string, appId: string) =>
    // Fetch a full page: the result includes ALL platform system tools (60+)
    // plus this app's custom tools, so the default 50 would paginate the
    // app's own tools (and the newest system tools) off the list.
    apiClient.get<PaginatedResponse<Tool>>(`/apps/${appId}/tools`, { params: { limit: 500 } }).then((r) => r.data.items),

  get: (_orgId: string, _appId: string, toolId: string) =>
    apiClient.get<Tool>(`/tools/${toolId}`).then((r) => r.data),

  create: (
    _orgId: string,
    appId: string,
    data: {
      name: string
      description?: string
      code?: string
      input_schema?: Record<string, unknown> | null
    },
  ) => apiClient.post<Tool>(`/apps/${appId}/tools`, data).then((r) => r.data),

  update: (
    _orgId: string,
    _appId: string,
    toolId: string,
    data: {
      name?: string
      description?: string | null
      code?: string
      input_schema?: Record<string, unknown> | null
    },
  ) => apiClient.patch<Tool>(`/tools/${toolId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, toolId: string) =>
    apiClient.delete(`/tools/${toolId}`).then((r) => r.data),

  test: (
    _orgId: string,
    _appId: string,
    toolId: string,
    input: Record<string, unknown>,
    code?: string,
    runtimeId?: string | null,
  ) =>
    apiClient
      .post<{
        mode: 'in_process' | 'queued'
        job_id: string | null
        status: 'pending' | 'running' | 'done' | 'failed' | 'timeout'
        result: unknown
        logs: string
        error: string | null
        duration_ms: number
      }>(`/tools/${toolId}/test`, { input, code, runtime_id: runtimeId ?? null })
      .then((r) => r.data),

  getTestJob: (jobId: string) =>
    apiClient
      .get<{
        id: string
        tool_id: string
        runtime_id: string | null
        status: 'pending' | 'running' | 'done' | 'failed' | 'timeout'
        result: unknown
        logs: string
        error: string | null
        duration_ms: number
        created_at: string
        started_at: string | null
        finished_at: string | null
      }>(`/tool-tests/${jobId}`)
      .then((r) => r.data),
}
