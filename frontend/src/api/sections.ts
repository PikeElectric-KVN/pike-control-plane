import { apiClient } from './client'
import type { Section } from '@/types'
import type { PaginatedResponse } from './client'
import type { CustomPagePromptAttachment } from './reports'

/**
 * Sections API — reusable AI-built UI blocks. Mirrors dashboardsApi: CRUD +
 * publish + a streaming AI generator (identical NDJSON protocol to custom
 * pages, served by the entity-agnostic CustomPageService on the backend).
 */
export const sectionsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Section>>(`/apps/${appId}/sections`)
      .then((r) => r.data.items),

  get: (_orgId: string, _appId: string, sectionId: string) =>
    apiClient.get<Section>(`/sections/${sectionId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: Partial<Section>) =>
    apiClient.post<Section>(`/apps/${appId}/sections`, data).then((r) => r.data),

  update: (_orgId: string, _appId: string, sectionId: string, data: Partial<Section>) =>
    apiClient.patch<Section>(`/sections/${sectionId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, sectionId: string) =>
    apiClient.delete(`/sections/${sectionId}`).then((r) => r.data),

  publish: (_orgId: string, _appId: string, sectionId: string) =>
    apiClient.post<Section>(`/sections/${sectionId}/publish`).then((r) => r.data),

  reorder: (_orgId: string, appId: string, orderedIds: string[]) =>
    apiClient.put(`/apps/${appId}/sections/reorder`, { ordered_ids: orderedIds }).then((r) => r.data),

  // Streaming AI generate/refine. Invokes onDelta(fullTextSoFar) as the section
  // is written, then resolves with the persisted {html, css, js}. Uses fetch
  // (not axios) for a readable stream; mirrors apiClient's base URL + bearer.
  generateStream: async (
    appId: string,
    sectionId: string,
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
    const res = await fetch(`${base}/apps/${appId}/sections/${sectionId}/generate-stream`, {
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
      let evt: { type: string; text?: string; content?: { html?: string; css?: string; js?: string }; plan?: string; message?: string }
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
