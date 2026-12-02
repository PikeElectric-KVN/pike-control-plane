import { apiClient } from './client'
import type { Agent, AgentInvokeResponse } from '@/types/agent'
import type { PaginatedResponse } from './client'

// Same base + auth scheme as the axios client, used by the SSE stream below
// (fetch is needed because EventSource is GET-only and can't send a body).
const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? '/api/v1'

export interface AgentAttachment {
  name: string
  type: string  // MIME type
  data: string  // base64-encoded content (no `data:` prefix)
}

export const agentsApi = {
  list: (_orgId: string, appId: string) =>
    // Includes platform system agents + this app's agents; request a full page
    // so app agents aren't paginated behind system ones.
    apiClient.get<PaginatedResponse<Agent>>(`/apps/${appId}/agents`, { params: { limit: 500 } }).then((r) => r.data.items),

  get: (_orgId: string, _appId: string, agentId: string) =>
    apiClient.get<Agent>(`/agents/${agentId}`).then((r) => r.data),

  create: (
    _orgId: string,
    appId: string,
    data: {
      name: string
      description?: string
      system_prompt?: string
      model?: string
      max_tokens?: number
    },
  ) => apiClient.post<Agent>(`/apps/${appId}/agents`, data).then((r) => r.data),

  update: (
    _orgId: string,
    _appId: string,
    agentId: string,
    data: {
      name?: string
      description?: string | null
      system_prompt?: string | null
      model?: string
      max_tokens?: number
    },
  ) => apiClient.patch<Agent>(`/agents/${agentId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, agentId: string) =>
    apiClient.delete(`/agents/${agentId}`).then((r) => r.data),

  setTools: (_orgId: string, _appId: string, agentId: string, toolIds: string[]) =>
    apiClient.put(`/agents/${agentId}/tools`, { tool_ids: toolIds }).then((r) => r.data),

  invoke: (
    _orgId: string,
    appId: string,
    agentId: string,
    input: string,
    extraContext?: Record<string, unknown>,
    attachments?: AgentAttachment[],
    runtimeId?: string | null,
  ) =>
    apiClient
      .post<AgentInvokeResponse>(`/apps/${appId}/agents/${agentId}/invoke`, {
        input,
        extra_context: extraContext,
        attachments: attachments ?? [],
        runtime_id: runtimeId ?? null,
      })
      .then((r) => r.data),

  /**
   * Streaming invoke (Server-Sent Events). Resolves with the final
   * AgentInvokeResponse once the reply completes; calls `onToken(input, output)`
   * repeatedly as the reply streams so the UI counter climbs with REAL output
   * tokens. Rejects on a stream/transport error.
   */
  invokeStream: async (
    _orgId: string,
    appId: string,
    agentId: string,
    input: string,
    extraContext: Record<string, unknown> | undefined,
    attachments: AgentAttachment[] | undefined,
    runtimeId: string | null | undefined,
    onToken: (inputTokens: number, outputTokens: number) => void,
    signal?: AbortSignal,
    sessionId?: string | null,
    planOnly?: boolean,
  ): Promise<AgentInvokeResponse> => {
    const token = localStorage.getItem('pike_token')
    const res = await fetch(`${API_BASE}/apps/${appId}/agents/${agentId}/invoke/stream`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({ input, extra_context: extraContext, attachments: attachments ?? [], runtime_id: runtimeId ?? null, session_id: sessionId ?? null, plan_only: planOnly ?? false }),
      signal,
    })
    if (!res.ok || !res.body) {
      let msg = `Request failed (${res.status})`
      try {
        const j = await res.json()
        msg = j?.error?.message ?? j?.detail ?? msg
      } catch { /* non-JSON body */ }
      throw new Error(msg)
    }

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    let done: AgentInvokeResponse | null = null
    let streamError: string | null = null

    for (;;) {
      const { done: finished, value } = await reader.read()
      if (finished) break
      buffer += decoder.decode(value, { stream: true })
      // SSE frames are separated by a blank line.
      let sep: number
      while ((sep = buffer.indexOf('\n\n')) !== -1) {
        const frame = buffer.slice(0, sep)
        buffer = buffer.slice(sep + 2)
        const dataLine = frame.split('\n').find((l) => l.startsWith('data:'))
        if (!dataLine) continue
        const payload = dataLine.slice(5).trim()
        if (!payload) continue
        let evt: { type?: string; input_tokens?: number; output_tokens?: number; message?: string }
        try { evt = JSON.parse(payload) } catch { continue }
        if (evt.type === 'tokens') {
          onToken(evt.input_tokens ?? 0, evt.output_tokens ?? 0)
        } else if (evt.type === 'done') {
          done = evt as unknown as AgentInvokeResponse
        } else if (evt.type === 'error') {
          streamError = evt.message ?? 'Agent stream error'
        }
      }
    }

    if (streamError) throw new Error(streamError)
    if (!done) throw new Error('Stream ended unexpectedly')
    return done
  },

  getChatHistory: (_orgId: string, appId: string, agentId: string, sessionId?: string | null) =>
    apiClient
      .get<{
        messages: Array<{
          id: string
          role: 'user' | 'assistant'
          content: string
          tool_calls: Array<{ tool_name: string | null; input: Record<string, unknown> }> | null
          input_tokens: number | null
          output_tokens: number | null
          created_at: string
          // Author of the turn. Only varies on shared (app-level) agents like
          // the App Builder, where the transcript mixes several teammates.
          user_id: string | null
          author_name: string | null
        }>
      }>(`/apps/${appId}/agents/${agentId}/chat`, { params: sessionId ? { session_id: sessionId } : {} })
      .then((r) => r.data.messages),

  flushChatHistory: (_orgId: string, appId: string, agentId: string, sessionId?: string | null) =>
    apiClient.delete(`/apps/${appId}/agents/${agentId}/chat`, { params: sessionId ? { session_id: sessionId } : {} }).then((r) => r.data),

  /** List the past conversations (sessions) with this agent, newest first. On a
   *  shared agent this includes conversations teammates started, hence
   *  `started_by_name`. */
  listChatSessions: (_orgId: string, appId: string, agentId: string) =>
    apiClient
      .get<{
        sessions: Array<{
          session_id: string | null
          title: string
          message_count: number
          updated_at: string
          started_by: string | null
          started_by_name: string | null
        }>
      }>(`/apps/${appId}/agents/${agentId}/sessions`)
      .then((r) => r.data.sessions),
}
