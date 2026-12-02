import { apiClient } from './client'

export interface AIQueryResult {
  sql: string
  columns: string[]
  rows: Record<string, unknown>[]
  row_count: number
  error: string | null
}

// NOTE: AIBuildResult / AIBuildItem / aiApi.build() were removed when the App
// Builder migrated to a system agent. Use agentsApi.invoke() against
// SYSTEM_APP_BUILDER_AGENT_ID (frontend/src/constants/system_agents.ts).

export interface AIChatResponse {
  intent: 'query' | 'write' | 'text'
  chat_history_id?: string | null
  // query result
  sql?: string | null
  columns?: string[]
  rows?: Record<string, unknown>[]
  row_count?: number
  chart_type?: 'bar' | 'line' | 'pie' | 'table' | null
  x_key?: string | null
  y_keys?: string[]
  title?: string | null
  error?: string | null
  // write preview
  action_type?: 'insert' | 'update' | 'delete' | null
  preview_text?: string | null
  // plain text
  response_text?: string | null
  // token usage for the live counter
  output_tokens?: number | null
}

/** One past AI Chat conversation, for the History dropdown. */
export interface AIChatSession {
  session_id: string | null
  title: string
  message_count: number
  updated_at: string
}

export interface AIExecuteResponse {
  rows_affected: number
  action_type: string
  error: string | null
}

export interface AIChatHistoryEntry {
  id: string
  user_message: string
  ai_response: AIChatResponse
  execution_result: AIExecuteResponse | null
  created_at: string
}

export interface AIAttachment {
  name: string
  type: string  // MIME type
  data: string  // base64-encoded content (no data: prefix)
  preview?: string  // human-readable summary e.g. "150 rows · 8 columns"
}

/** Result of generating or validating a field-assignment formula. */
export interface FormulaResult {
  expression: string
  valid: boolean
  error: string | null
  sample_result: unknown | null
}

/** Metadata for one fillable form field, sent to the voice-fill endpoint so the
 *  LLM can match spoken phrases to fields by label. */
export interface VoiceFieldMeta {
  field_id: string
  label: string
  field_type: string
  options?: string[]
}

export interface ParseVoiceTranscriptResult {
  values: Record<string, string>   // field_id → value
  error?: string | null
}

