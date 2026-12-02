import { useEffect, useMemo, useRef, useState } from 'react'
import { filesFromEvent } from '@/utils/clipboardFiles'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Send, Loader2, MessagesSquare, Trash2, ChevronRight, Paperclip, X, FileText,
  Camera, Mic, Pencil, Copy, Check, Square, History, SquarePen, Maximize2,
  ListChecks, Zap, CheckCircle2, CircleDashed, PlayCircle,
} from 'lucide-react'
import { agentsApi, type AgentAttachment } from '@/api/agents'
import type { Agent } from '@/types/agent'
import { formatRelative } from '@/utils/formatters'
import { SYSTEM_APP_BUILDER_AGENT_ID } from '@/constants/system_agents'
import { useAuthStore } from '@/store/authStore'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { RuntimePicker } from '@/components/RuntimePicker'
import { BuilderModelPicker } from './BuilderModelPicker'
import { useSpeechToText } from '@/hooks/useSpeechToText'
import { cn } from '@/utils/cn'
import { MarkdownText } from '@/components/ui/markdown-text'
import {
  ACCEPTED_MIME, MAX_ATTACHMENT_BYTES, fileToAttachment, readChatMode, writeChatMode,
  buildApprovalMessage, buildContinueMessage, displayUserContent, parsePlan, PLAN_PREFIX,
  type ChatMsg, type ChatMode,
} from './agentChatKit'

export interface AgentChatProps {
  orgId: string
  appId: string
  agentId: string
  /** Already fetched by the host (AgentBuilderPage) — passing it avoids a
   *  second query. Omit it and this component fetches the agent itself. */
  agent?: Agent | null
  /** Dock mode: no card border, tighter padding, shorter helper copy. */
  dense?: boolean
  /** Runtime to run tool calls on. Only surfaced for non-system agents. */
  runtimeId?: string | null
  onRuntimeId?: (id: string | null) => void
  /** Dock only: jump to the full-page builder for this agent. */
  onOpenFullPage?: () => void
  /** Dock only: collapse the host panel. Lives in this header so the narrow
   *  dock shows one header row instead of two. */
  onCollapse?: () => void
  /** Dock only: the screen the user is looking at, e.g. "Pages › Sales".
   *  Prefixed onto the sent message so "change this" has a referent. */
  contextLabel?: string | null
  onDismissContext?: () => void
  /** Fires whenever a reply starts/stops streaming, so a collapsed host (the
   *  dock rail) can show that a build is still running. */
  onBusyChange?: (busy: boolean) => void
}

/** The agent conversation: message list, session history, composer.
 *
 *  Shared by the full-page agent builder and the app-level App Builder dock so
 *  both drive the SAME server-side history — sessions, attributed turns on a
 *  shared agent, attachments, dictation and streaming behave identically.
 */
