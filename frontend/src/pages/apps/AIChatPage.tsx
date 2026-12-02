import { useState, useRef, useEffect, useCallback, useMemo } from 'react'
import { filesFromEvent } from '@/utils/clipboardFiles'
import { useParams } from 'react-router-dom'
import {
  Send, Loader2, ChevronDown, ChevronUp,
  AlertTriangle, CheckCircle2, XCircle, Sparkles, History,
  Paperclip, X, FileText, ImageIcon, Square, Camera, Mic,
  Pencil, Copy, Check, SquarePen, Trash2,
} from 'lucide-react'
import { useSpeechToText } from '@/hooks/useSpeechToText'
import {
  BarChart, Bar, LineChart, Line, PieChart, Pie, Cell,
  XAxis, YAxis, Tooltip, Legend, ResponsiveContainer,
} from 'recharts'
import { aiApi, type AIChatResponse, type AIExecuteResponse, type AIChatHistoryEntry, type AIAttachment } from '@/api/ai'
import { appsApi } from '@/api/apps'
import { tablesApi } from '@/api/tables'
import type { Table } from '@/types'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { PageHeader } from '@/components/ui/page-header'
import { Button } from '@/components/ui/button'
import { formatRelative } from '@/utils/formatters'
import { cn } from '@/utils/cn'
import { MarkdownText } from '@/components/ui/markdown-text'

// ── Constants ─────────────────────────────────────────────────────────────────

const COLORS = ['#6C63FF', '#34D399', '#FBBF24', '#60A5FA', '#F87171', '#A78BFA', '#2DD4BF']

/** Singular form of a table name: "orders" → "order", "companies" → "company" */
function singular(name: string): string {
  const n = name.toLowerCase()
  if (n.endsWith('ies')) return n.slice(0, -3) + 'y'
  if (n.endsWith('ses') || n.endsWith('xes') || n.endsWith('zes')) return n.slice(0, -2)
  if (n.endsWith('s') && !n.endsWith('ss')) return n.slice(0, -1)
  return n
}

function buildSuggestions(tables: Table[]): string[] {
  if (tables.length === 0) return []

  const suggestions: string[] = []
  const [first, second, third] = tables

  // ── Read: count / overview ──────────────────────────────────────────────
  if (tables.length === 1) {
    suggestions.push(`How many ${first.name} are there in total?`)
  } else {
    suggestions.push(`How many records are in each table?`)
  }

  // ── Read: field-aware queries ───────────────────────────────────────────
  for (const table of tables.slice(0, 3)) {
    const fields = table.fields ?? []

    // Status / select breakdown
    const statusField = fields.find(f =>
      (f.field_type === 'select' || f.field_type === 'text') &&
      ['status', 'state', 'stage', 'type', 'category', 'priority'].includes(f.name.toLowerCase())
    )
    if (statusField && suggestions.length < 5) {
      suggestions.push(`Show ${table.name} count grouped by ${statusField.name}`)
    }

    // Number field totals/averages
    const numField = fields.find(f => f.field_type === 'number' && !f.is_system)
    if (numField && suggestions.length < 5) {
      suggestions.push(`What is the total ${numField.name} across all ${table.name}?`)
    }

    // Date field trend
    const dateField = fields.find(f =>
      (f.field_type === 'date' || f.field_type === 'datetime') && !f.is_system
    )
    if (dateField && suggestions.length < 5) {
      suggestions.push(`Show ${table.name} created over time by ${dateField.name}`)
    }
  }

  // ── Read: cross-table (FK relationship) ────────────────────────────────
  if (second) {
    const fkField = second.fields?.find(f =>
      f.name.endsWith('_id') && f.name.replace('_id', '') === singular(first.name)
    )
    if (fkField && suggestions.length < 6) {
      suggestions.push(`Count ${second.name} per ${singular(first.name)}`)
    } else if (suggestions.length < 6) {
      suggestions.push(`Show the most recently added ${second.name}`)
    }
  }

  if (third && suggestions.length < 6) {
    suggestions.push(`List all ${third.name} with the highest record count`)
  }

  // ── Write suggestions ───────────────────────────────────────────────────
  const writeable = tables.find(t => (t.fields?.length ?? 0) > 0) ?? first
  const nameField = writeable.fields?.find(f =>
    ['name', 'title', 'subject', 'label'].includes(f.name.toLowerCase()) && f.field_type === 'text'
  )
  if (nameField && suggestions.length < 7) {
    suggestions.push(`Add a new ${singular(writeable.name)} with ${nameField.name} = "…"`)
  }

  if (suggestions.length < 7) {
    const updateTable = second ?? first
    const updatableField = updateTable.fields?.find(f =>
      ['status', 'priority', 'stage', 'state'].includes(f.name.toLowerCase())
    )
    if (updatableField) {
      suggestions.push(`Update the ${updatableField.name} of a ${singular(updateTable.name)}`)
    }
  }

  return suggestions.slice(0, 6)
}

