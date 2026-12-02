import { apiClient } from './client'
import type { Report, Dashboard, ReportData } from '@/types'
import type { PaginatedResponse } from './client'

/** An image/file attached to a Custom Page AI prompt as context. `data` is
 *  base64 with NO `data:` prefix (matches the backend CustomPageAttachment). */
export interface CustomPagePromptAttachment {
  name: string
  type: string
  data: string
}

export const reportsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Report>>(`/apps/${appId}/reports`)
      .then((r) => r.data.items),

  get: (_orgId: string, _appId: string, reportId: string) =>
    apiClient.get<Report>(`/reports/${reportId}`).then((r) => r.data),

  getData: (reportId: string, limit = 500, offset = 0, search = '', scopeChain?: Array<{ col: string; in_table?: string; match_ids?: string[] }>, lookupMatches?: Array<{ col: string; values: string[] }>) => {
    const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
    if (search) params.set('search', search)
    if (scopeChain) params.set('scope_chain', JSON.stringify(scopeChain))
    if (lookupMatches?.length) params.set('lookup_matches', JSON.stringify(lookupMatches))
    return apiClient.get<ReportData>(`/reports/${reportId}/data?${params}`).then((r) => r.data)
  },

  create: (_orgId: string, appId: string, data: Partial<Report> & { view_id?: string }) =>
    apiClient.post<Report>(`/apps/${appId}/reports`, data).then((r) => r.data),

  update: (_orgId: string, _appId: string, reportId: string, data: Partial<Report>) =>
    apiClient.patch<Report>(`/reports/${reportId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, reportId: string) =>
    apiClient.delete(`/reports/${reportId}`).then((r) => r.data),

  publish: (_orgId: string, _appId: string, reportId: string) =>
    apiClient.post<Report>(`/reports/${reportId}/publish`).then((r) => r.data),

  exportReport: (reportId: string) =>
    apiClient.get<Record<string, unknown>>(`/reports/${reportId}/export`).then((r) => r.data),

  importReport: (_orgId: string, appId: string, payload: Record<string, unknown>) =>
    apiClient.post<{ report_id: string; name: string }>(`/apps/${appId}/reports/import`, payload).then((r) => r.data),
}

export const dashboardsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Dashboard>>(`/apps/${appId}/dashboards`)
      .then((r) => r.data.items),

  // Item routes are app-scoped: the backend 403s when the dashboard belongs to
  // a different app, so a stale cross-app id can never read/edit a foreign row.
  get: (_orgId: string, appId: string, dashboardId: string) =>
    apiClient.get<Dashboard>(`/apps/${appId}/dashboards/${dashboardId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: Partial<Dashboard>) =>
    apiClient.post<Dashboard>(`/apps/${appId}/dashboards`, data).then((r) => r.data),

  update: (_orgId: string, appId: string, dashboardId: string, data: Partial<Dashboard>) =>
    apiClient.patch<Dashboard>(`/apps/${appId}/dashboards/${dashboardId}`, data).then((r) => r.data),

  delete: (_orgId: string, appId: string, dashboardId: string) =>
    apiClient.delete(`/apps/${appId}/dashboards/${dashboardId}`).then((r) => r.data),

  publish: (_orgId: string, appId: string, dashboardId: string) =>
    apiClient.post<Dashboard>(`/apps/${appId}/dashboards/${dashboardId}/publish`).then((r) => r.data),

  reorder: (_orgId: string, appId: string, orderedIds: string[]) =>
    apiClient.put(`/apps/${appId}/dashboards/reorder`, { ordered_ids: orderedIds }).then((r) => r.data),

  // AI-generate / refine a custom page's HTML/CSS/JS. Server persists the result
  // into custom_content and returns the updated dashboard. `attachments` are
  // optional images/files (base64, no data: prefix) passed to the model as context.
  generateCustom: (
    appId: string,
    dashboardId: string,
    prompt: string,
    refine = false,
    attachments: CustomPagePromptAttachment[] = [],
  ) =>
    apiClient
      .post<Dashboard>(`/apps/${appId}/dashboards/${dashboardId}/generate`, { prompt, refine, attachments })
      .then((r) => r.data),

  // Streaming variant: invokes onDelta(fullTextSoFar) as the page is written,
  // then resolves with the persisted {html, css, js}. Uses fetch (not axios) for
  // a readable stream; mirrors apiClient's base URL + bearer auth.
  generateCustomStream: async (
    appId: string,
    dashboardId: string,
    prompt: string,
    refine: boolean,
    attachments: CustomPagePromptAttachment[],
    onDelta: (fullText: string) => void,
    signal?: AbortSignal,
    maxTokens?: number,
    planOnly?: boolean,
  ): Promise<{ html: string; css: string; js: string } | { plan: string }> => {
    const base = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'
    const token = localStorage.getItem('pike_token')
    const res = await fetch(`${base}/apps/${appId}/dashboards/${dashboardId}/generate-stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ prompt, refine, attachments, ...(maxTokens ? { max_tokens: maxTokens } : {}), ...(planOnly ? { plan_only: true } : {}) }),
      signal,
    })
    if (!res.ok || !res.body) {
      throw new Error(`Generation request failed (${res.status})`)
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let fullText = ''
    let result: { html: string; css: string; js: string } | { plan: string } | null = null
    let error: string | null = null

    const handleLine = (line: string) => {
      const trimmed = line.trim()
      if (!trimmed) return
      let evt: { type: string; text?: string; content?: any; plan?: string; message?: string }
      try { evt = JSON.parse(trimmed) } catch { return }
      if (evt.type === 'delta' && evt.text) {
        fullText += evt.text
        onDelta(fullText)
      } else if (evt.type === 'done' && evt.plan !== undefined) {
        result = { plan: evt.plan }
      } else if (evt.type === 'done') {
        result = { html: evt.content?.html ?? '', css: evt.content?.css ?? '', js: evt.content?.js ?? '' }
      } else if (evt.type === 'error') {
        error = evt.message ?? 'Generation failed.'
      }
    }

    // eslint-disable-next-line no-constant-condition
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let nl: number
      while ((nl = buffer.indexOf('\n')) !== -1) {
        handleLine(buffer.slice(0, nl))
        buffer = buffer.slice(nl + 1)
      }
    }
    if (buffer) handleLine(buffer)

    if (error) throw new Error(error)
    if (!result) throw new Error('Generation ended unexpectedly.')
    return result
  },
}