export const aiApi = {
  query: (appId: string, question: string) =>
    apiClient
      .post<AIQueryResult>(`/apps/${appId}/ai/query`, { question })
      .then((r) => r.data),

  buildHistory: (appId: string) =>
    apiClient
      .get<AIBuildLogEntry[]>(`/apps/${appId}/ai/build-history`)
      .then((r) => r.data),

  chat: (
    appId: string,
    message: string,
    attachments?: AIAttachment[],
    signal?: AbortSignal,
    sessionId?: string | null,
  ) =>
    apiClient
      .post<AIChatResponse>(
        `/apps/${appId}/ai/chat`,
        {
          message,
          attachments: attachments ?? [],
          session_id: sessionId ?? null,
        },
        { signal },
      )
      .then((r) => r.data),

  execute: (appId: string, sql: string, action_type: string, chat_history_id?: string | null) =>
    apiClient
      .post<AIExecuteResponse>(`/apps/${appId}/ai/execute`, { sql, action_type, chat_history_id })
      .then((r) => r.data),

  chatHistory: (appId: string, sessionId?: string | null) =>
    apiClient
      .get<AIChatHistoryEntry[]>(`/apps/${appId}/ai/chat-history`, {
        params: sessionId ? { session_id: sessionId } : {},
      })
      .then((r) => r.data),

  /** Past conversations (sessions) for the History dropdown, newest first. */
  chatSessions: (appId: string) =>
    apiClient
      .get<{ sessions: AIChatSession[] }>(`/apps/${appId}/ai/chat-sessions`)
      .then((r) => r.data.sessions),

  /** Delete this user's AI Chat history for one session. */
  clearChatHistory: (appId: string, sessionId?: string | null) =>
    apiClient
      .delete(`/apps/${appId}/ai/chat-history`, {
        params: sessionId ? { session_id: sessionId } : {},
      })
      .then((r) => r.data),

  generatePythonCode: (
    appId: string,
    prompt: string,
    triggerType?: string,
    tableFields?: string[],
    existingCode?: string,
    history?: Array<{ role: 'user' | 'assistant'; content: string; code?: string }>,
  ) =>
    apiClient
      .post<{ code: string; explanation?: string }>(`/apps/${appId}/ai/generate-python-code`, {
        prompt,
        trigger_type: triggerType ?? null,
        table_fields: tableFields ?? [],
        existing_code: existingCode || null,
        history: history ?? [],
      })
      .then((r) => r.data),

  /** Inline edit — Copilot-style Ctrl+K in the Debug code editor. Returns
   *  just the replacement snippet for the [selectionStart, selectionEnd) range
   *  of `fullCode`. When start === end, the snippet is inserted at the cursor. */
  inlinePythonEdit: (
    appId: string,
    params: {
      prompt: string
      fullCode: string
      selectionStart: number
      selectionEnd: number
      triggerType?: string
      tableFields?: string[]
      context?: 'workflow' | 'tool'
      secretNames?: string[]
      inputSchema?: Record<string, unknown> | null
    },
  ) =>
    apiClient
      .post<{ snippet: string }>(`/apps/${appId}/ai/inline-python`, {
        prompt: params.prompt,
        full_code: params.fullCode,
        selection_start: params.selectionStart,
        selection_end: params.selectionEnd,
        trigger_type: params.triggerType ?? null,
        table_fields: params.tableFields ?? [],
        context: params.context ?? 'workflow',
        secret_names: params.secretNames ?? [],
        input_schema: params.inputSchema ?? null,
      })
      .then((r) => r.data),

  generateValidationSQL: (
    appId: string,
    prompt: string,
    tableFields: { name: string; field_type: string }[],
  ) =>
    apiClient
      .post<{ query: string }>(`/apps/${appId}/ai/generate-validation-sql`, {
        prompt,
        table_fields: tableFields,
      })
      .then((r) => r.data),

  /** Draft a Pike formula expression from a natural-language description and
   *  validate it. Used by the Rules field-assignment editor. */
  generateFormula: (
    appId: string,
    prompt: string,
    tableFields: { name: string; field_type: string }[],
    targetField?: string | null,
  ) =>
    apiClient
      .post<FormulaResult>(`/apps/${appId}/ai/generate-formula`, {
        prompt,
        table_fields: tableFields,
        target_field: targetField ?? null,
      })
      .then((r) => r.data),

  /** Validate a formula expression (no LLM) — gates the rule editor's Save. */
  validateFormula: (
    appId: string,
    expression: string,
    tableFields: { name: string; field_type: string }[],
  ) =>
    apiClient
      .post<FormulaResult>(`/apps/${appId}/ai/validate-formula`, {
        expression,
        table_fields: tableFields,
      })
      .then((r) => r.data),

  /** Iterative chat for refining a validation rule's SQL. Pass the whole
   *  conversation so the model can build on prior drafts; also pass the
   *  SQL currently in the editor so the model knows what's there. */
  validationSqlChat: (
    appId: string,
    body: {
      messages: Array<{ role: 'user' | 'assistant'; content: string }>
      table_fields: { name: string; field_type: string }[]
      current_sql?: string | null
    },
  ) =>
    apiClient
      .post<{ reply: string; extracted_sql: string }>(`/apps/${appId}/ai/validation-sql-chat`, body)
      .then((r) => r.data),

  /** Map a spoken transcript onto form fields (matched by label) → {field_id: value}.
   *  Used by the form-level voice-fill mic. Online-only. */
  parseVoiceTranscript: (
    appId: string,
    transcript: string,
    fields: VoiceFieldMeta[],
  ) =>
    apiClient
      .post<ParseVoiceTranscriptResult>(`/apps/${appId}/ai/parse-voice-transcript`, {
        transcript,
        fields,
      })
      .then((r) => r.data),

  /** Which model the App Builder will send for this app, plus the options.
   *  `current` is resolved server-side through the same call the agent loop
   *  makes, so it is the string really sent — not the shared system-agent
   *  row's seeded `model`, which is wrong on every Azure Foundry app. */
  getBuilderModel: (appId: string) =>
    apiClient.get<BuilderModel>(`/apps/${appId}/ai/builder-model`).then((r) => r.data),

  /** The models every picker (agents, workflow agent steps, App Builder) offers
   *  for this app — live from Anthropic, or the configured Foundry deployments. */
  getAppModels: (appId: string) =>
    apiClient.get<AppModels>(`/apps/${appId}/ai/models`).then((r) => r.data),

  /** Choose the App Builder's model. `null` clears the override and restores
   *  the provider default. Returns the new resolved state. */
  setBuilderModel: (appId: string, model: string | null) =>
    apiClient
      .put<BuilderModel>(`/apps/${appId}/ai/builder-model`, { model })
      .then((r) => r.data),
}

export interface BuilderModel {
  /** 'anthropic' | 'azure' | 'azure_anthropic' — on the azure flavours the
   *  strings below are deployment names, not model ids. */
  provider: string
  current: string
  choices: string[]
  is_override: boolean
}

export interface AIBuildLogEntry {
  id: string
  prompt: string
  summary: Record<string, number> | null
  plan: Record<string, unknown> | null
  created_at: string
}

export interface AppModels {
  provider: 'anthropic' | 'azure' | 'azure_anthropic' | null
  /** anthropic = live from the API · fallback = API unreachable · configured = Foundry deployments */
  source: 'anthropic' | 'fallback' | 'configured' | 'unconfigured'
  /** What "App default" sends (smart tier) and the fast tier. */
  default: string | null
  fast_default: string | null
  choices: Array<{ value: string; label: string }>
  error?: string
}