/** Contextual follow-up suggestions derived from the last AI response */
function buildFollowUpSuggestions(
  lastResponse: AIChatResponse,
  tables: Table[],
  tableMap: Record<string, string>,
): string[] {
  const suggestions: string[] = []
  const sql = lastResponse.sql ?? ''

  // Find which tables were referenced in the last SQL
  const involvedTables = tables.filter(t =>
    sql.toLowerCase().includes(t.physical_table_name.toLowerCase())
  )
  const primaryTable = involvedTables[0]
  if (!primaryTable) return []

  const tName = primaryTable.name
  const tSingular = singular(tName)
  const fields = primaryTable.fields ?? []
  const statusField = fields.find(f =>
    ['status', 'state', 'stage', 'type', 'category', 'priority'].includes(f.name.toLowerCase())
  )
  const numField = fields.find(f => f.field_type === 'number' && !f.is_system)
  const dateField = fields.find(f =>
    (f.field_type === 'date' || f.field_type === 'datetime') && !f.is_system
  )
  const nameField = fields.find(f =>
    ['name', 'title', 'subject', 'label'].includes(f.name.toLowerCase()) && f.field_type === 'text'
  )

  if (lastResponse.intent === 'query') {
    if (statusField) suggestions.push(`Show ${tName} grouped by ${statusField.name}`)
    if (numField) suggestions.push(`What is the total ${numField.name} across all ${tName}?`)
    if (dateField) suggestions.push(`Show ${tName} trend by ${dateField.name}`)
    if (involvedTables[1]) suggestions.push(`Count ${involvedTables[1].name} per ${tSingular}`)
    if (nameField) suggestions.push(`Add a new ${tSingular} with ${nameField.name} = "…"`)
    if (statusField) suggestions.push(`Update the ${statusField.name} of a ${tSingular}`)
  } else if (lastResponse.intent === 'write') {
    suggestions.push(`Show all ${tName}`)
    suggestions.push(`How many ${tName} are there?`)
    if (statusField) suggestions.push(`Show ${tName} grouped by ${statusField.name}`)
    if (numField) suggestions.push(`What is the total ${numField.name} across all ${tName}?`)
    if (nameField) suggestions.push(`Add another ${tSingular} with ${nameField.name} = "…"`)
  }

  // Fall back: show generic app suggestions if nothing resolved
  return suggestions.length > 0 ? suggestions.slice(0, 5) : []
}

/** Return the last AIMessage (with a real response) from the message list */
function lastAiResponse(messages: ChatMessage[]): AIChatResponse | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]
    if (m.role === 'ai' && 'response' in m) return (m as AIMessage).response
  }
  return null
}

const ACTION_LABELS: Record<string, string> = {
  insert: 'inserted',
  update: 'updated',
  delete: 'deleted',
}

// ── Attachment types ──────────────────────────────────────────────────────────

interface Attachment {
  id: string
  name: string
  type: string    // MIME type
  data: string    // base64 content (no prefix)
  dataUrl: string // full data URL for img src
  size: number
}

type AttachmentPreview = { name: string; type: string; dataUrl: string }

// ── Message types ─────────────────────────────────────────────────────────────

type UserMessage = { id: string; role: 'user'; text: string; attachments?: AttachmentPreview[] }
type LoadingMessage = { id: string; role: 'ai'; isLoading: true }
type AIMessage = { id: string; role: 'ai'; response: AIChatResponse; confirmed?: boolean; cancelled?: boolean }
type ConfirmResultMessage = { id: string; role: 'ai'; confirmResult: AIExecuteResponse & { action_type: string } }
type TextResultMessage = { id: string; role: 'ai'; text: string; isResult: true }

type ChatMessage = UserMessage | LoadingMessage | AIMessage | ConfirmResultMessage | TextResultMessage

/** Convert a persisted history entry (newest-first from API) into chat messages */
function historyToMessages(entries: AIChatHistoryEntry[]): ChatMessage[] {
  const msgs: ChatMessage[] = []
  // Reverse so oldest is first
  for (const entry of [...entries].reverse()) {
    msgs.push({ id: `hist-user-${entry.id}`, role: 'user', text: entry.user_message })
    const response: AIChatResponse = {
      ...entry.ai_response,
      chat_history_id: entry.id,
    }
    const aiMsg: AIMessage = {
      id: `hist-ai-${entry.id}`,
      role: 'ai',
      response,
      // Mark writes as already confirmed/cancelled so no buttons show in history
      confirmed: entry.execution_result != null || response.intent === 'write',
      cancelled: response.intent === 'write' && entry.execution_result == null,
    }
    msgs.push(aiMsg)
    // If write was executed, show the result
    if (entry.execution_result) {
      msgs.push({
        id: `hist-exec-${entry.id}`,
        role: 'ai',
        confirmResult: { ...entry.execution_result, action_type: entry.execution_result.action_type },
      } as ConfirmResultMessage)
    }
  }
  return msgs
}

// ── Chart renderer ────────────────────────────────────────────────────────────

/** Inline `style` properties DO resolve `var()`, so one token-based tooltip tracks
 *  all 12 themes — replacing the two hardcoded palettes (one dark, one light) this
 *  used to pick between, which only ever matched two of them. */
const TOOLTIP_STYLE = {
  background: 'hsl(var(--popover))',
  color: 'hsl(var(--popover-foreground))',
  border: '1px solid hsl(var(--border))',
  borderRadius: 8,
  fontSize: 12,
  boxShadow: 'var(--shadow-md)',
}
/** The hover band behind the focused category. */
const TOOLTIP_CURSOR = { fill: 'hsl(var(--muted) / 0.45)' }
/** Recharts writes `tick.fill` as an SVG attribute, which does not resolve `var()`.
 *  `currentColor` does — the chart wrappers below carry `text-muted-foreground`. */
const TICK_STYLE = { fontSize: 11, fill: 'currentColor' }
/** Wrapper class supplying the `currentColor` the axis ticks inherit. */
const CHART_TEXT = 'text-muted-foreground'

/** True when the x-axis values are text labels (names, categories) rather than numbers/dates */
function isCategorical(rows: Record<string, unknown>[], xKey: string): boolean {
  const sample = rows[0]?.[xKey]
  if (sample == null) return false
  if (typeof sample === 'number') return false
  // Treat pure numeric strings as numeric
  if (typeof sample === 'string' && /^\d+(\.\d+)?$/.test(sample)) return false
  return true
}

/** Max character length among all x-axis label values */
function maxLabelLength(rows: Record<string, unknown>[], xKey: string): number {
  return rows.reduce((max, row) => Math.max(max, String(row[xKey] ?? '').length), 0)
}

