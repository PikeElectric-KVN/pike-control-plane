import { useEffect, useRef, useState } from 'react'
import { filesFromEvent } from '@/utils/clipboardFiles'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Send, Loader2, Sparkles, Trash2, Paperclip, X, FileText, Camera, Mic, AlertCircle } from 'lucide-react'
import { agentsApi, type AgentAttachment } from '@/api/agents'
import { useSpeechToText } from '@/hooks/useSpeechToText'
import { cn } from '@/utils/cn'
import { MarkdownText } from '@/components/ui/markdown-text'
import { displayUserContent } from '@/components/agents/agentChatKit'

interface ChatMsg {
  id: string
  role: 'user' | 'assistant'
  content: string
  pending?: boolean
}

interface Props {
  orgId: string
  appId: string
  /** May be empty on a widget whose author never picked an agent — the widget
   *  says so instead of rendering a chat box that fails on the first message. */
  agentId: string
  /** Builder-locked runtime for this agent widget (null = Auto/in-process).
   * Baked into the page at publish time; end users cannot change it. */
  runtimeId?: string | null
}

const MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024  // 32 MB per file (server cap)
const ACCEPTED_MIME = (
  '.csv,.xlsx,.xls,.pdf,.txt,.json,.png,.jpg,.jpeg,.gif,.webp,' +
  'text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,' +
  'application/pdf,text/plain,image/png,image/jpeg,image/gif,image/webp'
)

/** The composer's inline tools: ghost icons inside the field, not bordered
 *  boxes beside it. Shared so the mic's recording state only has to override
 *  the colours. */
const ICON_BTN =
  'rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground ' +
  'disabled:opacity-40 disabled:cursor-not-allowed'

async function fileToAttachment(file: File): Promise<AgentAttachment> {
  const buf = await file.arrayBuffer()
  // Convert to base64 in chunks to avoid call-stack overflow on big files.
  const bytes = new Uint8Array(buf)
  let binary = ''
  const chunk = 0x8000
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return { name: file.name, type: file.type || 'application/octet-stream', data: btoa(binary) }
}