export function AgentChat({
  orgId, appId, agentId, agent: agentProp, dense = false,
  runtimeId = null, onRuntimeId, onOpenFullPage, onCollapse, contextLabel, onDismissContext,
  onBusyChange,
}: AgentChatProps) {
  const qc = useQueryClient()
  // The App Builder is a system agent whose history is app-level: every member
  // sees the whole conversation, so turns are attributed and clearing it is
  // admin-only (it destroys the team's record of how the app was built).
  const isAppBuilder = agentId === SYSTEM_APP_BUILDER_AGENT_ID
  const isSharedHistory = isAppBuilder
  const currentUserId = useAuthStore((s) => s.user?.id) ?? null
  const { can } = useAppPermissions(appId)
  const canClearHistory = !isSharedHistory || can('agent', 'delete')
  const clearConfirmText = isSharedHistory
    ? 'Clear this conversation for the whole team?\n\nThis agent\'s history is shared with everyone in this app — deleting it removes the team\'s record of how the app was built, for all members. This cannot be undone.'
    : 'Clear your chat history with this agent? This deletes the saved conversation on the server.'
  const clearTitle = !canClearHistory
    ? 'Only an app admin can clear this shared conversation'
    : isSharedHistory
      ? 'Delete this conversation for everyone in the app'
      : 'Delete your saved chat history with this agent'

  const [input, setInput] = useState('')
  const [draftMessages, setDraftMessages] = useState<ChatMsg[]>([])
  const [pendingError, setPendingError] = useState<string | null>(null)
  const [attachments, setAttachments] = useState<AgentAttachment[]>([])
  // Conversation session. On load we default to the most recent conversation
  // (chosen once `sessions` resolves, below) so returning resumes the last chat
  // instead of opening a blank one. `sessionReady` gates history loading until
  // that initial choice is made. null = the legacy pre-sessions conversation.
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [sessionReady, setSessionReady] = useState(false)
  const [showSessions, setShowSessions] = useState(false)

  const { data: fetchedAgent } = useQuery({
    queryKey: ['agent', agentId],
    queryFn: () => agentsApi.get(orgId, appId, agentId),
    enabled: !!agentId && !agentProp,
  })
  const agent = agentProp ?? fetchedAgent
  const isSystem = Boolean(agent?.is_system)

  // Composer mode. Auto runs the request; Plan asks what the agent *would* do
  // and executes nothing until the user approves. Remembered per agent.
  const [mode, setMode] = useState<ChatMode>(() => readChatMode(agentId))
  const changeMode = (next: ChatMode) => { setMode(next); writeChatMode(agentId, next) }

  // The last turn's checkpoint, when it ran out of room. Drives the Continue
  // card; the done/pending prose itself is persisted in the transcript.
  const [pausedTurn, setPausedTurn] = useState<
    { done: string[]; pending: string[]; reason: string | null } | null
  >(null)

  // Live token counter. The real per-token SSE frames are buffered in the
  // network path, so we can't drive it off them in real time. Instead, while a
  // reply generates, it climbs smoothly at a believable generation pace
  // (~_TOKENS_PER_SEC); if real frames DO arrive (un-buffered network) they
  // take over as the floor. On completion we settle on the FINAL reply's exact
  // output count. It's a progress indicator, not a budget — there is no
  // denominator and running long is never an error.
  const [tokensUsed, setTokensUsed] = useState(0)
  const tokenStartRef = useRef(0)        // performance.now() when generation began
  const tokenRealRef = useRef(0)         // highest real streamed output count seen
  const tokenFinalRef = useRef<number | null>(null)  // exact final count (set on done)
  const tokenAnimRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const _TOKENS_PER_SEC = 20             // conservative pace: undershoot, then ease UP to exact (avoids a post-response decrease)
  const stopTokenAnim = () => {
    if (tokenAnimRef.current) { clearInterval(tokenAnimRef.current); tokenAnimRef.current = null }
  }
  const startTokenAnim = () => {
    stopTokenAnim()
    tokenStartRef.current = performance.now()
    tokenRealRef.current = 0
    tokenFinalRef.current = null
    setTokensUsed(0)
    tokenAnimRef.current = setInterval(() => {
      setTokensUsed((prev) => {
        const fin = tokenFinalRef.current
        if (fin !== null) {
          // Reply finished: ease UP to the exact count, then stop. Never go
          // DOWN — the counter is monotonic, so if the paced estimate happened
          // to run ahead we just hold (no visible decrease after the response).
          if (prev >= fin) { stopTokenAnim(); return prev }
          return Math.min(fin, prev + Math.max(1, Math.ceil((fin - prev) * 0.25)))
        }
        // Generating: climb at the estimated pace, never below any real
        // streamed value that arrived.
        const elapsedSec = (performance.now() - tokenStartRef.current) / 1000
        const estimate = Math.floor(elapsedSec * _TOKENS_PER_SEC)
        return Math.max(prev, estimate, tokenRealRef.current)
      })
    }, 30)  // ~33 fps — visibly ticking
  }
  useEffect(() => stopTokenAnim, [])  // clean up on unmount

  const scrollRef = useRef<HTMLDivElement>(null)
  const composerRef = useRef<HTMLTextAreaElement>(null)

  // Auto-expand the composer textarea as the user types (PITAI-581).
  useEffect(() => {
    const el = composerRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [input])
  const fileInputRef = useRef<HTMLInputElement>(null)
  const cameraInputRef = useRef<HTMLInputElement>(null)
  // Aborts the in-flight streaming invoke when the user clicks Stop.
  const abortRef = useRef<AbortController | null>(null)
  const { supported: speechSupported, isRecording, start: startSpeech, stop: stopSpeech } =
    useSpeechToText({ onText: setInput, onError: setPendingError })

  // Held until `sessionReady` so we don't fetch against the wrong (placeholder)
  // session before the most-recent one is resolved below.
  const { data: history = [], isLoading: historyLoading } = useQuery({
    queryKey: ['agent-chat', agentId, sessionId],
    queryFn: () => agentsApi.getChatHistory(orgId, appId, agentId, sessionId),
    enabled: !!agentId && sessionReady,
    staleTime: 5_000,
    // Shared history has no subscription, so a teammate's turn would otherwise
    // never appear. Poll only for the one agent that is actually app-level.
    refetchInterval: isSharedHistory ? 15_000 : false,
  })

  // Past conversations for the History dropdown.
  const { data: sessions = [], isFetched: sessionsFetched } = useQuery({
    queryKey: ['agent-sessions', agentId],
    queryFn: () => agentsApi.listChatSessions(orgId, appId, agentId),
    enabled: !!agentId,
    staleTime: 5_000,
    refetchInterval: isSharedHistory ? 15_000 : false,
  })

  // Reset session state when switching to a different agent so the new agent's
  // conversations are loaded fresh and the previous agent's messages don't bleed in.
  useEffect(() => {
    setSessionId(null)
    setSessionReady(false)
    setDraftMessages([])
    setPausedTurn(null)
    setMode(readChatMode(agentId))
  }, [agentId])

  // Default to the most recent conversation on first load; fall back to a fresh
  // session only when there are no past conversations. Runs once per agent.
  useEffect(() => {
    if (sessionReady || !sessionsFetched) return
    setSessionId(sessions.length > 0 ? sessions[0].session_id : crypto.randomUUID())
    setSessionReady(true)
  }, [sessionReady, sessionsFetched, sessions])

  // Combine persisted history (parsed for tool_calls) with optimistic drafts
  const messages: ChatMsg[] = useMemo(() => {
    const persisted: ChatMsg[] = history.map((m) => {
      // Plan turns are saved like any other, tagged with PLAN_PREFIX. Strip the
      // tag for display; `plan` is narrowed to the last one below, since only an
      // outstanding plan is still approvable.
      const planBody = m.role === 'assistant' ? parsePlan(m.content) : null
      return {
        id: m.id,
        role: m.role,
        content: planBody ?? (m.role === 'user' ? displayUserContent(m.content) : m.content),
        plan: planBody !== null,
        tool_calls: m.tool_calls ?? null,
        // Label only teammates' turns — chipping your own adds noise to what is
        // still, most of the time, a solo conversation.
        authorName: m.user_id && m.user_id !== currentUserId ? m.author_name : null,
      }
    })
    const all = [...persisted, ...draftMessages]
    // A plan is still approvable only while it is the agent's LAST word. Once
    // any assistant turn follows it — the build it was approved for, or a
    // revised plan — the card retires, so Approve can't fire the same build
    // twice.
    const lastPlan = all.map((m) => m.plan === true).lastIndexOf(true)
    const lastAssistant = all.map((m) => m.role === 'assistant').lastIndexOf(true)
    const livePlan = lastPlan === lastAssistant ? lastPlan : -1
    // A superseded plan reads back as a normal message, tag included so the
    // transcript still says it was only ever a proposal.
    return all.map((m, i) => (
      m.plan && i !== livePlan ? { ...m, plan: false, content: `${PLAN_PREFIX}\n${m.content}` } : m
    ))
  }, [history, draftMessages, currentUserId])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages.length])

  const invokeMutation = useMutation({
    // Start the live climb the instant generation begins.
    onMutate: () => { startTokenAnim() },
    // Stream the reply. Real per-token frames are usually buffered in the
    // network path, but if any DO arrive we use them as the floor so the
    // estimate never lags behind reality.
    mutationFn: (vars: { text: string; atts: AgentAttachment[]; planOnly: boolean }) => {
      // Fresh AbortController per send so the Stop button can cancel this turn.
      const controller = new AbortController()
      abortRef.current = controller
      return agentsApi.invokeStream(
        orgId, appId, agentId, vars.text, undefined, vars.atts, runtimeId,
        (_inputTokens, outputTokens) => {
          tokenRealRef.current = Math.max(tokenRealRef.current, outputTokens)
        },
        controller.signal,
        sessionId,
        vars.planOnly,
      )
    },
    onSuccess: (data) => {
      // Settle on the FINAL reply's exact output count; the animation eases to it.
      tokenFinalRef.current = data?.final_output_tokens ?? data?.output_tokens ?? tokenRealRef.current
      qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
      qc.invalidateQueries({ queryKey: ['agent-sessions', agentId] })
      // The App Builder (a system agent) mutates app state via its tools —
      // workflows, tables, dashboards, forms, etc. Its tool calls run
      // server-side, so nothing tells an already-open builder view to refetch.
      // Invalidate everything so edits made this turn show up without a manual
      // refresh. Gated to system agents so ordinary agent chats don't churn.
      // A plan changed nothing, so it skips the app-wide sweep.
      if (isSystem && !data?.plan_only) {
        qc.invalidateQueries()
      }
      setDraftMessages([])
      setAttachments([])
      setPendingError(null)
      // Ran out of room (hop cap, or a reply cut off at the output ceiling).
      // The checkpoint text is already in the transcript; this drives the
      // Continue affordance under it.
      setPausedTurn(
        data?.status === 'paused'
          ? {
              done: data.done_items ?? [],
              pending: data.pending_items ?? [],
              reason: data.pause_reason ?? null,
            }
          : null,
      )
    },
    onError: (err: { name?: string; message?: string }, vars) => {
      stopTokenAnim()
      // A user-initiated Stop aborts the fetch — that's not a real error, so
      // don't surface it; just drop the empty assistant placeholder and keep
      // the turn so far.
      const aborted = err?.name === 'AbortError' || /abort/i.test(err?.message ?? '')
      if (aborted) {
        // The abort disconnects the stream, and the server treats that like any
        // other disconnect: it checkpoints whatever ran. Refetch so the user
        // sees that record instead of optimistic bubbles that would duplicate
        // it, and sweep the app queries — the tools that ran did commit.
        setDraftMessages([])
        if (isSystem && !vars.planOnly) qc.invalidateQueries()
        // The abort reaches us the instant we fire it, but the server only
        // learns of it when the dropped connection registers, and it writes the
        // checkpoint after that. Refetching now would usually race ahead of the
        // row; the second pass is what actually shows it.
        const refetchChat = () => {
          qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
          qc.invalidateQueries({ queryKey: ['agent-sessions', agentId] })
        }
        refetchChat()
        window.setTimeout(refetchChat, 1500)
        return
      }
      setPendingError(err?.message ?? 'Failed to invoke agent.')
      // A failed turn is not an empty one: the loop persists a checkpoint of
      // whatever ran before it died, so refetch instead of keeping the
      // optimistic bubbles — those would duplicate the rows now on the server.
      // If the turn failed before anything was persisted the refetch is a
      // no-op, which is equally truthful: nothing happened.
      setDraftMessages([])
      qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
      qc.invalidateQueries({ queryKey: ['agent-sessions', agentId] })
      // Same reasoning as onSuccess — the App Builder's tools commit as they
      // run, so a turn that died halfway still changed the app, and an open
      // builder view would otherwise keep showing the app as it was.
      if (isSystem && !vars.planOnly) qc.invalidateQueries()
    },
    onSettled: () => { abortRef.current = null },
  })

  const flushMutation = useMutation({
    mutationFn: () => agentsApi.flushChatHistory(orgId, appId, agentId, sessionId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
      qc.invalidateQueries({ queryKey: ['agent-sessions', agentId] })
      setDraftMessages([])
      setPendingError(null)
      setPausedTurn(null)
    },
  })

  // Start a brand-new, empty conversation (fresh session id).
  const newChat = () => {
    if (invokeMutation.isPending) abortRef.current?.abort()
    setSessionId(crypto.randomUUID())
    setDraftMessages([])
    setInput('')
    setAttachments([])
    setPendingError(null)
    setShowSessions(false)
  }

  // Load a past conversation from the History dropdown.
  const loadSession = (sid: string | null) => {
    if (invokeMutation.isPending) abortRef.current?.abort()
    setSessionId(sid)
    setDraftMessages([])
    setPendingError(null)
    setPausedTurn(null)
    setShowSessions(false)
  }

  /** Post one turn: optimistic bubbles, then the streaming invoke. */
  const submit = (text: string, atts: AgentAttachment[], planOnly: boolean) => {
    setPendingError(null)
    setPausedTurn(null)
    const stamp = Date.now()
    const attachmentLabels = atts.map((a) => `📎 ${a.name}`).join('  ')
    const userVisible = [attachmentLabels, text].filter(Boolean).join('\n')
    setDraftMessages((m) => [
      ...m,
      { id: `u-${stamp}`, role: 'user', content: userVisible || '(file attached)' },
      { id: `a-${stamp}`, role: 'assistant', content: '', pending: true },
    ])
    invokeMutation.mutate({ text, atts, planOnly })
  }

  const send = () => {
    const typed = input.trim()
    if ((!typed && attachments.length === 0) || invokeMutation.isPending) return
    // Prefix the screen the user is looking at, so "change this" resolves. The
    // prefix is shown in the chip before sending and in the bubble after, so
    // the transcript never contains text the user didn't see.
    const text = contextLabel ? `On screen: ${contextLabel}\n${typed}` : typed
    setInput('')
    submit(text, attachments, mode === 'plan')
  }

  /** Approve a plan card: run it for real, with the plan itself as the brief.
   *  The approval turn always runs in Auto — and the toggle moves with it, or
   *  the next thing the user types comes back as yet another plan (the toggle
   *  is sticky per agent, so it would stay on Plan for good). */
  const approvePlan = (plan: string) => {
    if (invokeMutation.isPending) return
    changeMode('auto')
    submit(buildApprovalMessage(plan), [], false)
  }

  /** Put a plan back in the composer so the user can amend it before building. */
  const editPlan = (message: ChatMsg) => {
    if (invokeMutation.isPending) return
    setInput(message.content || '')
    setPendingError(null)
    setTimeout(() => composerRef.current?.focus(), 0)
  }

  /** Resume a paused turn. History replay is text-only, so the done/pending
   *  lists are restated in the message rather than referenced. */
  const continueTurn = () => {
    if (invokeMutation.isPending || !pausedTurn) return
    changeMode('auto')  // resuming a build is building, not planning
    submit(buildContinueMessage(pausedTurn.done, pausedTurn.pending), [], false)
  }

  // Edit a previous user message: drop its 📎 attachment-label lines, load the
  // text back into the composer, and (if it was an un-persisted draft, e.g. a
  // message whose send failed) remove it so re-sending doesn't duplicate it.
  // The user tweaks it and hits Run to re-submit.
  const editMessage = (message: ChatMsg) => {
    if (invokeMutation.isPending) return
    const text = (message.content || '')
      .split('\n')
      .filter((line) => !line.trimStart().startsWith('📎'))
      .join('\n')
      .trim()
    setInput(text)
    setPendingError(null)
    const isDraft = typeof message.id === 'string' && message.id.startsWith('u-')
    if (isDraft) setDraftMessages((m) => m.filter((x) => x.id !== message.id))
    setTimeout(() => composerRef.current?.focus(), 0)
  }

  const handleKey = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      send()
    }
  }

  const onPickFiles = async (files: FileList | File[] | null) => {
    if (!files || files.length === 0) return
    setPendingError(null)
    const newOnes: AgentAttachment[] = []
    for (const f of Array.from(files)) {
      if (f.size > MAX_ATTACHMENT_BYTES) {
        setPendingError(`'${f.name}' is too large (${(f.size / 1024 / 1024).toFixed(1)} MB). Max 32 MB.`)
        continue
      }
      newOnes.push(await fileToAttachment(f))
    }
    setAttachments((prev) => [...prev, ...newOnes])
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const removeAttachment = (idx: number) =>
    setAttachments((prev) => prev.filter((_, i) => i !== idx))

  // Report streaming state outward. Kept in an effect (not inside the mutation
  // callbacks) so the host sees the state this render actually drew.
  const busy = invokeMutation.isPending
  useEffect(() => { onBusyChange?.(busy) }, [busy, onBusyChange])

  const clearDisabled =
    flushMutation.isPending
    || !canClearHistory
    || (history.length === 0 && draftMessages.length === 0)

  return (
    <div
      className={cn(
        'flex flex-col min-h-0',
        dense ? 'h-full' : 'rounded-lg border border-border bg-card overflow-hidden',
      )}
    >
      {/* Chat header — model + session controls */}
      <div className={cn(
        'shrink-0 flex items-center gap-2 border-b border-border bg-surface',
        dense ? 'px-2 py-2' : 'px-4 py-2.5',
      )}>
        {!dense && <MessagesSquare className="h-3.5 w-3.5 text-muted-foreground" />}
        <span className="text-xs font-semibold text-foreground">{dense ? 'App Builder' : 'Chat'}</span>
        {/* The App Builder's model is chosen per app and resolved server-side
            (its shared system-agent row can't carry an app's choice, and on
            Foundry the request routes by deployment name, not by `model`).
            Every other agent owns its `model` column, so it just prints. */}
        {isAppBuilder
          ? <BuilderModelPicker appId={appId} />
          : <span className="text-[10px] text-muted-foreground truncate">{agent?.model}</span>}
        <div className="ml-auto flex items-center gap-1">
          {/* History — list past conversations, load one on click */}
          <div className="relative">
            <button
              onClick={() => setShowSessions((v) => !v)}
              title="Conversation history"
              className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <History className="h-3.5 w-3.5" />
            </button>
            {showSessions && (
              <>
                <div className="fixed inset-0 z-10" onClick={() => setShowSessions(false)} />
                <div className="absolute right-0 top-full mt-1 z-20 w-72 max-h-80 overflow-y-auto rounded-md border border-border bg-popover shadow-lg p-1">
                  <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">History</p>
                  {sessions.length === 0 ? (
                    <p className="px-2 py-3 text-center text-[11px] text-muted-foreground italic">No past conversations.</p>
                  ) : sessions.map((s) => (
                    <button
                      key={s.session_id ?? 'legacy'}
                      onClick={() => loadSession(s.session_id)}
                      className={cn(
                        'w-full text-left rounded px-2 py-1.5 hover:bg-accent hover:text-accent-foreground transition-colors',
                        (s.session_id ?? null) === sessionId && 'bg-primary/5',
                      )}
                    >
                      <p className="text-xs text-foreground truncate">{s.title}</p>
                      <p className="text-[10px] text-muted-foreground truncate">
                        {s.message_count} message{s.message_count !== 1 ? 's' : ''} · {formatRelative(s.updated_at)}
                        {/* On a shared agent the list mixes in teammates'
                            conversations, so name whoever started each. */}
                        {s.started_by && s.started_by !== currentUserId && s.started_by_name
                          ? ` · ${s.started_by_name}`
                          : ''}
                      </p>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
          {/* New, empty chat */}
          <button
            onClick={newChat}
            title="New chat"
            className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          >
            <SquarePen className="h-3.5 w-3.5" />
          </button>
          {/* Clear the current conversation */}
          <button
            onClick={() => {
              if (confirm(clearConfirmText)) flushMutation.mutate()
            }}
            disabled={clearDisabled}
            title={clearTitle}
            className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          {onOpenFullPage && (
            <button
              onClick={onOpenFullPage}
              title="Open the full-page builder"
              className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
          {onCollapse && (
            <button
              onClick={onCollapse}
              title="Collapse panel (Ctrl+I)"
              className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Messages */}
      <div
        ref={scrollRef}
        className={cn('flex-1 overflow-y-auto space-y-3 min-h-0', dense ? 'px-3 py-3' : 'px-4 py-4')}
      >
        {historyLoading && (
          <div className="flex items-center justify-center py-6">
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          </div>
        )}
        {!historyLoading && messages.length === 0 && (
          <p className="text-center text-xs text-muted-foreground py-8 italic">
            Ask {agent?.name ?? 'this agent'} something to get started.
          </p>
        )}
        {messages.map((m) => (
          m.plan
            ? (
              <PlanCard
                key={m.id}
                message={m}
                busy={invokeMutation.isPending}
                onApprove={() => approvePlan(m.content)}
                onEdit={() => editPlan(m)}
              />
            )
            : <MessageBubble key={m.id} message={m} onEdit={editMessage} canEdit={!invokeMutation.isPending} />
        ))}
        {pausedTurn && !invokeMutation.isPending && (
          <PausedCard turn={pausedTurn} onContinue={continueTurn} />
        )}
        {pendingError && (
          <p className="text-xs text-destructive px-1">{pendingError}</p>
        )}
      </div>

      {/* Composer */}
      <div className={cn('shrink-0 border-t border-border bg-card', dense ? 'p-2' : 'p-3')}>
        {!isSystem && !dense && onRuntimeId && (
          <div className="mb-2">
            <RuntimePicker
              orgId={orgId}
              value={runtimeId}
              onChange={onRuntimeId}
              label="Run tools on"
              description="Auto = run in-process. Pick a runtime to run this agent's tool calls on that worker."
            />
          </div>
        )}
        {contextLabel && (
          <div className="mb-2 flex items-center gap-1.5 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted-foreground">
            <span className="shrink-0 text-foreground/70">On screen:</span>
            <span className="truncate text-foreground">{contextLabel}</span>
            <button
              type="button"
              onClick={onDismissContext}
              title="Don't send the current screen with this message"
              aria-label="Remove screen context"
              className="ml-auto shrink-0 text-muted-foreground hover:text-destructive"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
        )}
        {attachments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {attachments.map((a, i) => (
              <div
                key={`${a.name}-${i}`}
                className="flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-xs text-foreground"
                title={`${a.type || 'file'} · ${a.name}`}
              >
                <FileText className="h-3 w-3 text-muted-foreground" />
                <span className="max-w-[200px] truncate">{a.name}</span>
                <button
                  type="button"
                  onClick={() => removeAttachment(i)}
                  className="text-muted-foreground hover:text-destructive"
                  aria-label={`Remove ${a.name}`}
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="text-[11px] mb-1.5 flex items-center justify-between gap-2 text-muted-foreground">
          {/* Mode toggle: Auto runs the request, Plan proposes first. */}
          <div className="inline-flex rounded-md border border-border bg-background p-0.5">
            {([
              { id: 'auto' as const, label: 'Auto', icon: Zap, title: 'Run the request straight away' },
              { id: 'plan' as const, label: 'Plan first', icon: ListChecks, title: 'Propose a plan and wait for approval before changing anything' },
            ]).map(({ id, label, icon: Icon, title }) => (
              <button
                key={id}
                type="button"
                onClick={() => changeMode(id)}
                title={title}
                aria-pressed={mode === id}
                className={cn(
                  'flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors',
                  mode === id
                    ? 'bg-primary/10 text-primary font-medium'
                    : 'text-muted-foreground hover:text-foreground',
                )}
              >
                <Icon className="h-3 w-3" />
                {label}
              </button>
            ))}
          </div>
          {tokensUsed > 0 && (
            <span>
              {invokeMutation.isPending ? 'Generating' : 'Tokens'}: {tokensUsed.toLocaleString()}
            </span>
          )}
        </div>
        <div className="flex items-end gap-2">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            className="hidden"
            accept={ACCEPTED_MIME}
            onChange={(e) => onPickFiles(e.target.files)}
          />
          <input
            ref={cameraInputRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={(e) => onPickFiles(e.target.files)}
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={invokeMutation.isPending}
            title="Attach a file (CSV, Excel, PDF, image)"
            className={cn(
              'rounded-md border border-border bg-background text-muted-foreground hover:text-foreground hover:border-primary/40 disabled:opacity-40 disabled:cursor-not-allowed transition-colors',
              dense ? 'px-2 py-2' : 'px-3 py-2.5',
            )}
          >
            <Paperclip className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => cameraInputRef.current?.click()}
            disabled={invokeMutation.isPending}
            title="Take a photo (or pick an image)"
            className={cn(
              'rounded-md border border-border bg-background text-muted-foreground hover:text-foreground hover:border-primary/40 disabled:opacity-40 disabled:cursor-not-allowed transition-colors',
              dense ? 'px-2 py-2' : 'px-3 py-2.5',
            )}
          >
            <Camera className="h-4 w-4" />
          </button>
          {speechSupported && (
            <button
              type="button"
              onClick={() => isRecording ? stopSpeech() : startSpeech(input)}
              disabled={invokeMutation.isPending}
              title={isRecording ? 'Stop dictation' : 'Dictate a message'}
              aria-pressed={isRecording}
              className={cn(
                'rounded-md border transition-colors disabled:opacity-40 disabled:cursor-not-allowed',
                dense ? 'px-2 py-2' : 'px-3 py-2.5',
                isRecording
                  ? 'border-destructive/60 bg-destructive/10 text-destructive animate-pulse'
                  : 'border-border bg-background text-muted-foreground hover:text-foreground hover:border-primary/40',
              )}
            >
              <Mic className="h-4 w-4" />
            </button>
          )}
          <textarea
            ref={composerRef}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKey}
            // A screenshot or file pasted / dropped here attaches like the paperclip.
            onPaste={(e) => {
              const files = filesFromEvent(e)
              if (files.length) { e.preventDefault(); void onPickFiles(files) }
            }}
            onDragOver={(e) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() }}
            onDrop={(e) => {
              const files = filesFromEvent(e)
              if (files.length) { e.preventDefault(); void onPickFiles(files) }
            }}
            placeholder={`Message ${agent?.name ?? 'agent'}…`}
            rows={1}
            className="flex-1 min-w-0 rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/40 resize-none overflow-y-auto min-h-[38px] max-h-[200px]"
          />
          {invokeMutation.isPending ? (
            <button
              onClick={() => abortRef.current?.abort()}
              title="Stop"
              className={cn(
                'rounded-md bg-destructive text-destructive-foreground hover:bg-destructive/90 transition-colors flex items-center gap-2 text-sm font-medium',
                dense ? 'px-2.5 py-2' : 'px-4 py-2.5',
              )}
            >
              <Square className="h-4 w-4 fill-current" />
              {!dense && <span>Stop</span>}
            </button>
          ) : (
            <button
              onClick={send}
              disabled={!input.trim() && attachments.length === 0}
              className={cn(
                'rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-40 disabled:cursor-not-allowed transition-colors flex items-center gap-2 text-sm font-medium',
                dense ? 'px-2.5 py-2' : 'px-4 py-2.5',
              )}
            >
              <Send className="h-4 w-4" />
              {!dense && <span>{mode === 'plan' ? 'Plan' : 'Run'}</span>}
            </button>
          )}
        </div>
        <p className="text-[10px] text-muted-foreground mt-1.5">
          {dense
            ? 'Enter to send · Shift+Enter for newline.'
            : 'Attach a CSV / Excel and the agent will import it as a table · Enter to send · Shift+Enter for newline.'}
        </p>
      </div>
    </div>
  )
}


/** A plan_only reply. Nothing has been created yet — the user approves (build
 *  it verbatim) or edits it back into the composer. */
function PlanCard({ message, busy, onApprove, onEdit }: {
  message: ChatMsg
  busy: boolean
  onApprove: () => void
  onEdit: () => void
}) {
  const plan = (message.content || '').trim()
  return (
    <div className="rounded-lg border border-primary/30 bg-primary/5 px-3 py-2.5">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-primary">
        <ListChecks className="h-3.5 w-3.5" />
        Plan — nothing has been changed yet
      </div>
      {plan ? (
        <div className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-foreground">{plan}</div>
      ) : (
        <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
          The agent replied without a plan. Send the request again, or switch to Auto to build it directly.
        </p>
      )}
      <div className="mt-3 flex items-center gap-2">
        <button
          type="button"
          onClick={onApprove}
          disabled={busy || !plan}
          className="flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        >
          <PlayCircle className="h-3.5 w-3.5" />
          Approve &amp; build
        </button>
        <button
          type="button"
          onClick={onEdit}
          disabled={busy}
          className="flex items-center gap-1.5 rounded-md border border-border bg-background px-3 py-1.5 text-xs font-medium text-foreground hover:border-primary/40 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
        >
          <Pencil className="h-3.5 w-3.5" />
          {plan ? 'Edit plan' : 'Dismiss'}
        </button>
      </div>
    </div>
  )
}

/** The checkpoint shown when a turn ran out of room. The same done/pending text
 *  is already saved in the transcript; this adds the one-click resume. */
function PausedCard({ turn, onContinue }: {
  turn: { done: string[]; pending: string[]; reason: string | null }
  onContinue: () => void
}) {
  const lead = turn.reason === 'max_tokens'
    ? 'The reply ran long and stopped partway.'
    : 'This turn hit its step limit before finishing.'
  return (
    <div className="rounded-lg border border-warning/40 bg-warning/5 px-3 py-2.5">
      <p className="text-[11px] font-semibold uppercase tracking-wide text-foreground/80">
        Paused — {lead} The work so far is saved.
      </p>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        <div>
          <p className="flex items-center gap-1 text-[11px] font-medium text-success">
            <CheckCircle2 className="h-3 w-3" /> Done
          </p>
          {turn.done.length === 0 ? (
            <p className="mt-0.5 text-[11px] italic text-muted-foreground">Nothing recorded.</p>
          ) : (
            <ul className="mt-0.5 space-y-0.5 text-[11px] text-foreground">
              {turn.done.map((d, i) => <li key={i}>• {d}</li>)}
            </ul>
          )}
        </div>
        <div>
          <p className="flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
            <CircleDashed className="h-3 w-3" /> Still to do
          </p>
          {turn.pending.length === 0 ? (
            <p className="mt-0.5 text-[11px] italic text-muted-foreground">Nothing listed.</p>
          ) : (
            <ul className="mt-0.5 space-y-0.5 text-[11px] text-foreground">
              {turn.pending.map((p, i) => <li key={i}>• {p}</li>)}
            </ul>
          )}
        </div>
      </div>
      <button
        type="button"
        onClick={onContinue}
        className="mt-3 flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 transition-colors"
      >
        <PlayCircle className="h-3.5 w-3.5" />
        Continue
      </button>
    </div>
  )
}

function MessageBubble({ message, onEdit, canEdit }: { message: ChatMsg; onEdit?: (m: ChatMsg) => void; canEdit?: boolean }) {
  const isUser = message.role === 'user'
  const toolCalls = (!isUser && message.tool_calls?.length) ? message.tool_calls : null
  // Only finished user messages can be edited + re-submitted (PITAI: agent
  // builder). The pending assistant placeholder and tool replies can't.
  const showEdit = isUser && !message.pending && !!onEdit && canEdit
  // Copy (PITAI-312) — available on any finished user message with text.
  const showCopy = isUser && !message.pending && !!(message.content || '').trim()
  const [copied, setCopied] = useState(false)
  const copy = () => {
    // Copy the message text, dropping 📎 attachment-label lines (matches Edit).
    const text = (message.content || '')
      .split('\n')
      .filter((line) => !line.trimStart().startsWith('📎'))
      .join('\n')
      .trim()
    void navigator.clipboard?.writeText(text).then(
      () => { setCopied(true); setTimeout(() => setCopied(false), 1500) },
      () => {},
    )
  }

  return (
    <div className={cn('group flex items-start gap-1.5', isUser ? 'justify-end' : 'justify-start')}>
      {(showCopy || showEdit) && (
        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-opacity mt-1.5 shrink-0">
          {showCopy && (
            <button
              type="button"
              onClick={copy}
              title={copied ? 'Copied' : 'Copy message'}
              aria-label="Copy message"
              className={cn('transition-colors', copied ? 'text-success' : 'text-muted-foreground hover:text-foreground')}
            >
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            </button>
          )}
          {showEdit && (
            <button
              type="button"
              onClick={() => onEdit!(message)}
              title="Edit & resend"
              aria-label="Edit and resend message"
              className="text-muted-foreground hover:text-foreground"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
      <div className={cn('flex flex-col gap-0.5 max-w-[85%] min-w-0', isUser && 'items-end')}>
      {/* Shared (app-level) agents mix several teammates into one transcript —
          name the ones that aren't you so the conversation stays readable. */}
      {message.authorName && (
        <span className="px-1 text-[10px] font-medium text-muted-foreground truncate max-w-full">
          {message.authorName}
        </span>
      )}
      <div
        className={cn(
          'rounded-lg px-3 py-2 text-sm leading-relaxed',
          isUser
            ? 'bg-primary/15 text-foreground'
            : 'bg-surface border border-border text-foreground',
        )}
      >
        {message.pending ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
        ) : (
          <>
            {message.content
              ? (isUser
                ? <div className="whitespace-pre-wrap">{message.content}</div>
                : <MarkdownText text={message.content} />)
              : <span className="text-muted-foreground italic">(empty response)</span>}
            {toolCalls && (
              <details className="mt-2 text-[11px]">
                <summary className="cursor-pointer text-muted-foreground hover:text-foreground flex items-center gap-1">
                  <ChevronRight className="h-3 w-3" />
                  {toolCalls.length} tool call{toolCalls.length !== 1 ? 's' : ''}
                </summary>
                <div className="mt-1.5 space-y-1.5">
                  {toolCalls.map((tc, i) => (
                    <div
                      key={i}
                      className={cn(
                        'rounded border px-2 py-1.5',
                        tc.error
                          ? 'border-destructive/30 bg-destructive/5'
                          : 'border-border bg-background',
                      )}
                    >
                      <p className="font-mono text-[10px] text-muted-foreground">
                        {tc.tool_name ?? '(unnamed)'}
                      </p>
                      {tc.input && Object.keys(tc.input).length > 0 && (
                        <pre className="mt-0.5 text-[10px] text-foreground/80 overflow-x-auto">
                          {JSON.stringify(tc.input, null, 2)}
                        </pre>
                      )}
                      {tc.error && (
                        <p className="mt-0.5 text-[10px] text-destructive">{tc.error}</p>
                      )}
                    </div>
                  ))}
                </div>
              </details>
            )}
          </>
        )}
      </div>
      </div>
    </div>
  )
}