function ChartRenderer({ response }: { response: AIChatResponse }) {
  const rows = response.rows ?? []
  const columns = response.columns ?? []
  const chartType = response.chart_type
  const xKey = response.x_key ?? columns[0] ?? ''
  const yKeys = (response.y_keys ?? []).length > 0 ? response.y_keys! : columns.filter(c => c !== xKey).slice(0, 3)

  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground py-4 text-center">No data found.</p>
  }

  if (chartType === 'bar') {
    const categorical = isCategorical(rows, xKey)
    const maxLen = maxLabelLength(rows, xKey)

    // Horizontal bars: far better for named categories or long labels
    if (categorical && (maxLen > 10 || rows.length > 6)) {
      // Estimate left margin needed for the longest label (~6px per char, min 60, max 160)
      const leftMargin = Math.min(Math.max(maxLen * 6, 60), 160)
      return (
        <ResponsiveContainer width="100%" height={Math.max(240, rows.length * 32 + 40)} className={CHART_TEXT}>
          <BarChart
            data={rows}
            layout="vertical"
            margin={{ top: 4, right: 24, left: leftMargin, bottom: 4 }}
          >
            <XAxis type="number" tick={TICK_STYLE} tickLine={false} axisLine={false} />
            <YAxis
              type="category"
              dataKey={xKey}
              tick={TICK_STYLE}
              tickLine={false}
              axisLine={false}
              width={leftMargin}
            />
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            {yKeys.map((key, i) => (
              <Bar key={key} dataKey={key} fill={COLORS[i % COLORS.length]} radius={[0, 3, 3, 0]} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      )
    }

    // Vertical bars: good for short labels or numeric/date x-axis
    const needsAngle = maxLen > 8
    return (
      <ResponsiveContainer width="100%" height={260} className={CHART_TEXT}>
        <BarChart data={rows} margin={{ top: 4, right: 16, left: 0, bottom: needsAngle ? 48 : 8 }}>
          <XAxis
            dataKey={xKey}
            tick={{ ...TICK_STYLE, angle: needsAngle ? -35 : 0, textAnchor: needsAngle ? 'end' : 'middle' }}
            tickLine={false}
            axisLine={false}
            interval={0}
          />
          <YAxis tick={TICK_STYLE} tickLine={false} axisLine={false} />
          <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          {yKeys.map((key, i) => (
            <Bar key={key} dataKey={key} fill={COLORS[i % COLORS.length]} radius={[3, 3, 0, 0]} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    )
  }

  if (chartType === 'line') {
    return (
      <ResponsiveContainer width="100%" height={260} className={CHART_TEXT}>
        <LineChart data={rows} margin={{ top: 4, right: 16, left: 0, bottom: 4 }}>
          <XAxis dataKey={xKey} tick={TICK_STYLE} tickLine={false} axisLine={false} />
          <YAxis tick={TICK_STYLE} tickLine={false} axisLine={false} />
          <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
          {yKeys.map((key, i) => (
            <Line key={key} type="monotone" dataKey={key} stroke={COLORS[i % COLORS.length]} strokeWidth={2} dot={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    )
  }

  if (chartType === 'pie') {
    const valueKey = yKeys[0] ?? columns.find(c => c !== xKey) ?? columns[1] ?? ''
    // Recharts' PieLabel callback receives `name?: string` and `percent?:
    // number` post-v3 — coerce defensively so the label still renders even
    // when the legend can't infer either field for an unusual data shape.
    const renderLabel = (props: { name?: string; percent?: number }) =>
      `${props.name ?? ''} ${((props.percent ?? 0) * 100).toFixed(0)}%`
    return (
      <ResponsiveContainer width="100%" height={280} className={CHART_TEXT}>
        <PieChart>
          <Pie
            data={rows}
            dataKey={valueKey}
            nameKey={xKey}
            cx="50%"
            cy="45%"
            outerRadius={100}
            label={renderLabel}
            labelLine={false}
          >
            {rows.map((_, i) => (
              <Cell key={i} fill={COLORS[i % COLORS.length]} />
            ))}
          </Pie>
          <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} />
          <Legend wrapperStyle={{ fontSize: 11 }} />
        </PieChart>
      </ResponsiveContainer>
    )
  }

  // Table fallback
  return (
    <div className="overflow-auto max-h-56 rounded-lg border border-border bg-card">
      <table className="w-full text-xs">
        <thead className="sticky top-0 bg-surface-raised">
          <tr>
            {columns.map(col => (
              <th key={col} className="px-3 py-2 text-left text-muted-foreground font-medium whitespace-nowrap border-b border-border">
                {col}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i} className={i % 2 === 0 ? 'bg-background' : 'bg-surface'}>
              {columns.map(col => (
                <td key={col} className="px-3 py-1.5 text-foreground whitespace-nowrap max-w-[200px] truncate">
                  {String(row[col] ?? '')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ── SQL viewer ────────────────────────────────────────────────────────────────

function toLogicalSql(sql: string, tableMap: Record<string, string>): string {
  let out = sql
  for (const [physical, logical] of Object.entries(tableMap)) {
    // Replace all occurrences, case-insensitively, preserving surrounding context
    out = out.replace(new RegExp(physical, 'gi'), logical)
  }
  return out
}

function SQLViewer({ sql, tableMap }: { sql: string; tableMap: Record<string, string> }) {
  const [open, setOpen] = useState(false)
  const logical = toLogicalSql(sql, tableMap)
  const hasMap = Object.keys(tableMap).length > 0

  return (
    <div>
      <button
        onClick={() => setOpen(v => !v)}
        className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground transition-colors mt-2"
      >
        {open ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
        {open ? 'Hide SQL' : 'View SQL'}
      </button>
      {open && (
        <div className="mt-1.5 space-y-1.5">
          <pre className="text-[11px] text-muted-foreground bg-background rounded-lg p-3 overflow-x-auto border border-border leading-relaxed">
            {logical}
          </pre>
          {hasMap && logical !== sql && (
            <details className="group">
              <summary className="text-[10px] text-muted-foreground/50 hover:text-muted-foreground cursor-pointer list-none flex items-center gap-1">
                <ChevronDown className="h-2.5 w-2.5 group-open:rotate-180 transition-transform" />
                Show physical SQL
              </summary>
              <pre className="mt-1 text-[10px] text-muted-foreground/40 bg-background rounded-lg p-2 overflow-x-auto border border-border/50 leading-relaxed">
                {sql}
              </pre>
            </details>
          )}
        </div>
      )}
    </div>
  )
}

// ── Individual message bubbles ────────────────────────────────────────────────

function AssistantHeader() {
  return (
    <div className="flex items-center gap-1.5 mb-1.5">
      <Sparkles className="h-3 w-3 text-primary/70" />
      <span className="text-[11px] uppercase tracking-wider text-muted-foreground/70 font-medium">Assistant</span>
    </div>
  )
}

function UserBubble({
  text, attachments, onEdit, canEdit,
}: {
  text: string
  attachments?: AttachmentPreview[]
  onEdit?: () => void
  canEdit?: boolean
}) {
  const [copied, setCopied] = useState(false)
  const showCopy = !!text.trim()
  const showEdit = !!onEdit && !!canEdit && !!text.trim()
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(
      () => { setCopied(true); setTimeout(() => setCopied(false), 1500) },
      () => {},
    )
  }
  return (
    <div className="group flex justify-end items-start gap-1.5">
      {(showCopy || showEdit) && (
        <div className="flex items-center gap-1 self-center opacity-0 group-hover:opacity-100 transition-opacity shrink-0">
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
              onClick={onEdit}
              title="Edit & resend"
              aria-label="Edit and resend message"
              className="text-muted-foreground hover:text-foreground"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      )}
      <div className="flex flex-col items-end gap-1.5 max-w-[80%]">
        {attachments && attachments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 justify-end">
            {attachments.map((att, i) => (
              att.type.startsWith('image/') ? (
                <img
                  key={i}
                  src={att.dataUrl}
                  alt={att.name}
                  className="max-h-40 max-w-[240px] rounded-lg object-contain bg-muted/40"
                />
              ) : (
                <div key={i} className="flex items-center gap-1.5 rounded-lg bg-muted/60 px-2.5 py-1.5">
                  <FileText className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                  <span className="text-xs text-foreground max-w-[160px] truncate">{att.name}</span>
                </div>
              )
            ))}
          </div>
        )}
        <div className="rounded-2xl bg-muted/60 px-4 py-2.5 text-sm text-foreground whitespace-pre-wrap leading-relaxed">
          {text}
        </div>
      </div>
    </div>
  )
}

/** Small copy button for an AI text answer (shows on hover of the bubble). */
function CopyTextButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  if (!text.trim()) return null
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(
      () => { setCopied(true); setTimeout(() => setCopied(false), 1500) },
      () => {},
    )
  }
  return (
    <button
      type="button"
      onClick={copy}
      title={copied ? 'Copied' : 'Copy answer'}
      aria-label="Copy answer"
      className={cn(
        'mt-1 inline-flex items-center gap-1 text-[11px] opacity-0 group-hover:opacity-100 transition-opacity',
        copied ? 'text-success' : 'text-muted-foreground hover:text-foreground',
      )}
    >
      {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
      {copied ? 'Copied' : 'Copy'}
    </button>
  )
}

function AILoadingBubble() {
  return (
    <div>
      <AssistantHeader />
      <div className="flex items-center gap-1.5">
        <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
        <span className="text-sm text-muted-foreground">Thinking…</span>
      </div>
    </div>
  )
}

function AIResponseBubble({
  message,
  onConfirm,
  onCancel,
  tableMap,
}: {
  message: AIMessage
  onConfirm: (msg: AIMessage) => void
  onCancel: (msg: AIMessage) => void
  tableMap: Record<string, string>
}) {
  const { response, confirmed, cancelled } = message

  return (
    <div className="group">
      <AssistantHeader />
      <div className="space-y-3 text-sm text-foreground">
        {/* Text intent */}
        {response.intent === 'text' && (
          <div>
            <MarkdownText text={response.response_text ?? response.error ?? 'Something went wrong.'} className="leading-relaxed" />
            {response.response_text && <CopyTextButton text={response.response_text} />}
          </div>
        )}

        {/* Query intent */}
        {response.intent === 'query' && (
          <>
            {response.title && (
              <div className="flex items-baseline justify-between gap-2">
                <p className="font-medium text-foreground">{response.title}</p>
                {!response.error && (
                  <span className="text-[11px] text-muted-foreground shrink-0">
                    {response.row_count ?? 0} row{(response.row_count ?? 0) !== 1 ? 's' : ''}
                  </span>
                )}
              </div>
            )}
            {response.error ? (
              <div className="flex items-start gap-2 rounded-lg bg-destructive/10 border border-destructive/20 px-3 py-2">
                <XCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
                <p className="text-destructive">{response.error}</p>
              </div>
            ) : (
              <ChartRenderer response={response} />
            )}
            {response.sql && <SQLViewer sql={response.sql} tableMap={tableMap} />}
          </>
        )}

        {/* Write intent — confirmation card */}
        {response.intent === 'write' && !confirmed && !cancelled && (
          <div className="space-y-3 rounded-lg border border-border bg-card px-4 py-3">
            <div className="flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-warning shrink-0 mt-0.5" />
              <div className="space-y-0.5">
                <p className="font-medium text-foreground">Action preview</p>
                <p className="text-muted-foreground">{response.preview_text ?? 'This action will modify your data.'}</p>
              </div>
            </div>
            {response.sql && <SQLViewer sql={response.sql} tableMap={tableMap} />}
            <div className="flex items-center justify-end gap-2 pt-1">
              <Button variant="outline" size="sm" onClick={() => onCancel(message)}>
                Cancel
              </Button>
              <Button size="sm" onClick={() => onConfirm(message)}>
                <CheckCircle2 className="h-3.5 w-3.5" />
                Confirm
              </Button>
            </div>
          </div>
        )}

        {/* Write confirmed — waiting (transient) */}
        {response.intent === 'write' && confirmed && !cancelled && (
          <div className="flex items-center gap-2 text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
            Executing…
          </div>
        )}

        {/* Write cancelled */}
        {response.intent === 'write' && cancelled && (
          <p className="text-muted-foreground italic">Action cancelled.</p>
        )}
      </div>
    </div>
  )
}

function ConfirmResultBubble({ result }: { result: ConfirmResultMessage }) {
  const { rows_affected, action_type, error } = result.confirmResult
  return (
    <div>
      <AssistantHeader />
      {error ? (
        <div className="flex items-start gap-2 text-sm">
          <XCircle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
          <p className="text-destructive">{error}</p>
        </div>
      ) : (
        <div className="flex items-center gap-2 text-sm">
          <CheckCircle2 className="h-4 w-4 text-success shrink-0" />
          <p className="text-foreground">
            Done — {rows_affected} record{rows_affected !== 1 ? 's' : ''} {ACTION_LABELS[action_type] ?? action_type}.
          </p>
        </div>
      )}
    </div>
  )
}

function TextResultBubble({ text }: { text: string }) {
  return (
    <div>
      <AssistantHeader />
      <p className="text-sm text-muted-foreground italic">{text}</p>
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

export function AIChatPage({ embedded = false }: { embedded?: boolean } = {}) {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [historyLoaded, setHistoryLoaded] = useState(false)
  const [input, setInput] = useState('')
  const [isLoading, setIsLoading] = useState(false)
  const [attachments, setAttachments] = useState<Attachment[]>([])
  const bottomRef = useRef<HTMLDivElement>(null)
  const textareaRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const cameraInputRef = useRef<HTMLInputElement>(null)
  const abortRef = useRef<AbortController | null>(null)
  const [speechError, setSpeechError] = useState<string | null>(null)
  const { supported: speechSupported, isRecording, start: startSpeech, stop: stopSpeech } =
    useSpeechToText({ onText: setInput, onError: setSpeechError })

  // Conversation session. On load we default to the user's most recent
  // conversation (chosen once `sessions` resolves, below) so returning to the
  // page resumes the last chat instead of opening a blank one. `sessionReady`
  // gates history loading until that initial choice is made. Past sessions are
  // listed in the History dropdown; "New Chat" starts a fresh session.
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [sessionReady, setSessionReady] = useState(false)
  const [showSessions, setShowSessions] = useState(false)

  // Live token counter. The chat is a single non-streaming call, so while a
  // reply generates the count climbs smoothly at a believable pace
  // (~_TOKENS_PER_SEC); on completion it settles on the reply's exact output
  // count. It's a progress indicator, not a budget.
  const [tokensUsed, setTokensUsed] = useState(0)
  const tokenStartRef = useRef(0)
  const tokenFinalRef = useRef<number | null>(null)
  const tokenAnimRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const _TOKENS_PER_SEC = 20
  const stopTokenAnim = useCallback(() => {
    if (tokenAnimRef.current) { clearInterval(tokenAnimRef.current); tokenAnimRef.current = null }
  }, [])
  const startTokenAnim = useCallback(() => {
    stopTokenAnim()
    tokenStartRef.current = performance.now()
    tokenFinalRef.current = null
    setTokensUsed(0)
    tokenAnimRef.current = setInterval(() => {
      setTokensUsed((prev) => {
        const fin = tokenFinalRef.current
        if (fin !== null) {
          if (prev >= fin) { stopTokenAnim(); return prev }
          return Math.min(fin, prev + Math.max(1, Math.ceil((fin - prev) * 0.25)))
        }
        const elapsedSec = (performance.now() - tokenStartRef.current) / 1000
        return Math.max(prev, Math.floor(elapsedSec * _TOKENS_PER_SEC))
      })
    }, 30)
  }, [stopTokenAnim])
  useEffect(() => stopTokenAnim, [stopTokenAnim])

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const suggestions = useMemo(() => buildSuggestions(tables), [tables])

  // physical_table_name → logical display name
  const tableMap = Object.fromEntries(
    tables.map(t => [t.physical_table_name, t.name])
  )

  // Contextual follow-ups based on last AI response; fall back to generic suggestions
  const activeSuggestions = useMemo(() => {
    const last = lastAiResponse(messages)
    if (!last) return suggestions
    const followUps = buildFollowUpSuggestions(last, tables, tableMap)
    return followUps.length > 0 ? followUps : suggestions
  }, [messages, tables, tableMap, suggestions])

  // Persisted history for the *current* session (a fresh session → empty).
  // Held until `sessionReady` so we don't fetch against the wrong (placeholder)
  // session before the most-recent one is resolved below.
  const { data: historyEntries } = useQuery({
    queryKey: ['ai-chat-history', appId, sessionId],
    queryFn: () => aiApi.chatHistory(appId!, sessionId),
    enabled: !!appId && sessionReady,
    staleTime: 5_000,
  })

  // Past conversations for the History dropdown.
  const { data: sessions = [], isFetched: sessionsFetched } = useQuery({
    queryKey: ['ai-chat-sessions', appId],
    queryFn: () => aiApi.chatSessions(appId!),
    enabled: !!appId,
    staleTime: 5_000,
  })

  // Reset session state when navigating to a different app so the new app's
  // conversations are loaded fresh and the previous app's messages don't bleed in.
  useEffect(() => {
    setSessionId(null)
    setSessionReady(false)
    setMessages([])
    setHistoryLoaded(false)
  }, [appId])

  // Default to the most recent conversation on first load; fall back to a fresh
  // session only when the user has no past conversations. Runs once per app.
  useEffect(() => {
    if (sessionReady || !sessionsFetched) return
    setSessionId(sessions.length > 0 ? sessions[0].session_id : crypto.randomUUID())
    setSessionReady(true)
  }, [sessionReady, sessionsFetched, sessions])

  useEffect(() => {
    if (historyEntries && !historyLoaded) {
      setMessages(historyEntries.length > 0 ? historyToMessages(historyEntries) : [])
      setHistoryLoaded(true)
    }
  }, [historyEntries, historyLoaded])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages])

  const loadingId = useRef<string | null>(null)

  const addFiles = useCallback((files: File[]) => {
    for (const file of files) {
      if (file.size > 32 * 1024 * 1024) continue  // skip files > 32 MB (server cap)
      const reader = new FileReader()
      reader.onload = (ev) => {
        const dataUrl = ev.target?.result as string
        const base64 = dataUrl.split(',')[1]
        setAttachments(prev => [
          ...prev,
          { id: crypto.randomUUID(), name: file.name, type: file.type, data: base64, dataUrl, size: file.size },
        ])
      }
      reader.readAsDataURL(file)
    }
  }, [])

  const handleFileSelect = useCallback((e: React.ChangeEvent<HTMLInputElement>) => {
    addFiles(Array.from(e.target.files ?? []))
    e.target.value = ''
  }, [addFiles])

  const removeAttachment = useCallback((id: string) => {
    setAttachments(prev => prev.filter(a => a.id !== id))
  }, [])

  const sendMessage = useCallback(async (text: string) => {
    if ((!text.trim() && attachments.length === 0) || isLoading || !appId) return

    const currentAttachments = attachments
    const userMsgId = crypto.randomUUID()
    const aiMsgId = crypto.randomUUID()
    loadingId.current = aiMsgId

    const attachmentPreviews: AttachmentPreview[] = currentAttachments.map(a => ({
      name: a.name, type: a.type, dataUrl: a.dataUrl,
    }))

    setMessages(prev => [
      ...prev,
      { id: userMsgId, role: 'user', text, attachments: attachmentPreviews },
      { id: aiMsgId, role: 'ai', isLoading: true },
    ])
    setInput('')
    setAttachments([])
    setIsLoading(true)
    startTokenAnim()

    const apiAttachments: AIAttachment[] = currentAttachments.map(a => ({
      name: a.name, type: a.type, data: a.data,
    }))

    const controller = new AbortController()
    abortRef.current = controller

    try {
      const response = await aiApi.chat(
        appId,
        text,
        apiAttachments.length > 0 ? apiAttachments : undefined,
        controller.signal,
        sessionId,
      )
      setMessages(prev =>
        prev.map(m =>
          m.id === aiMsgId
            ? { id: aiMsgId, role: 'ai', response }
            : m
        )
      )
      // Settle the counter on the reply's exact output count.
      tokenFinalRef.current = response.output_tokens ?? 0
      // A new session now has turns — refresh the History dropdown.
      qc.invalidateQueries({ queryKey: ['ai-chat-sessions', appId] })
    } catch (err: unknown) {
      stopTokenAnim()
      const aborted = controller.signal.aborted
        || (err as { code?: string })?.code === 'ERR_CANCELED'
        || (err as { name?: string })?.name === 'CanceledError'
        || (err as { name?: string })?.name === 'AbortError'
      const errMsg = aborted
        ? 'Stopped.'
        : ((err as Error)?.message ?? 'Something went wrong. Please try again.')
      setMessages(prev =>
        prev.map(m =>
          m.id === aiMsgId
            ? { id: aiMsgId, role: 'ai', response: { intent: 'text', response_text: errMsg } }
            : m
        )
      )
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      setIsLoading(false)
    }
  }, [appId, isLoading, attachments, sessionId, startTokenAnim, stopTokenAnim, qc])

  const stopGeneration = useCallback(() => {
    abortRef.current?.abort()
  }, [])

  // Start a brand-new, empty conversation (fresh session id). Reset the view
  // synchronously here (rather than in an effect on sessionId) so the new
  // session's history query repopulates from a clean slate.
  const newChat = useCallback(() => {
    abortRef.current?.abort()
    setSessionId(crypto.randomUUID())
    setMessages([])
    setHistoryLoaded(false)
    setInput('')
    setAttachments([])
    setShowSessions(false)
  }, [])

  // Load a past conversation from the History dropdown.
  const loadSession = useCallback((sid: string | null) => {
    abortRef.current?.abort()
    setSessionId(sid)
    setMessages([])
    setHistoryLoaded(false)
    setShowSessions(false)
  }, [])

  // Clear the current conversation on the server.
  const clearHistory = useCallback(async () => {
    if (!appId) return
    if (!window.confirm('Clear this conversation? This deletes the saved conversation on the server.')) return
    await aiApi.clearChatHistory(appId, sessionId)
    setMessages([])
    qc.invalidateQueries({ queryKey: ['ai-chat-sessions', appId] })
    qc.invalidateQueries({ queryKey: ['ai-chat-history', appId, sessionId] })
  }, [appId, sessionId, qc])

  // Edit a previous user prompt: load its text back into the composer.
  const editMessage = useCallback((text: string) => {
    if (isLoading) return
    setInput(text)
    setTimeout(() => textareaRef.current?.focus(), 0)
  }, [isLoading])

  const handleConfirm = useCallback(async (msg: AIMessage) => {
    if (!appId || !msg.response.sql || !msg.response.action_type) return

    // Mark as confirmed (shows "Executing…")
    setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, confirmed: true } as AIMessage : m))

    const resultId = crypto.randomUUID()
    try {
      const result = await aiApi.execute(
        appId,
        msg.response.sql,
        msg.response.action_type,
        msg.response.chat_history_id,
      )
      setMessages(prev => [
        ...prev,
        { id: resultId, role: 'ai', confirmResult: { ...result, action_type: msg.response.action_type! } } as ConfirmResultMessage,
      ])
    } catch (err: unknown) {
      const errMsg = (err as Error)?.message ?? 'Execute failed.'
      setMessages(prev => [
        ...prev,
        { id: resultId, role: 'ai', confirmResult: { rows_affected: 0, action_type: msg.response.action_type!, error: errMsg } } as ConfirmResultMessage,
      ])
    }
  }, [appId])

  const handleCancel = useCallback((msg: AIMessage) => {
    setMessages(prev => prev.map(m => m.id === msg.id ? { ...m, cancelled: true } as AIMessage : m))
  }, [])

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      sendMessage(input)
    }
  }

  return (
    <div className="flex flex-col h-full min-h-0">
      {!embedded && (
        <div className="px-6 pt-6 pb-3 shrink-0">
          <PageHeader
            title="AI Chat"
            description={app ? `Ask questions or take actions on ${app.name}` : 'Ask questions or take actions on your data'}
          />
        </div>
      )}

      {/* Chat toolbar — history, new chat, clear */}
      <div className="shrink-0 flex items-center px-6 pb-2">
        <div className="ml-auto flex items-center gap-1">
          {/* History — list past conversations, load one on click */}
          <div className="relative">
            <button
              onClick={() => setShowSessions(v => !v)}
              title="Conversation history"
              className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            >
              <History className="h-4 w-4" />
            </button>
            {showSessions && (
              <>
                <div className="fixed inset-0 z-10" onClick={() => setShowSessions(false)} />
                <div className="absolute right-0 top-full mt-1 z-20 w-72 max-h-80 overflow-y-auto rounded-md border border-border bg-popover shadow-lg p-1">
                  <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground">History</p>
                  {sessions.length === 0 ? (
                    <p className="px-2 py-3 text-center text-[11px] text-muted-foreground italic">No past conversations.</p>
                  ) : sessions.map(s => (
                    <button
                      key={s.session_id ?? 'legacy'}
                      onClick={() => loadSession(s.session_id)}
                      className={cn(
                        'w-full text-left rounded px-2 py-1.5 hover:bg-accent hover:text-accent-foreground transition-colors',
                        (s.session_id ?? null) === sessionId && 'bg-primary/5',
                      )}
                    >
                      <p className="text-xs text-foreground truncate">{s.title}</p>
                      <p className="text-[10px] text-muted-foreground">
                        {s.message_count} message{s.message_count !== 1 ? 's' : ''} · {formatRelative(s.updated_at)}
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
            className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          >
            <SquarePen className="h-4 w-4" />
          </button>
          {/* Clear the current conversation */}
          <button
            onClick={clearHistory}
            disabled={messages.length === 0}
            title="Clear this conversation"
            className="p-1.5 rounded-md text-muted-foreground hover:text-destructive hover:bg-destructive/10 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Message list */}
      <div className="flex-1 overflow-y-auto px-6 space-y-6 pb-4">
        {messages.length === 0 && !historyLoaded && (
          <div className="flex items-center justify-center h-32">
            <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
          </div>
        )}

        {messages.length === 0 && historyLoaded && (
          <div className="flex flex-col items-center justify-center h-full gap-6 py-12">
            <div className="rounded-2xl bg-primary/10 p-5">
              <Sparkles className="h-8 w-8 text-primary" />
            </div>
            <div className="text-center space-y-1">
              <p className="text-base font-semibold text-foreground">What would you like to know?</p>
              <p className="text-sm text-muted-foreground">Ask questions about your data or describe an action to take.</p>
            </div>
            <div className="flex flex-wrap justify-center gap-2 max-w-lg">
              {activeSuggestions.map(s => (
                <button
                  key={s}
                  onClick={() => sendMessage(s)}
                  className="rounded-full border border-border px-3 py-1.5 text-xs text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}

        {messages.map(msg => {
          if (msg.role === 'user') {
            return (
              <UserBubble
                key={msg.id}
                text={msg.text}
                attachments={(msg as UserMessage).attachments}
                onEdit={() => editMessage(msg.text)}
                canEdit={!isLoading}
              />
            )
          }
          if ('isLoading' in msg) {
            return <AILoadingBubble key={msg.id} />
          }
          if ('confirmResult' in msg) {
            return <ConfirmResultBubble key={msg.id} result={msg} />
          }
          if ('isResult' in msg) {
            return <TextResultBubble key={msg.id} text={msg.text} />
          }
          return (
            <AIResponseBubble
              key={msg.id}
              message={msg as AIMessage}
              onConfirm={handleConfirm}
              onCancel={handleCancel}
              tableMap={tableMap}
            />
          )
        })}
        <div ref={bottomRef} />
      </div>

      {/* Input bar */}
      <div className="shrink-0 px-6 pb-6 pt-3 border-t border-border bg-background">
        {/* Suggestion chips — shown when input is empty and there are messages */}
        {messages.length > 0 && !input.trim() && activeSuggestions.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-3">
            {activeSuggestions.map(s => (
              <button
                key={s}
                onClick={() => sendMessage(s)}
                disabled={isLoading}
                className="rounded-full border border-border px-3 py-1 text-xs text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors disabled:opacity-40"
              >
                {s}
              </button>
            ))}
          </div>
        )}

        {/* Pending attachment chips */}
        {attachments.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {attachments.map(att => (
              <div key={att.id} className="flex items-center gap-1 rounded-lg border border-border bg-surface px-2 py-1 text-xs text-foreground max-w-[200px]">
                {att.type.startsWith('image/') ? (
                  <ImageIcon className="h-3 w-3 text-muted-foreground shrink-0" />
                ) : (
                  <FileText className="h-3 w-3 text-muted-foreground shrink-0" />
                )}
                <span className="truncate">{att.name}</span>
                <button onClick={() => removeAttachment(att.id)} className="ml-0.5 text-muted-foreground hover:text-foreground shrink-0">
                  <X className="h-3 w-3" />
                </button>
              </div>
            ))}
          </div>
        )}

        {speechError && (
          <p className="text-xs text-destructive mb-2">{speechError}</p>
        )}

        {/* Token counter — progress, not a quota. */}
        {tokensUsed > 0 && (
          <div className="text-[11px] mb-1.5 flex items-center gap-2 text-muted-foreground">
            <span>
              {isLoading ? 'Generating' : 'Tokens'}: {tokensUsed.toLocaleString()}
            </span>
          </div>
        )}
        {/* Composer.
            Mobile: textarea spans the full width on its own row, action
            buttons sit below it in a single strip with the send button
            flushed right via a `flex-1` spacer. Desktop: classic
            [attach][camera][mic][textarea][send] one-row layout, achieved
            with `sm:contents` on the buttons wrapper (so its children
            become siblings of the textarea in the outer flex) plus
            explicit `sm:order-N` to put them back in the right sequence
            regardless of DOM order. */}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
          {/* Hidden file input */}
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept="image/*,.csv,.txt,.pdf,.json,.md,.xlsx"
            className="hidden"
            onChange={handleFileSelect}
          />
          {/* Hidden camera input — on mobile, `capture` opens the camera; on
              desktop it falls back to an image picker. */}
          <input
            ref={cameraInputRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={handleFileSelect}
          />

          {/* Textarea — full-width on mobile (rendered first), middle of
              the row on desktop via sm:order-4. */}
          <div className="w-full relative sm:flex-1 sm:order-4">
            <textarea
              ref={textareaRef}
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              // A screenshot or file pasted / dropped here attaches like the paperclip.
              onPaste={e => {
                const files = filesFromEvent(e)
                if (files.length) { e.preventDefault(); addFiles(files) }
              }}
              onDragOver={e => { if (e.dataTransfer.types.includes('Files')) e.preventDefault() }}
              onDrop={e => {
                const files = filesFromEvent(e)
                if (files.length) { e.preventDefault(); addFiles(files) }
              }}
              placeholder="Ask a question or describe an action… (Enter to send)"
              rows={2}
              className="w-full resize-none rounded-xl border border-border bg-surface px-4 py-3 pr-12 text-sm text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/50 max-h-36 overflow-auto"
              style={{ minHeight: '68px' }}
              onInput={e => {
                const el = e.currentTarget
                el.style.height = 'auto'
                el.style.height = Math.min(Math.max(el.scrollHeight, 68), 144) + 'px'
              }}
            />
          </div>

          {/* Buttons strip. On mobile this is its own flex row beneath the
              textarea; on desktop sm:contents flattens it so the buttons
              become siblings of the textarea in the outer flex. */}
          <div className="flex items-center gap-2 sm:contents">
            {/* Attachment button */}
            <button
              onClick={() => fileInputRef.current?.click()}
              disabled={isLoading}
              title="Attach file"
              className="rounded-xl p-2.5 sm:p-3 border border-border bg-surface text-muted-foreground hover:text-foreground hover:border-primary/40 disabled:opacity-40 transition-colors shrink-0 sm:order-1"
            >
              <Paperclip className="h-4 w-4" />
            </button>
            <button
              onClick={() => cameraInputRef.current?.click()}
              disabled={isLoading}
              title="Take a photo (or pick an image)"
              className="rounded-xl p-2.5 sm:p-3 border border-border bg-surface text-muted-foreground hover:text-foreground hover:border-primary/40 disabled:opacity-40 transition-colors shrink-0 sm:order-2"
            >
              <Camera className="h-4 w-4" />
            </button>
            {speechSupported && (
              <button
                onClick={() => isRecording ? stopSpeech() : startSpeech(input)}
                disabled={isLoading}
                title={isRecording ? 'Stop dictation' : 'Dictate a message'}
                aria-pressed={isRecording}
                className={cn(
                  'rounded-xl p-2.5 sm:p-3 border transition-colors shrink-0 disabled:opacity-40 sm:order-3',
                  isRecording
                    ? 'border-destructive/60 bg-destructive/10 text-destructive animate-pulse'
                    : 'border-border bg-surface text-muted-foreground hover:text-foreground hover:border-primary/40',
                )}
              >
                <Mic className="h-4 w-4" />
              </button>
            )}

            {/* Mobile-only spacer that pushes the send button to the right.
                Hidden on desktop where flex flow already handles spacing. */}
            <div className="flex-1 sm:hidden" />

            <button
              onClick={() => isLoading ? stopGeneration() : sendMessage(input)}
              disabled={!isLoading && !input.trim() && attachments.length === 0}
              title={isLoading ? 'Stop generating' : 'Send'}
              aria-label={isLoading ? 'Stop generating' : 'Send'}
              className={cn(
                'rounded-xl p-2.5 sm:p-3 transition-colors shrink-0 disabled:opacity-40 disabled:cursor-not-allowed sm:order-5',
                isLoading
                  ? 'bg-destructive text-destructive-foreground hover:bg-destructive/90'
                  : 'bg-primary text-primary-foreground hover:bg-primary/90',
              )}
            >
              {isLoading ? (
                <Square className="h-4 w-4 fill-current" />
              ) : (
                <Send className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>
        <p className="text-[11px] text-muted-foreground mt-2 text-center">
          Scoped to this app only · Write actions require confirmation · Max 10 MB per file
        </p>
      </div>
    </div>
  )
}
