/** Non-component half of the agent chat surface.
 *
 *  Lives apart from AgentChat.tsx because `react-refresh/only-export-components`
 *  forbids a component file from exporting anything but components and types.
 *  (Named *Kit rather than agentChat.ts: on a case-insensitive filesystem a
 *  name differing from AgentChat.tsx only in casing trips TS1149.)
 */
import type { AgentAttachment } from '@/api/agents'

/** Composer mode. 'auto' runs the request straight away; 'plan' asks the agent
 *  what it *would* do and executes nothing until the user approves. */
export type ChatMode = 'auto' | 'plan'

const CHAT_MODE_KEY = 'pike.agentChat.mode'

/** The remembered mode for one agent, defaulting to Auto. */
export function readChatMode(agentId: string): ChatMode {
  if (typeof window === 'undefined') return 'auto'
  return window.localStorage.getItem(`${CHAT_MODE_KEY}.${agentId}`) === 'plan' ? 'plan' : 'auto'
}

export function writeChatMode(agentId: string, mode: ChatMode): void {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(`${CHAT_MODE_KEY}.${agentId}`, mode)
}

/** First line the server writes on a plan turn (see PLAN_PREFIX in
 *  agent_loop_service.py). Plans ARE saved to the transcript — otherwise the
 *  agent couldn't see the plan you're refining — and this marks them as
 *  proposals rather than work that happened. */
export const PLAN_PREFIX = '[Plan — proposed, not yet built]'

/** The plan body if `content` is a plan turn, else null. */
export function parsePlan(content: string): string | null {
  if (!content.startsWith(PLAN_PREFIX)) return null
  return content.slice(PLAN_PREFIX.length).trim()
}

/** The message sent when the user approves a plan — the plan itself becomes the
 *  instruction, so the build turn doesn't have to re-derive it. */
export function buildApprovalMessage(plan: string): string {
  return `Build exactly this plan, in order:\n\n${plan}`
}

/** The message sent by a paused turn's Continue button. History replay is
 *  text-only, so restating done/pending here is what lets the next turn pick up
 *  where this one stopped. */
export function buildContinueMessage(done: string[], pending: string[]): string {
  const lines = ['Continue the previous build — do not redo finished work.']
  if (done.length) lines.push('', 'Already done:', ...done.map((d) => `- ${d}`))
  if (pending.length) lines.push('', 'Still pending:', ...pending.map((p) => `- ${p}`))
  lines.push('', 'Start by inspecting the current schema so you pick up from real state.')
  return lines.join('\n')
}

/** Lines the server appends to a saved user message for each file it attached
 *  (`chat_attachments.py`, `html_app_import.py`) so later turns can reach them. */
const ATTACHMENT_MARKER_RE =
  /^\[(?:Attached file|Attached HTML app): (.+?) — (?:file_id|import_id): [0-9a-f-]{36}\]\s*$/

/** A saved user message as the composer showed it: the server's file markers
 *  become `📎 name` lines on top, the typed text below. */
export function displayUserContent(content: string): string {
  const names: string[] = []
  const text: string[] = []
  for (const line of (content || '').split('\n')) {
    const m = ATTACHMENT_MARKER_RE.exec(line.trim())
    if (m) names.push(m[1])
    else text.push(line)
  }
  if (!names.length) return content
  const label = [...new Set(names)].map((n) => `📎 ${n}`).join('  ')
  return [label, text.join('\n').trim()].filter(Boolean).join('\n')
}

export const MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024  // 32 MB per file (server cap)
export const ACCEPTED_MIME = (
  '.csv,.xlsx,.xls,.pdf,.txt,.json,.png,.jpg,.jpeg,.gif,.webp,.html,.htm,' +
  'text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,' +
  'application/pdf,text/plain,text/html,image/png,image/jpeg,image/gif,image/webp'
)

export async function fileToAttachment(file: File): Promise<AgentAttachment> {
  const buf = await file.arrayBuffer()
  const bytes = new Uint8Array(buf)
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return { name: file.name, type: file.type || 'application/octet-stream', data: btoa(binary) }
}

export interface ChatMsg {
  id: string
  role: 'user' | 'assistant'
  content: string
  pending?: boolean
  tool_calls?: Array<{
    tool_name?: string | null
    input?: Record<string, unknown>
    output?: unknown
    error?: string | null
  }> | null
  /** Set only on turns by someone other than the reader, which happens on
   *  shared (app-level) agents like the App Builder. Drives the author chip. */
  authorName?: string | null
  /** A plan reply: rendered as a plan card (Approve & build / Edit plan)
   *  instead of a normal bubble. Only the LAST plan in a transcript gets the
   *  card — older ones are history. */
  plan?: boolean
  /** Set when the turn ran out of room. Rendered as a checkpoint card with the
   *  two lists and a Continue button. */
  paused?: boolean
  pauseReason?: 'hop_limit' | 'max_tokens' | null
  doneItems?: string[]
  pendingItems?: string[]
}