/** Embedded chat surface for an agent — used inside dashboard/page widgets and the published portal. */
export function AgentChatWidget({ orgId, appId, agentId, runtimeId = null }: Props) {
  const qc = useQueryClient()
  const [input, setInput] = useState('')
  const [draftMessages, setDraftMessages] = useState<ChatMsg[]>([])
  const [pendingError, setPendingError] = useState<string | null>(null)
  const [attachments, setAttachments] = useState<AgentAttachment[]>([])
  const scrollRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const cameraInputRef = useRef<HTMLInputElement>(null)
  const { supported: speechSupported, isRecording, start: startSpeech, stop: stopSpeech } =
    useSpeechToText({
      onText: setInput,
      onError: setPendingError,
    })

  const { data: agent, isError: agentMissing } = useQuery({
    queryKey: ['agent', agentId],
    queryFn: () => agentsApi.get(orgId, appId, agentId),
    enabled: !!agentId,
    // A deleted or cross-app agent is a configuration problem, not a flaky
    // network — retrying three times just delays the message by ten seconds.
    retry: false,
  })

  const { data: history = [], isLoading } = useQuery({
    queryKey: ['agent-chat', agentId],
    queryFn: () => agentsApi.getChatHistory(orgId, appId, agentId),
    // No point asking for the history of an agent that isn't there — it would
    // be a second 404 behind the one already being reported.
    enabled: !!agentId && !agentMissing,
    staleTime: 5_000,
  })

  // Combine persisted history with optimistic draft messages while a turn is in-flight
  const messages: ChatMsg[] = [
    ...history.map((m) => ({
      id: m.id, role: m.role,
      content: m.role === 'user' ? displayUserContent(m.content) : m.content,
    })),
    ...draftMessages,
  ]

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages.length])

  const invokeMutation = useMutation({
    mutationFn: (vars: { text: string; atts: AgentAttachment[] }) =>
      agentsApi.invoke(orgId, appId, agentId, vars.text, undefined, vars.atts, runtimeId),
    onSuccess: () => {
      // Re-fetch the canonical persisted history; clear local drafts
      qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
      setDraftMessages([])
      setAttachments([])
      setPendingError(null)
    },
    onError: (err: { message?: string }) => {
      setPendingError(err?.message ?? 'Failed to invoke agent.')
      // Drop the optimistic assistant placeholder; keep the user message visible
      setDraftMessages((m) => m.filter((x) => x.role === 'user'))
    },
  })

  const flushMutation = useMutation({
    mutationFn: () => agentsApi.flushChatHistory(orgId, appId, agentId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['agent-chat', agentId] })
      setDraftMessages([])
      setPendingError(null)
    },
  })

  const send = () => {
    const text = input.trim()
    if ((!text && attachments.length === 0) || invokeMutation.isPending) return
    setInput('')
    setPendingError(null)
    const attachmentLabels = attachments.map((a) => `📎 ${a.name}`).join('  ')
    const userVisible = [attachmentLabels, text].filter(Boolean).join('\n')
    setDraftMessages((m) => [
      ...m,
      { id: `u-${Date.now()}`, role: 'user', content: userVisible || '(file attached)' },
      { id: `a-${Date.now()}`, role: 'assistant', content: '', pending: true },
    ])
    invokeMutation.mutate({ text, atts: attachments })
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

  const toggleMic = () => {
    if (isRecording) stopSpeech()
    else startSpeech(input)
  }

  // Nothing to talk to. Both cases used to render a full chat box that answered
  // a bare red "Not Found" on the first message, which tells the person looking
  // at the page nothing about what is actually wrong or who can fix it.
  if (!agentId || agentMissing) {
    return (
      <div className="flex flex-1 min-h-[220px] h-full items-center justify-center p-6">
        <div className="max-w-xs text-center">
          <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-full bg-muted">
            <Sparkles className="h-5 w-5 text-muted-foreground" />
          </div>
          <p className="text-sm font-medium text-foreground">
            {agentId ? 'This agent is no longer available' : 'No agent connected'}
          </p>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            {agentId
              ? 'It may have been deleted, or it belongs to another app. '
              : 'This widget was added without one. '}
            Edit the page, remove this widget, and add it again from the
            builder's Agents list.
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className="flex flex-col flex-1 min-h-[320px] h-full bg-card">
      {/* Header — name + flush button */}
      <div className="shrink-0 flex items-center gap-2.5 px-3 py-2.5 border-b border-border bg-surface">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary/10">
          <Sparkles className="h-3.5 w-3.5 text-primary" />
        </span>
        <span className="min-w-0">
          <span className="block text-sm font-semibold text-foreground truncate leading-tight">
            {agent?.name ?? 'Agent'}
          </span>
          {agent?.model && (
            <span className="block text-[10px] text-muted-foreground truncate leading-tight">
              {agent.model}
            </span>
          )}
        </span>
        <button
          onClick={() => {
            if (confirm('Clear chat history with this agent?')) flushMutation.mutate()
          }}
          disabled={flushMutation.isPending || (history.length === 0 && draftMessages.length === 0)}
          title="Clear chat history"
          className="ml-auto p-1.5 rounded-md text-muted-foreground hover:text-destructive hover:bg-destructive/10 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </div>

      {/* Messages */}
      <div ref={scrollRef} className="flex-1 overflow-y-auto px-3 py-3 space-y-3 min-h-0">
        {isLoading && (
          <div className="flex items-center justify-center py-6">
            <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
          </div>
        )}
        {!isLoading && messages.length === 0 && (
          <div className="flex h-full flex-col items-center justify-center gap-1 py-8 text-center">
            <Sparkles className="h-5 w-5 text-muted-foreground/60" />
            <p className="text-sm text-foreground">Ask {agent?.name ?? 'this agent'} anything</p>
            <p className="text-xs text-muted-foreground">
              It answers from this app's data.
            </p>
          </div>
        )}
        {messages.map((m) => (
          <div key={m.id} className={cn('flex', m.role === 'user' ? 'justify-end' : 'justify-start')}>
            <div
              className={cn(
                'px-3.5 py-2 max-w-[85%] text-sm leading-relaxed whitespace-pre-wrap break-words',
                // One squared-off corner on the sender's side is what makes a
                // stack of bubbles read as a conversation rather than a list.
                m.role === 'user'
                  ? 'rounded-2xl rounded-br-sm bg-primary text-primary-foreground'
                  : 'rounded-2xl rounded-bl-sm bg-surface border border-border text-foreground',
              )}
            >
              {m.pending ? (
                <span className="flex items-center gap-1 py-1" aria-label="Thinking">
                  {[0, 150, 300].map((d) => (
                    <span
                      key={d}
                      className="h-1.5 w-1.5 rounded-full bg-muted-foreground/60 animate-bounce"
                      style={{ animationDelay: `${d}ms` }}
                    />
                  ))}
                </span>
              ) : !m.content ? (
                <span className="text-muted-foreground italic">(empty response)</span>
              ) : m.role === 'user' ? (
                m.content
              ) : (
                <MarkdownText text={m.content} className="whitespace-normal" />
              )}
            </div>
          </div>
        ))}
        {pendingError && (
          <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2">
            <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-destructive" />
            <p className="text-xs leading-relaxed text-destructive">{pendingError}</p>
          </div>
        )}
      </div>

      {/* Composer */}
      <div className="shrink-0 border-t border-border p-2 bg-card">
        {attachments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {attachments.map((a, i) => (
              <div
                key={`${a.name}-${i}`}
                className="flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-xs text-foreground"
                title={`${a.type || 'file'} · ${a.name}`}
              >
                <FileText className="h-3 w-3 text-muted-foreground" />
                <span className="max-w-[160px] truncate">{a.name}</span>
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
        {/* One bordered field holding the textarea and its tools, rather than a
            row of four separate boxes — the buttons read as belonging to the
            message instead of competing with it. */}
        <div className="rounded-xl border border-border bg-background transition-shadow focus-within:ring-2 focus-within:ring-primary/30">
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
            // `capture` triggers the device camera on mobile; ignored on desktop,
            // where the input falls back to a standard image picker.
            capture="environment"
            className="hidden"
            onChange={(e) => onPickFiles(e.target.files)}
          />
          <textarea
            ref={inputRef}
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
            rows={2}
            className="w-full bg-transparent px-3 pt-2.5 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none resize-none"
          />
          <div className="flex items-center gap-0.5 px-2 pb-2">
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={invokeMutation.isPending}
              title="Attach a file — a CSV or Excel sheet is imported as a table"
              className={ICON_BTN}
            >
              <Paperclip className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => cameraInputRef.current?.click()}
              disabled={invokeMutation.isPending}
              title="Take a photo (or pick an image)"
              className={ICON_BTN}
            >
              <Camera className="h-4 w-4" />
            </button>
            {speechSupported && (
              <button
                type="button"
                onClick={toggleMic}
                disabled={invokeMutation.isPending}
                title={isRecording ? 'Stop dictation' : 'Dictate a message'}
                aria-pressed={isRecording}
                className={cn(
                  ICON_BTN,
                  isRecording && 'bg-destructive/10 text-destructive hover:text-destructive animate-pulse',
                )}
              >
                <Mic className="h-4 w-4" />
              </button>
            )}
            <span className="ml-2 hidden truncate text-[10px] text-muted-foreground sm:block">
              Enter to send · Shift+Enter for a newline
            </span>
            <button
              onClick={send}
              disabled={(!input.trim() && attachments.length === 0) || invokeMutation.isPending}
              title="Send"
              className="ml-auto flex h-8 w-8 items-center justify-center rounded-full bg-primary text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {invokeMutation.isPending
                ? <Loader2 className="h-4 w-4 animate-spin" />
                : <Send className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
