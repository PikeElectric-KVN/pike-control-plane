import type { Tool } from './tool'

export interface Agent {
  id: string
  // `app_id` is null for platform system agents (e.g. the App Builder).
  app_id: string | null
  is_system: boolean
  name: string
  description: string | null
  system_prompt: string | null
  model: string
  max_tokens: number
  tools: Tool[]
  created_at: string
  updated_at: string
}

export interface AgentInvokeResponse {
  response: string
  input_tokens: number
  output_tokens: number
  final_output_tokens?: number  // the final reply turn's output tokens
  tokens_used?: number
  // 'paused' = the turn ran out of room (hop cap, or a reply truncated at the
  // output ceiling). Not an error: the work so far is saved and `done_items` /
  // `pending_items` tell the user where it got to so they can ask to continue.
  status?: 'complete' | 'paused'
  pause_reason?: 'hop_limit' | 'max_tokens' | null
  done_items?: string[]
  pending_items?: string[]
  // True when this reply is a plan (plan_only run) rather than executed work.
  plan_only?: boolean
  tool_calls: Array<{
    tool_use_id: string | null
    tool_name: string | null
    input: Record<string, unknown>
    output?: unknown
    error?: string | null
  }>
}
