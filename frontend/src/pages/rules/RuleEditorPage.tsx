import { useEffect, useRef, useState } from 'react'
import { KNOWN_TOKENS, findUnknownTokens } from '@/utils/defaults'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useTheme } from 'next-themes'
import { ArrowLeft, Save, CheckCircle2, Shield, Play, AlertCircle, Sparkles, Plus, Trash2, Loader2 } from 'lucide-react'
import CodeMirror from '@uiw/react-codemirror'
import { dracula } from '@uiw/codemirror-theme-dracula'
import { sql } from '@codemirror/lang-sql'
import { json as jsonLang } from '@codemirror/lang-json'
import { rulesApi, type RuleSeverity, type RuleKind, type RulePreviewResponse } from '@/api/rules'
import { tablesApi } from '@/api/tables'
import { viewsApi, type ViewRecord, type ViewRunResult } from '@/api/views'
import { rolesApi } from '@/api/roles'
import { aiApi } from '@/api/ai'
import { cn } from '@/utils/cn'
import { ConditionTreeBuilder } from '@/components/rules/ConditionTreeBuilder'
import type { ConditionTree } from '@/api/rules'
import { Input, Textarea } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { useAppPermissions } from '@/hooks/useAppPermissions'

const LIGHT_THEMES = new Set(['light', 'lavender', 'sky', 'sage', 'blush', 'sand'])

const SEVERITY_OPTIONS: Array<{ value: RuleSeverity; label: string }> = [
  { value: 'error', label: 'Error — blocks save' },
  { value: 'warning', label: 'Warning — surfaces but allows save' },
  { value: 'info', label: 'Info — informational only' },
]

const KIND_OPTIONS: Array<{ value: RuleKind; label: string; help: string }> = [
  {
    value: 'validation',
    label: 'Validation',
    help: 'SQL predicate that returns rows when something is wrong. Bound rules block save on failure (for error severity).',
  },
  {
    value: 'default',
    label: 'Default value',
    help: 'Writes a value into the bound field when it\'s empty/missing. Supports {{record.col}}, {{user_id}}, {{now}}, {{today}}, {{uuid}} tokens.',
  },
  {
    value: 'visibility',
    label: 'Visibility',
    help: 'Shows or hides the bound field as the user types. Evaluated in the browser using a structured predicate (no SQL).',
  },
  {
    value: 'formula',
    label: 'Formula',
    help: 'Reusable Pike formula expression. When bound to a formula-type column, replaces the column\'s own formula at evaluation time.',
  },
]

const VISIBILITY_OPERATORS: Array<{ value: 'eq' | 'neq' | 'not_empty' | 'empty'; label: string }> = [
  { value: 'eq', label: 'equals' },
  { value: 'neq', label: 'does not equal' },
  { value: 'not_empty', label: 'is not empty' },
  { value: 'empty', label: 'is empty' },
]

// Field types whose values arrive as strings — referencing one directly in an
// arithmetic formula (e.g. `{qty} * {cost}`) fails, so the user needs the
// option to cast it with NUMBER(...) when building the expression.
const TEXT_FIELD_TYPES = new Set([
  'text', 'string', 'varchar', 'char', 'textarea', 'email', 'url', 'phone',
  'single_select', 'multi_select', 'lookup',
])
const isTextType = (t?: string) => TEXT_FIELD_TYPES.has((t || '').toLowerCase())

// Append a formula token to an expression, inserting a separating space only
// when one is needed (not right after an opening paren/brace or whitespace).
const appendToken = (current: string, token: string): string => {
  const c = current ?? ''
  if (!c.trim()) return token
  return /[\s({]$/.test(c) ? c + token : c + ' ' + token
}

type InserterField = { id: string; name: string; label?: string | null; field_type: string }

/**
 * Dropdown that inserts a `{field}` reference into a formula expression. For
 * Text-typed columns it also offers an "as number" action that inserts
 * `NUMBER({field})` — giving the author an explicit way to convert a string
 * field so it can be used in arithmetic.
 */
function FieldTokenInserter({ fields, onInsert }: { fields: InserterField[]; onInsert: (token: string) => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])
  if (fields.length === 0) return null
  return (
    <div className="relative shrink-0" ref={ref}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1"
        title="Insert a field reference. Text fields can be converted to a number."
      >
        <Plus className="h-3 w-3" /> Field
      </button>
      {open && (
        <div className="absolute z-30 mt-1 right-0 w-72 max-h-60 overflow-y-auto rounded-md border border-border bg-surface shadow-lg p-1">
          {fields.map((f) => {
            const text = isTextType(f.field_type)
            return (
              <div key={f.id} className="flex items-center justify-between gap-2 px-2 py-1 rounded hover:bg-muted/40">
                <button
                  type="button"
                  onClick={() => { onInsert(`{${f.name}}`); setOpen(false) }}
                  className="flex-1 text-left text-xs truncate"
                  title={`Insert {${f.name}}`}
                >
                  <span className="font-mono">{f.label || f.name}</span>
                  <span className="ml-1.5 text-[10px] text-muted-foreground">{f.field_type}</span>
                </button>
                {text && (
                  <button
                    type="button"
                    onClick={() => { onInsert(`NUMBER({${f.name}})`); setOpen(false) }}
                    className="shrink-0 px-1.5 py-0.5 rounded border border-primary/40 bg-primary/10 text-[10px] text-primary hover:bg-primary/20"
                    title={`Convert this Text field to a number: NUMBER({${f.name}})`}
                  >
                    as number
                  </button>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ── AI chat panel (iterative SQL refinement) ──────────────────────────────

interface ChatMsg { role: 'user' | 'assistant'; content: string; extracted_sql?: string }

function AiChatPanel({
  appId, currentSql, tableFields, onApply, onClose,
}: {
  appId: string
  currentSql: string
  tableFields: Array<{ name: string; field_type: string }>
  onApply: (sql: string) => void
  onClose: () => void
}) {
  const [messages, setMessages] = useState<ChatMsg[]>([])
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const scrollRef = useRef<HTMLDivElement | null>(null)

  const chatMutation = useMutation({
    mutationFn: (nextUser: string) => {
      const convo: ChatMsg[] = [...messages, { role: 'user', content: nextUser }]
      return aiApi.validationSqlChat(appId, {
        messages: convo.map((m) => ({ role: m.role, content: m.content })),
        table_fields: tableFields,
        current_sql: currentSql,
      })
    },
    onSuccess: (r, nextUser) => {
      setMessages((prev) => [
        ...prev,
        { role: 'user', content: nextUser },
        { role: 'assistant', content: r.reply, extracted_sql: r.extracted_sql || undefined },
      ])
      setDraft('')
      setError(null)
      // Keep the latest turn visible.
      requestAnimationFrame(() => {
        if (scrollRef.current) scrollRef.current.scrollTop = scrollRef.current.scrollHeight
      })
    },
    onError: (e: { response?: { data?: { detail?: string } }; message?: string }) => {
      setError(e?.response?.data?.detail ?? e?.message ?? 'AI request failed.')
    },
  })

  const send = () => {
    const text = draft.trim()
    if (!text) return
    setError(null)
    chatMutation.mutate(text)
  }

  return (
    <div className="rounded-md border border-primary/30 bg-primary/5 flex flex-col max-h-[480px]">
      <div className="flex items-center justify-between px-3 py-2 border-b border-primary/20">
        <p className="text-[11px] font-semibold uppercase tracking-widest text-primary flex items-center gap-1.5">
          <Sparkles className="h-3 w-3" />
          AI assistant — iterative
        </p>
        <div className="flex items-center gap-2">
          {messages.length > 0 && (
            <button
              type="button"
              onClick={() => { setMessages([]); setError(null) }}
              className="text-[10px] text-muted-foreground hover:text-foreground"
              title="Clear conversation"
            >
              Reset
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="text-[10px] text-muted-foreground hover:text-foreground"
          >
            Close
          </button>
        </div>
      </div>

      <div ref={scrollRef} className="flex-1 overflow-y-auto px-3 py-2 space-y-2 min-h-[120px]">
        {messages.length === 0 && (
          <p className="text-[11px] text-muted-foreground italic">
            Ask for SQL ("prevent duplicate emails"), iterate ("also exclude soft-deleted rows"),
            or get explanations ("what does the HAVING clause do here?"). The current editor SQL
            is sent as context so the assistant builds on it.
          </p>
        )}
        {messages.map((m, i) => (
          <div
            key={i}
            className={`rounded-md px-2.5 py-1.5 text-[11px] ${
              m.role === 'user'
                ? 'bg-background border border-border'
                : 'bg-card border border-primary/20'
            }`}
          >
            <p className="text-[9px] uppercase tracking-widest text-muted-foreground mb-1">
              {m.role}
            </p>
            <p className="whitespace-pre-wrap text-foreground">{m.content}</p>
            {m.role === 'assistant' && m.extracted_sql && (
              <button
                type="button"
                onClick={() => onApply(m.extracted_sql!)}
                className="mt-1.5 inline-flex items-center gap-1 px-2 py-0.5 rounded border border-primary/40 bg-primary/10 text-[10px] text-primary hover:bg-primary/20"
                title="Replace the editor SQL with this draft"
              >
                <Sparkles className="h-2.5 w-2.5" />
                Apply to editor
              </button>
            )}
          </div>
        ))}
        {chatMutation.isPending && (
          <p className="text-[11px] text-muted-foreground italic">Thinking…</p>
        )}
        {error && <p className="text-[11px] text-destructive">{error}</p>}
      </div>

      <div className="border-t border-primary/20 p-2 flex items-end gap-2">
        <Textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send() }
          }}
          placeholder={messages.length === 0
            ? 'Describe the rule or ask a question… (Cmd/Ctrl+Enter to send)'
            : 'Refine, explain, or ask anything…'}
          rows={2}
        />
        <button
          type="button"
          onClick={send}
          disabled={!draft.trim() || chatMutation.isPending}
          className="px-3 py-2 rounded bg-primary text-primary-foreground text-xs font-medium hover:bg-primary/90 disabled:opacity-50 shrink-0"
        >
          {chatMutation.isPending ? '…' : 'Send'}
        </button>
      </div>
    </div>
  )
}

function ShowViolators({
  scopeTable, result, error, onRun,
}: {
  ruleId: string
  scopeTable: string
  result: { scanned: number; capped: boolean; violator_count: number; sampled: Array<Record<string, unknown>> } | null
  error: string | null
  onRun: () => void
}) {
  return (
    <div className="rounded-lg border border-border bg-surface p-3 space-y-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Existing data</p>
        <button
          type="button"
          onClick={onRun}
          className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1"
        >
          <Play className="h-3 w-3" />
          Show violators in {scopeTable}
        </button>
      </div>
      {error && (
        <p className="text-[11px] text-destructive">{error}</p>
      )}
      {result && result.violator_count === 0 && (
        <p className="text-[11px] text-success">
          ✓ All {result.scanned.toLocaleString()} scanned rows pass this rule.
        </p>
      )}
      {result && result.violator_count > 0 && (
        <div className="space-y-1.5">
          <p className="text-[11px] text-warning">
            <strong>{result.violator_count.toLocaleString()}</strong> of {result.scanned.toLocaleString()} rows
            {result.capped && ' (scan was capped)'} currently fail. Sample:
          </p>
          <div className="max-h-48 overflow-y-auto rounded border border-border bg-background/50">
            <table className="w-full text-[11px]">
              <tbody>
                {result.sampled.slice(0, 20).map((row, i) => (
                  <tr key={i} className="border-b border-border/40 last:border-b-0">
                    <td className="p-1.5 font-mono text-muted-foreground align-top">
                      {String(row.id ?? '').slice(0, 8)}
                    </td>
                    <td className="p-1.5">
                      {Object.entries(row).filter(([k]) => k !== 'id').slice(0, 4).map(([k, v]) => (
                        <span key={k} className="mr-3">
                          <span className="text-muted-foreground">{k}:</span> {String(v ?? '')}
                        </span>
                      ))}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

// Pick a reusable SQL View (from the Views page) as the rule's SQL source,
// with a read-only preview of the view's query and a Run button that executes
// it. Replaces hand-writing SQL in the rule editor.
function ViewSqlPicker({
  views, viewId, onChange, canEdit, scopeFields, paramColumn, onParamColumnChange,
}: {
  views: ViewRecord[]
  viewId: string | null
  onChange: (id: string | null) => void
  canEdit: boolean
  scopeFields: { name: string }[]
  paramColumn: string | null
  onParamColumnChange: (col: string | null) => void
}) {
  const [result, setResult] = useState<ViewRunResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const selected = views.find((v) => v.id === viewId) ?? null
  // A `{}` placeholder is filled per-record from the assigned column; the raw
  // "Preview" here can't run such a view (no record), so we point the author to
  // Run Preview (which fills it from the sample record).
  const hasPlaceholder = !!selected && selected.sql_query.includes('{}')
  const run = useMutation({
    mutationFn: () => viewsApi.runSaved(viewId!),
    onSuccess: (r) => { setResult(r); setError(r.error ?? null) },
    onError: (e: { response?: { data?: { detail?: string } }; message?: string }) => {
      setResult(null)
      setError(e?.response?.data?.detail ?? e?.message ?? 'Preview failed.')
    },
  })
  // The parent remounts this via `key={viewId}` so preview state resets when
  // the selected view changes — no clear-on-change effect needed.

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">SQL View</label>
        <select
          value={viewId ?? ''}
          onChange={(e) => onChange(e.target.value || null)}
          disabled={!canEdit}
          className="flex-1 h-8 text-sm bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
        >
          <option value="">— none (write inline SQL below) —</option>
          {views.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
        </select>
      </div>
      {views.length === 0 && (
        <p className="text-[11px] text-muted-foreground italic">
          No saved SQL views yet — create one on the Views page, then pick it here.
        </p>
      )}
      {selected && (
        <div className="space-y-2">
          <pre className="text-[11px] text-muted-foreground bg-background rounded border border-border p-2 overflow-x-auto max-h-32 leading-relaxed">{selected.sql_query}</pre>
          {/* Assign the {} placeholder to a record column. */}
          {hasPlaceholder && (
            <div className="flex items-center gap-2">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">Fill {'{}'} with column</label>
              <select
                value={paramColumn ?? ''}
                onChange={(e) => onParamColumnChange(e.target.value || null)}
                disabled={!canEdit}
                className="flex-1 h-8 text-sm bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              >
                <option value="">— pick a column —</option>
                {scopeFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
              </select>
            </div>
          )}
          {hasPlaceholder && !paramColumn && (
            <p className="text-[11px] text-warning">Assign a column to the {'{}'} placeholder so it fills with each record’s value.</p>
          )}
          {hasPlaceholder ? (
            <p className="text-[11px] text-muted-foreground">
              This view uses {'{}'} — use <strong>Run Preview</strong> below to test it with the sample record.
            </p>
          ) : canEdit && (
            <button
              onClick={() => run.mutate()}
              disabled={run.isPending}
              className="inline-flex items-center gap-1 text-xs px-2 py-1 rounded border border-border text-muted-foreground hover:text-foreground disabled:opacity-50 transition-colors"
            >
              <Play className="h-3 w-3" /> {run.isPending ? 'Running…' : 'Preview'}
            </button>
          )}
          {error && <p className="text-[11px] text-destructive">{error}</p>}
          {result && !error && (
            // A view used as a formula must return exactly one column (the
            // per-row scalar). Flag multi-column results so the author fixes
            // the SELECT before binding it.
            result.columns.length === 1 ? (
              <p className="text-[11px] text-success">✓ Returns a single value — valid as a formula.</p>
            ) : (
              <p className="text-[11px] text-warning">⚠ Returns {result.columns.length} columns — a formula view must return exactly one column. The first column would be used.</p>
            )
          )}
          {result && !error && (
            <div className="rounded border border-border overflow-auto max-h-56 text-xs">
              <table className="w-full">
                <thead className="sticky top-0 bg-surface-raised">
                  <tr>
                    {result.columns.map((c) => (
                      <th key={c} className="px-2 py-1 text-left font-medium text-muted-foreground whitespace-nowrap border-b border-border font-mono">{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.slice(0, 25).map((row, i) => (
                    <tr key={i} className={i % 2 ? 'bg-surface' : 'bg-background'}>
                      {result.columns.map((c) => (
                        <td key={c} className="px-2 py-1 text-foreground whitespace-nowrap max-w-[200px] truncate">{String(row[c] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="px-2 py-1 text-[10px] text-muted-foreground border-t border-border bg-surface-raised">
                {result.row_count} row{result.row_count !== 1 ? 's' : ''}{result.rows.length > 25 ? ' · showing first 25' : ''}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

export function RuleEditorPage() {
  const { orgId, appId, ruleId } = useParams<{ orgId: string; appId: string; ruleId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { resolvedTheme } = useTheme()
  const { can } = useAppPermissions(appId)
  const canEdit = can('rule', 'edit')

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [kind, setKind] = useState<RuleKind>('validation')
  const [severity, setSeverity] = useState<RuleSeverity>('error')
  const [predicateSql, setPredicateSql] = useState('')
  const [defaultValueTemplate, setDefaultValueTemplate] = useState('')
  // Visibility-kind predicate. field_id is the *Table Field id* (Field.id),
  // not the form-specific FormField id — that's what makes the rule
  // portable across forms (the evaluator looks up each form's FormField
  // by its underlying field_id and reads the current value).
  const [visField, setVisField] = useState('')
  const [visOperator, setVisOperator] = useState<'eq' | 'neq' | 'not_empty' | 'empty'>('eq')
  const [visValue, setVisValue] = useState('')
  // Formula-kind SQL escape hatch — for cross-table / aggregate cases
  // that the simple `{col} + {col}` syntax can't express. Server-side
  // evaluator follows in a subsequent change; today this stores only.
  const [formulaSql, setFormulaSql] = useState('')
  // Single-expression formula, applied to the column the rule is bound to.
  // Field assignments below win when both are set.
  const [formulaExpression, setFormulaExpression] = useState('')
  // Multi-target formula assignments — lets one formula-kind rule compute
  // several derived columns in one firing.
  const [formulaSet, setFormulaSet] = useState<Array<{ field: string; expression: string }>>([])
  // Multi-field default assignment + shared condition tree.
  const [defaultSet, setDefaultSet] = useState<Array<{ field: string; value: string }>>([])
  // Which default-value input the token chips insert into: an assignment row
  // index, or 'single' for the single-value template.
  const [tokenTarget, setTokenTarget] = useState<number | 'single'>('single')
  const insertToken = (token: string) => {
    if (tokenTarget === 'single') setDefaultValueTemplate((v) => v + token)
    else setDefaultSet((prev) => prev.map((x, i) => (i === tokenTarget ? { ...x, value: x.value + token } : x)))
  }
  const unknownDefaultTokens = [
    ...findUnknownTokens(defaultValueTemplate),
    ...defaultSet.flatMap((e) => findUnknownTokens(e.value)),
  ]
  const [conditionTree, setConditionTree] = useState<ConditionTree | null>(null)
  // Visibility multi-target: extra field ids (besides the bound one) the
  // hide/show action applies to.
  const [visTargets, setVisTargets] = useState<string[]>([])
  // Validation: structured no-SQL predicate (server-evaluated). When set,
  // wins over predicate_sql.
  const [structuredPredicate, setStructuredPredicate] = useState<ConditionTree | null>(null)
  const [predicateMode, setPredicateMode] = useState<'structured' | 'sql'>('structured')
  // Optional folder (grouping key in the rules list).
  const [folder, setFolder] = useState('')
  // Show-violators panel state.
  const [violators, setViolators] = useState<{
    scanned: number; capped: boolean; violator_count: number; sampled: Array<Record<string, unknown>>
  } | null>(null)
  const [violatorsError, setViolatorsError] = useState<string | null>(null)
  // AI Assist for predicate SQL (validation-kind rules only). Opens a
  // small composer above the SQL editor where the user describes the
  // rule in plain English; the AI drafts SQL and replaces the editor
  // content. Uses the same /generate-validation-sql endpoint the legacy
  // ValidationRulesModal calls.
  const [showAiAssist, setShowAiAssist] = useState(false)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiError, setAiError] = useState<string | null>(null)
  // Per-assignment-row validity (gates Save) + the open AI composer row.
  const [formulaValidity, setFormulaValidity] = useState<Record<number, { valid: boolean; error?: string | null; checking?: boolean }>>({})
  const [aiRow, setAiRow] = useState<number | null>(null)
  const [aiRowPrompt, setAiRowPrompt] = useState('')
  const [aiRowError, setAiRowError] = useState<string | null>(null)
  const [aiRowBusy, setAiRowBusy] = useState(false)
  const [errorTemplate, setErrorTemplate] = useState('')
  const [paramsSchemaText, setParamsSchemaText] = useState('')
  const [tableId, setTableId] = useState<string | null>(null)
  // Optional link to a reusable SQL View that sources the rule's SQL.
  const [viewId, setViewId] = useState<string | null>(null)
  // Record column that fills the linked view's `{}` placeholder.
  const [viewParamColumn, setViewParamColumn] = useState<string | null>(null)
  const [paramsSchemaError, setParamsSchemaError] = useState<string | null>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)

  const [previewRecordJson, setPreviewRecordJson] = useState('{}')
  const [previewParamsJson, setPreviewParamsJson] = useState('{}')

  // Seed `previewRecordJson` from the scope table's columns so the user
  // doesn't have to remember field names + types. System audit columns
  // (id, created_at, …) are skipped — they're not interesting for testing
  // predicates and the predicate normally operates on user-editable values.
  const generateSampleRecord = () => {
    const SYSTEM_COLS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by', 'created_on', 'updated_on'])
    const fields = scopeTable?.fields ?? []
    const sample: Record<string, unknown> = {}
    const today = new Date().toISOString().slice(0, 10)
    for (const f of fields) {
      if (SYSTEM_COLS.has(f.name.toLowerCase())) continue
      const t = (f.field_type || '').toLowerCase()
      if (['integer', 'int', 'number', 'decimal', 'float', 'currency', 'money'].includes(t)) {
        sample[f.name] = 0
      } else if (['boolean', 'checkbox', 'bool'].includes(t)) {
        sample[f.name] = false
      } else if (t === 'date') {
        sample[f.name] = today
      } else if (['datetime', 'timestamp', 'timestamptz'].includes(t)) {
        sample[f.name] = new Date().toISOString()
      } else if (['json', 'jsonb'].includes(t)) {
        sample[f.name] = {}
      } else if (['relation', 'foreign_key', 'lookup', 'uuid', 'user'].includes(t)) {
        sample[f.name] = ''
      } else {
        // text / email / url / phone / single_select / multi_select / fallback
        sample[f.name] = ''
      }
    }
    setPreviewRecordJson(JSON.stringify(sample, null, 2))
  }
  const [previewResult, setPreviewResult] = useState<RulePreviewResponse | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)

  const { data: rule } = useQuery({
    queryKey: ['rule', ruleId],
    queryFn: () => rulesApi.get(ruleId!),
    enabled: !!ruleId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // Reusable SQL Views (the /views page) the rule can reference instead of
  // hand-written SQL.
  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  const { data: appRoles = [] } = useQuery({
    queryKey: ['roles', orgId, appId],
    queryFn: () => rolesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  const roleChoices = appRoles.map((r) => ({ value: r.id, label: r.name }))

  useEffect(() => {
    if (!rule) return
    setName(rule.name)
    setDescription(rule.description ?? '')
    setKind(rule.kind ?? 'validation')
    setSeverity(rule.severity)
    setPredicateSql(rule.predicate_sql ?? '')
    setDefaultValueTemplate(rule.default_value_template ?? '')
    setErrorTemplate(rule.error_message_template ?? '')
    setParamsSchemaText(rule.params_schema ? JSON.stringify(rule.params_schema, null, 2) : '')
    setTableId(rule.table_id)
    setViewId(rule.view_id ?? null)
    setViewParamColumn(rule.view_param_column ?? null)
    const pj = rule.predicate_json
    setVisField(pj?.field_id ?? '')
    setVisOperator((pj?.operator as 'eq' | 'neq' | 'not_empty' | 'empty') ?? 'eq')
    setVisValue(pj?.value ?? '')
    setFormulaSql(rule.formula_sql ?? '')
    setFormulaExpression(rule.formula_expression ?? '')
    setFormulaSet(rule.formula_set_json ?? [])
    setDefaultSet(Array.isArray(rule.default_set_json) ? rule.default_set_json : [])
    setConditionTree(rule.condition_json ?? null)
    setVisTargets(Array.isArray(rule.targets_json) ? rule.targets_json : [])
    setStructuredPredicate(rule.structured_predicate_json ?? null)
    // Auto-detect editor mode: if structured predicate exists, show that;
    // else if predicate_sql exists, show SQL; default to structured.
    setPredicateMode(rule.structured_predicate_json ? 'structured' : (rule.predicate_sql ? 'sql' : 'structured'))
    setFolder(rule.folder ?? '')
  }, [rule])

  // Resolve the scope-table's fields so the visibility editor can show a
  // dropdown of columns rather than asking for raw UUIDs. Falls back to a
  // text input when no scope table is set.
  const { data: scopeTable } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId!, tableId!),
    enabled: !!orgId && !!tableId,
  })

  const updateMutation = useMutation({
    mutationFn: (data: Parameters<typeof rulesApi.update>[1]) => rulesApi.update(ruleId!, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rule', ruleId] })
      qc.invalidateQueries({ queryKey: ['rules', appId] })
      setSavedAt(Date.now())
    },
  })

  // The AI needs the scope table's fields to ground the SQL it drafts.
  const aiAssistMutation = useMutation({
    mutationFn: () =>
      aiApi.generateValidationSQL(
        appId!,
        aiPrompt.trim(),
        (scopeTable?.fields ?? []).map((f) => ({ name: f.name, field_type: f.field_type })),
      ),
    onSuccess: (r) => {
      setPredicateSql(r.query)
      setShowAiAssist(false)
      setAiPrompt('')
      setAiError(null)
    },
    onError: (e: { response?: { data?: { detail?: string } }; message?: string }) => {
      setAiError(e?.response?.data?.detail ?? e?.message ?? 'AI assist failed.')
    },
  })

  const runAiAssist = () => {
    if (!aiPrompt.trim()) return
    if (!appId) { setAiError('Missing app id.'); return }
    if (!scopeTable) {
      setAiError('Pick a scope table (left panel) so the AI knows which columns are available.')
      return
    }
    setAiError(null)
    aiAssistMutation.mutate()
  }

  // Columns available to the formula, grounded from the scope table.
  const formulaFields = (scopeTable?.fields ?? []).map((f) => ({ name: f.name, field_type: f.field_type }))

  // Validate each field-assignment expression (debounced) so Save is gated on
  // correctness. Empty expressions are flagged locally; non-empty ones are
  // checked server-side (syntax + field refs + sample eval).
  const exprKey = JSON.stringify(formulaSet.map((e) => e.expression))
  useEffect(() => {
    if (kind !== 'formula' || !appId) { setFormulaValidity({}); return }
    let cancelled = false
    const t = setTimeout(async () => {
      const out: Record<number, { valid: boolean; error?: string | null }> = {}
      await Promise.all(formulaSet.map(async (e, idx) => {
        if (!e.expression.trim()) { out[idx] = { valid: false, error: 'Expression is empty.' }; return }
        try {
          const r = await aiApi.validateFormula(appId, e.expression, formulaFields)
          out[idx] = { valid: r.valid, error: r.error }
        } catch {
          out[idx] = { valid: true }  // never block Save on a transient validate failure
        }
      }))
      if (!cancelled) setFormulaValidity(out)
    }, 500)
    return () => { cancelled = true; clearTimeout(t) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, appId, exprKey, scopeTable?.id])

  // Ask AI to draft the expression for one assignment row, then validate it.
  const runRowAi = async (idx: number) => {
    if (!aiRowPrompt.trim() || !appId) return
    if (!scopeTable) { setAiRowError('Pick a scope table (left panel) so the AI knows the columns.'); return }
    setAiRowBusy(true); setAiRowError(null)
    try {
      const r = await aiApi.generateFormula(appId, aiRowPrompt.trim(), formulaFields, formulaSet[idx]?.field || null)
      setFormulaSet((prev) => prev.map((x, i) => (i === idx ? { ...x, expression: r.expression } : x)))
      setFormulaValidity((prev) => ({ ...prev, [idx]: { valid: r.valid, error: r.error } }))
      if (r.valid) { setAiRow(null); setAiRowPrompt('') }
      else setAiRowError(r.error ?? 'Generated formula is invalid — refine your description.')
    } catch (e: unknown) {
      const err = e as { response?: { data?: { detail?: string } }; message?: string }
      setAiRowError(err?.response?.data?.detail ?? err?.message ?? 'AI generation failed.')
    } finally {
      setAiRowBusy(false)
    }
  }

  // Save is blocked while any assignment that has a target or an expression
  // fails validation. (Validation is async; before it runs nothing blocks.)
  const formulaBlocked = kind === 'formula' && formulaSet.some(
    (e, idx) => (e.field || e.expression.trim()) && formulaValidity[idx]?.valid === false,
  )

  const previewMutation = useMutation({
    mutationFn: (data: Parameters<typeof rulesApi.preview>[1]) => rulesApi.preview(ruleId!, data),
    onSuccess: (r) => { setPreviewResult(r); setPreviewError(null) },
    onError: (e: { response?: { data?: { detail?: string } }; message?: string }) => {
      setPreviewResult(null)
      setPreviewError(e?.response?.data?.detail ?? e?.message ?? 'Preview failed.')
    },
  })

  const handleSave = () => {
    let parsedSchema: Record<string, unknown> | null = null
    if (paramsSchemaText.trim()) {
      try {
        parsedSchema = JSON.parse(paramsSchemaText)
        setParamsSchemaError(null)
      } catch {
        setParamsSchemaError('Params schema must be valid JSON.')
        return
      }
    }
    updateMutation.mutate({
      name: name.trim() || rule?.name,
      description: description || null,
      kind,
      severity,
      // '' (not null) clears a saved template — null means "leave unchanged".
      default_value_template: kind === 'default' ? defaultValueTemplate.trim() : null,
      predicate_json: kind === 'visibility'
        ? { field_id: visField.trim(), operator: visOperator, value: visValue }
        : null,
      // The single expression shown in the editor. Saving it back (rather than
      // '' as this once did) keeps a rule's formula when it was written that
      // way — by the App Builder or before field assignments existed. '' (not
      // null) clears it; null means "leave unchanged" in update_rule. Field
      // assignments take precedence at evaluation time, so a leftover
      // expression can no longer override them.
      formula_expression: kind === 'formula' ? formulaExpression.trim() : null,
      // New expressiveness fields (all kinds may use condition_json).
      condition_json: conditionTree,
      // [] (not null) when every assignment was removed, so the clear persists.
      default_set_json: kind === 'default' ? defaultSet.filter((e) => e.field) : null,
      targets_json: kind === 'visibility' && visTargets.length > 0 ? visTargets : null,
      // Send empty (not null) when cleared so the backend actively wipes a
      // previously-saved value — update_rule treats null as "leave unchanged".
      // Otherwise removing every field assignment never persists and the old
      // assignment reappears on reload.
      formula_sql: kind === 'formula' ? formulaSql : null,
      formula_set_json: kind === 'formula' ? formulaSet : null,
      // Validation: send either the structured tree OR sql, never both
      // (whichever the user is editing). This mirrors the backend's
      // "structured wins when populated" rule.
      structured_predicate_json: kind === 'validation' && predicateMode === 'structured' ? structuredPredicate : null,
      predicate_sql: kind === 'validation'
        ? (predicateMode === 'sql' ? predicateSql : '')
        : '',
      folder: folder.trim() || null,
      error_message_template: errorTemplate || null,
      params_schema: parsedSchema,
      table_id: tableId,
      // Link to a SQL View — only meaningful for the SQL-backed kinds.
      view_id: (kind === 'validation' || kind === 'formula') ? viewId : null,
      view_param_column: (kind === 'validation' || kind === 'formula') ? viewParamColumn : null,
    })
  }

  const handleFormatJson = (raw: string, setter: (v: string) => void, errSetter: (v: string | null) => void) => {
    if (!raw.trim()) return
    try {
      setter(JSON.stringify(JSON.parse(raw), null, 2))
      errSetter(null)
    } catch (e) {
      errSetter((e as Error)?.message ?? 'Invalid JSON.')
    }
  }

  const runPreview = () => {
    let record: Record<string, unknown> | null = null
    let params: Record<string, unknown> | null = null
    try { record = previewRecordJson.trim() ? JSON.parse(previewRecordJson) : null }
    catch { setPreviewError('Sample record is not valid JSON.'); return }
    try { params = previewParamsJson.trim() ? JSON.parse(previewParamsJson) : null }
    catch { setPreviewError('Params override is not valid JSON.'); return }
    setPreviewError(null)
    // Send the in-memory predicate so Preview reflects unsaved edits.
    // Otherwise the backend reads the persisted rule from DB and the user
    // ends up testing a stale version of their condition.
    previewMutation.mutate({
      record,
      params,
      structured_predicate_json:
        kind === 'validation' && predicateMode === 'structured' ? structuredPredicate : null,
      predicate_sql:
        kind === 'validation' && predicateMode === 'sql' ? predicateSql : null,
    })
  }

  const isLight = LIGHT_THEMES.has(resolvedTheme ?? '')
  const justSaved = savedAt && Date.now() - savedAt < 2500

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/rules`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            <Shield className="h-5 w-5 text-muted-foreground" />
            {rule?.name ?? 'Rule Editor'}
          </h1>
          {rule?.description && <p className="text-sm text-muted-foreground mt-0.5 truncate">{rule.description}</p>}
        </div>
        <Badge variant="secondary" className="ml-2">rule</Badge>
        <div className="ml-auto flex items-center gap-2">
          {justSaved && (
            <span className="flex items-center gap-1 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          {!canEdit && (
            <Badge variant="outline" className="text-muted-foreground">Read-only</Badge>
          )}
          {canEdit && (
            <button
              onClick={handleSave}
              disabled={updateMutation.isPending || formulaBlocked}
              title={formulaBlocked ? 'Fix the invalid field-assignment formula before saving.' : undefined}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 disabled:cursor-not-allowed text-sm font-medium transition-colors"
            >
              <Save className="h-3.5 w-3.5" />
              Save
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-[280px_1fr_360px] gap-2 flex-1 min-h-0">
        {/* Left: meta + scope. pr-3 so the meta fields don't touch the
            scrollbar that sits at the column's right edge. */}
        <div className="flex flex-col gap-3 overflow-y-auto pr-3">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Rule Meta</p>
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} disabled={!canEdit} />
          <Textarea
            label="Description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What this rule enforces and when it applies."
            rows={3}
            disabled={!canEdit}
          />
          <div>
            <p className="text-xs text-foreground mb-1">Kind</p>
            {canEdit ? (
              <select
                value={kind}
                onChange={(e) => setKind(e.target.value as RuleKind)}
                className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
              >
                {KIND_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            ) : (
              <p className="w-full min-h-9 rounded-md border border-border bg-muted/30 px-2 py-1.5 text-sm">
                {KIND_OPTIONS.find((o) => o.value === kind)?.label ?? kind}
              </p>
            )}
            <p className="text-[11px] text-muted-foreground mt-1">
              {KIND_OPTIONS.find((o) => o.value === kind)?.help}
            </p>
          </div>
          {kind === 'validation' && (
            <div>
              <p className="text-xs text-foreground mb-1">Severity</p>
              {canEdit ? (
                <select
                  value={severity}
                  onChange={(e) => setSeverity(e.target.value as RuleSeverity)}
                  className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
                >
                  {SEVERITY_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>{o.label}</option>
                  ))}
                </select>
              ) : (
                <p className="w-full min-h-9 rounded-md border border-border bg-muted/30 px-2 py-1.5 text-sm">
                  {SEVERITY_OPTIONS.find((o) => o.value === severity)?.label ?? severity}
                </p>
              )}
            </div>
          )}
          <div>
            <p className="text-xs text-foreground mb-1">Scope Table</p>
            {canEdit ? (
              <select
                value={tableId ?? ''}
                onChange={(e) => setTableId(e.target.value || null)}
                className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
              >
                <option value="">— Unscoped (library rule) —</option>
                {tables.map((t) => (
                  <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                ))}
              </select>
            ) : (
              <p className="w-full min-h-9 rounded-md border border-border bg-muted/30 px-2 py-1.5 text-sm">
                {tableId
                  ? (tables.find((t) => t.id === tableId)?.display_name || tables.find((t) => t.id === tableId)?.name || tableId)
                  : '— Unscoped (library rule) —'}
              </p>
            )}
            <p className="text-[11px] text-muted-foreground mt-1">
              Substituted into the predicate as <code className="font-mono">{'{table}'}</code>. Required if your SQL references it.
            </p>
          </div>
          <Input
            label="Folder (optional)"
            value={folder}
            onChange={(e) => setFolder(e.target.value)}
            placeholder="e.g. Customers, Billing"
            disabled={!canEdit}
          />
          {kind === 'validation' && (
            <>
              <Textarea
                label="Error message template"
                value={errorTemplate}
                onChange={(e) => setErrorTemplate(e.target.value)}
                placeholder="e.g. Quantity {qty} exceeds the {max_qty} limit"
                rows={2}
                disabled={!canEdit}
              />
              <p className="text-[11px] text-muted-foreground -mt-2">
                Supports <code className="font-mono">{'{param_name}'}</code> and <code className="font-mono">{'{row.column}'}</code> substitution.
              </p>
            </>
          )}
        </div>

        {/* Center: editor body — shape depends on rule kind. Border-l +
            pl-3 separates the editor from the meta column with a thin
            divider and a small (12px) inner gap. */}
        <div className="flex flex-col gap-3 min-h-0 border-l border-border pl-3">
          {kind === 'formula' ? (
            <>
              {/* Multi-target assignments — the modern path. One rule can
                  compute several derived columns at once. Server-side
                  evaluator reads `formula_set_json` and runs each entry
                  against the row, honoring the shared when-clause below. */}
              {rule && (rule.binding_count ?? 0) === 0 && (
                <p className="text-[11px] rounded-md border border-warning/40 bg-warning/10 px-2 py-1.5 text-warning">
                  Not bound — this rule computes nothing yet. Bind it to its table (or a data grid column) to apply it.
                  Preview works on any rule, bound or not.
                </p>
              )}
              <p className="text-[11px] text-muted-foreground">
                A formula rule applies only in this app. For a value every app should show the same way, give the
                column its own formula instead (Tables → Edit field → Formula).
              </p>
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Field assignments</p>
                <span className="text-[11px] text-muted-foreground">Compute multiple derived columns</span>
              </div>
              <div className="space-y-1.5">
                {formulaSet.length === 0 && (
                  <p className="text-[11px] text-muted-foreground italic px-1">
                    No assignments — falls back to the single expression below (legacy path).
                  </p>
                )}
                {formulaSet.map((entry, idx) => {
                  const v = formulaValidity[idx]
                  const hasExpr = !!entry.expression.trim()
                  return (
                  <div key={idx} className="space-y-1">
                    <div className="flex items-center gap-1.5">
                      {canEdit ? (
                        <select
                          value={entry.field}
                          onChange={(e) => setFormulaSet((prev) => prev.map((x, i) => i === idx ? { ...x, field: e.target.value } : x))}
                          className="h-7 text-xs bg-background border border-border rounded px-2 min-w-[140px]"
                        >
                          <option value="">— target column —</option>
                          {(scopeTable?.fields ?? []).map((f) => (
                            <option key={f.id} value={f.name}>{f.label || f.name}</option>
                          ))}
                        </select>
                      ) : (
                        <span className="h-7 text-xs bg-muted/30 border border-border rounded px-2 min-w-[140px] flex items-center">
                          {(scopeTable?.fields ?? []).find((f) => f.name === entry.field)?.label || entry.field || '— target column —'}
                        </span>
                      )}
                      <span className="text-muted-foreground text-xs">=</span>
                      <input
                        value={entry.expression}
                        onChange={(e) => setFormulaSet((prev) => prev.map((x, i) => i === idx ? { ...x, expression: e.target.value } : x))}
                        placeholder='{first_name} + " " + {last_name}'
                        disabled={!canEdit}
                        className={cn(
                          'h-7 px-2 text-xs bg-background border rounded flex-1 font-mono disabled:opacity-100 disabled:cursor-default',
                          hasExpr && v?.valid === false ? 'border-destructive' : 'border-border',
                        )}
                      />
                      {/* Validity indicator — only meaningful once the user has typed something. */}
                      {hasExpr && (
                        v === undefined
                          ? <Loader2 className="h-3.5 w-3.5 text-muted-foreground/50 animate-spin shrink-0" />
                          : v.valid
                            ? <CheckCircle2 className="h-3.5 w-3.5 text-success shrink-0" />
                            : <AlertCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
                      )}
                      {canEdit && (
                        <>
                          <FieldTokenInserter
                            fields={scopeTable?.fields ?? []}
                            onInsert={(tok) => setFormulaSet((prev) => prev.map((x, i) => i === idx ? { ...x, expression: appendToken(x.expression, tok) } : x))}
                          />
                          <button
                            onClick={() => { setAiRow(aiRow === idx ? null : idx); setAiRowPrompt(''); setAiRowError(null) }}
                            className={cn('p-1 rounded hover:bg-muted/50', aiRow === idx ? 'text-primary' : 'text-muted-foreground/60 hover:text-primary')}
                            title="Generate this formula with AI"
                          >
                            <Sparkles className="h-3.5 w-3.5" />
                          </button>
                          <button
                            onClick={() => { setFormulaSet((prev) => prev.filter((_, i) => i !== idx)); if (aiRow === idx) setAiRow(null) }}
                            className="p-1 rounded text-muted-foreground/40 hover:text-destructive"
                            title="Remove"
                          >
                            <Trash2 className="h-3 w-3" />
                          </button>
                        </>
                      )}
                    </div>
                    {/* Inline error from validation. */}
                    {hasExpr && v?.valid === false && v.error && (
                      <p className="text-[11px] text-destructive pl-1 flex items-center gap-1">
                        <AlertCircle className="h-3 w-3 shrink-0" /> {v.error}
                      </p>
                    )}
                    {/* AI composer for this assignment row. */}
                    {aiRow === idx && (
                      <div className="rounded-md border border-primary/30 bg-primary/5 p-2 space-y-1.5">
                        <p className="text-[11px] text-muted-foreground">
                          Describe what this column should compute — the AI drafts the formula and validates it.
                        </p>
                        <div className="flex items-center gap-1.5">
                          <input
                            value={aiRowPrompt}
                            onChange={(e) => setAiRowPrompt(e.target.value)}
                            onKeyDown={(e) => { if (e.key === 'Enter' && !aiRowBusy) runRowAi(idx) }}
                            autoFocus
                            placeholder="e.g. quantity issued multiplied by unit cost"
                            className="h-7 px-2 text-xs bg-background border border-border rounded flex-1"
                          />
                          <button
                            onClick={() => runRowAi(idx)}
                            disabled={aiRowBusy || !aiRowPrompt.trim()}
                            className="h-7 px-2.5 rounded bg-primary text-primary-foreground text-[11px] font-medium hover:bg-primary/90 disabled:opacity-50 flex items-center gap-1 shrink-0"
                          >
                            {aiRowBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                            Generate
                          </button>
                        </div>
                        {aiRowError && <p className="text-[11px] text-destructive">{aiRowError}</p>}
                      </div>
                    )}
                  </div>
                  )
                })}
                {canEdit && (
                  <button
                    onClick={() => setFormulaSet((prev) => [...prev, { field: '', expression: '' }])}
                    className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1"
                  >
                    <Plus className="h-3 w-3" /> Add assignment
                  </button>
                )}
              </div>

              <div className="space-y-1">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Single expression (bound column)</p>
                <input
                  value={formulaExpression}
                  onChange={(e) => setFormulaExpression(e.target.value)}
                  placeholder="e.g. ROUND({quantity} * {unit_cost}, 2) — computed into the column this rule is bound to"
                  disabled={!canEdit}
                  className="h-7 w-full px-2 font-mono text-xs bg-background border border-border rounded disabled:opacity-100 disabled:cursor-default"
                />
                <p className="text-[11px] text-muted-foreground">Used when there are no field assignments. Needs a column binding (a data grid column).</p>
              </div>

              <div className="pt-2 border-t border-border">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">When (optional)</p>
                <p className="text-[11px] text-muted-foreground mb-2">
                  Gate the formula — only compute when the condition is true. Leave empty to always compute.
                </p>
                <ConditionTreeBuilder
                  value={conditionTree}
                  onChange={setConditionTree}
                  fields={scopeTable?.fields ?? []}
                  readOnly={!canEdit}
                />
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-border">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground">SQL source — pick a saved View</p>
                <span className="text-[11px] text-muted-foreground">Optional · for cross-table / aggregate cases</span>
              </div>
              <ViewSqlPicker key={viewId ?? 'none'} views={views} viewId={viewId} onChange={setViewId} canEdit={canEdit} scopeFields={scopeTable?.fields ?? []} paramColumn={viewParamColumn} onParamColumnChange={setViewParamColumn} />
              {!viewId && (
                <Textarea
                  value={formulaSql}
                  onChange={(e) => setFormulaSql(e.target.value)}
                  placeholder={'-- Or write inline SQL: SELECT 1 statement returning one scalar per row.\n-- Available placeholders: :id and :<column_name> for the row being\n-- read. Leave blank to use the simple expression above.\nSELECT SUM(amount) FROM {related_table} WHERE customer_id = :id'}
                  rows={4}
                  disabled={!canEdit}
                />
              )}
              <div className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground space-y-1">
                <p className="font-semibold text-foreground">Authoring paths</p>
                <p><strong>Field assignments</strong> — one rule writes many columns.</p>
                <p><strong>SQL</strong> — escape hatch for cross-table / aggregate cases. Currently stored only — runtime evaluator is a follow-up.</p>
                <p>Evaluation errors are surfaced as <code className="font-mono">#ERROR: &lt;reason&gt;</code> in the cell so failures are visible instead of silently rendering null.</p>
              </div>
            </>
          ) : kind === 'visibility' ? (
            <>
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">When should the field(s) be visible?</p>
                <span className="text-[11px] text-muted-foreground">Browser-evaluated · runs on every keystroke</span>
              </div>
              <ConditionTreeBuilder
                value={conditionTree}
                onChange={setConditionTree}
                fields={scopeTable?.fields ?? []}
                readOnly={!canEdit}
                roleChoices={roleChoices}
              />

              <div className="pt-2 border-t border-border">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">Targets</p>
                <p className="text-[11px] text-muted-foreground mb-2">
                  By default, the action applies to the field this rule is bound to.
                  Add more fields here to hide/show several at once with one rule.
                </p>
                {scopeTable && scopeTable.fields.length > 0 ? (
                  <div className="space-y-1 max-h-40 overflow-y-auto pr-2">
                    {scopeTable.fields.map((f) => (
                      <label key={f.id} className="flex items-center gap-2 text-xs cursor-pointer">
                        <input
                          type="checkbox"
                          checked={visTargets.includes(f.id)}
                          onChange={(e) => {
                            setVisTargets((prev) => e.target.checked
                              ? [...prev, f.id]
                              : prev.filter((x) => x !== f.id))
                          }}
                          disabled={!canEdit}
                          className="h-3.5 w-3.5 rounded accent-primary"
                        />
                        <span>{f.label || f.name}</span>
                      </label>
                    ))}
                  </div>
                ) : (
                  <p className="text-[11px] text-muted-foreground italic">Pick a scope table (left) to choose targets.</p>
                )}
              </div>

              <div className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground space-y-1">
                <p className="font-semibold text-foreground">How visibility works</p>
                <p>Condition runs in the browser as the user types. Bind this rule on a form field — when the condition is false, that field plus any additional Targets are hidden.</p>
                <p>Use ALL groups for AND, ANY for OR, nest groups for complex predicates. The legacy single-clause predicate still works for unmigrated rules.</p>
              </div>
            </>
          ) : kind === 'default' ? (
            <>
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Default assignments</p>
                <span className="text-[11px] text-muted-foreground">Only empty columns are filled — a typed value always wins</span>
              </div>
              <p className="text-[11px] rounded-md border border-border bg-muted/20 px-2 py-1.5 text-muted-foreground">
                {(rule?.binding_count ?? 0) === 0
                  ? <>Applies to <span className="text-foreground font-medium">every new record created in this app</span> on {scopeTable?.display_name || scopeTable?.name || 'its table'} — forms, grid, API, imports and workflows. Other apps using the table aren't affected. Bind it to limit where it runs.</>
                  : <>Applies where it's bound ({rule?.binding_count} binding{rule?.binding_count === 1 ? '' : 's'}).</>}
              </p>
              {/* Multi-field assignment grid — preferred over the legacy
                  single-value template. Each row writes one column. Token
                  expansion ({{user_id}}/{{now}}/etc.) applies to every value. */}
              <div className="rounded-md border border-border bg-card/40 p-2 space-y-1.5">
                {defaultSet.length === 0 ? (
                  <p className="text-[11px] text-muted-foreground italic px-1 py-1">
                    No multi-field assignments. Use the single-value template below, or add an assignment.
                  </p>
                ) : defaultSet.map((entry, idx) => (
                  <div key={idx} className="flex items-center gap-1.5">
                    {!canEdit ? (
                      <span className="h-7 text-xs bg-muted/30 border border-border rounded px-2 min-w-[140px] flex items-center">
                        {(scopeTable?.fields ?? []).find((f) => f.name === entry.field)?.label || entry.field || '— column —'}
                      </span>
                    ) : scopeTable && scopeTable.fields.length > 0 ? (
                      <select
                        value={entry.field}
                        onChange={(e) => setDefaultSet((prev) => prev.map((x, i) => i === idx ? { ...x, field: e.target.value } : x))}
                        className="h-7 text-xs bg-background border border-border rounded px-2 min-w-[140px]"
                      >
                        <option value="">— column —</option>
                        {scopeTable.fields.map((f) => (
                          <option key={f.id} value={f.name}>{f.label || f.name}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        value={entry.field}
                        onChange={(e) => setDefaultSet((prev) => prev.map((x, i) => i === idx ? { ...x, field: e.target.value } : x))}
                        placeholder="column name"
                        disabled={!canEdit}
                        className="h-7 px-2 text-xs bg-background border border-border rounded min-w-[140px] disabled:opacity-100 disabled:cursor-default"
                      />
                    )}
                    <input
                      value={entry.value}
                      onChange={(e) => setDefaultSet((prev) => prev.map((x, i) => i === idx ? { ...x, value: e.target.value } : x))}
                      onFocus={() => setTokenTarget(idx)}
                      placeholder="value or template"
                      disabled={!canEdit}
                      className="h-7 px-2 text-xs bg-background border border-border rounded flex-1 disabled:opacity-100 disabled:cursor-default"
                    />
                    {canEdit && (
                      <button
                        onClick={() => setDefaultSet((prev) => prev.filter((_, i) => i !== idx))}
                        className="p-1 rounded text-muted-foreground/40 hover:text-destructive"
                        title="Remove"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    )}
                  </div>
                ))}
                {canEdit && (
                  <button
                    onClick={() => setDefaultSet((prev) => [...prev, { field: '', value: '' }])}
                    className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1"
                  >
                    <Plus className="h-3 w-3" /> Add assignment
                  </button>
                )}
              </div>

              <div className="space-y-1">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground">Single value (bound column)</p>
                <input
                  value={defaultValueTemplate}
                  onChange={(e) => setDefaultValueTemplate(e.target.value)}
                  onFocus={() => setTokenTarget('single')}
                  placeholder="e.g. Pending — written into the grid column / form field this rule is bound to"
                  disabled={!canEdit}
                  className="h-7 w-full px-2 text-xs bg-background border border-border rounded disabled:opacity-100 disabled:cursor-default"
                />
                <p className="text-[11px] text-muted-foreground">Ignored when assignments are set. Needs a column or form-field binding.</p>
              </div>

              {canEdit && (
                <div className="flex flex-wrap items-center gap-1">
                  <span className="text-[11px] text-muted-foreground mr-1">Insert:</span>
                  {KNOWN_TOKENS.map((t) => (
                    <button
                      key={t.token}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => insertToken(t.token)}
                      title={t.token}
                      className="h-6 px-2 rounded-full border border-border text-[11px] hover:bg-primary/10 hover:text-primary"
                    >
                      {t.label}
                    </button>
                  ))}
                </div>
              )}
              {unknownDefaultTokens.length > 0 && (
                <p className="text-[11px] text-destructive">
                  Unknown token {unknownDefaultTokens.join(', ')} — use the buttons above. Saving will be rejected.
                </p>
              )}

              <div className="pt-2 border-t border-border">
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">When (optional)</p>
                <p className="text-[11px] text-muted-foreground mb-2">
                  Gate the default — fires only when the condition is true. Leave empty to always fire when the field is missing/empty.
                </p>
                <ConditionTreeBuilder
                  value={conditionTree}
                  onChange={setConditionTree}
                  fields={scopeTable?.fields ?? []}
                  readOnly={!canEdit}
                />
              </div>

              <div className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground space-y-1">
                <p className="font-semibold text-foreground">Token substitutions (apply to every value)</p>
                <p><code className="font-mono">{'{{record.col}}'}</code> — value from another column in the in-flight record</p>
                <p><code className="font-mono">{'{{current_user}}'}</code> · <code className="font-mono">{'{{current_user.name}}'}</code> · <code className="font-mono">{'{{current_user.email}}'}</code> · <code className="font-mono">{'{{now}}'}</code> · <code className="font-mono">{'{{today}}'}</code> · <code className="font-mono">{'{{uuid}}'}</code></p>
                <p className="pt-1">Filling a user's name / email whenever a user column is set? Use the column's <span className="text-foreground">User field</span> settings on the table schema instead — no rule needed.</p>
                <p className="pt-1">When multi-field assignments are set, the single-value template is ignored. When neither, the rule is a no-op.</p>
              </div>
            </>
          ) : (
            <>
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Predicate</p>
            <div className="flex items-center gap-2">
              {/* Mode toggle — structured (no-SQL condition tree) vs SQL. */}
              <div className="flex items-center rounded border border-border overflow-hidden">
                <button
                  type="button"
                  onClick={() => setPredicateMode('structured')}
                  className={`px-2 py-1 text-[10px] uppercase tracking-wide transition-colors ${
                    predicateMode === 'structured'
                      ? 'bg-primary text-primary-foreground'
                      : 'text-muted-foreground hover:bg-muted/50'
                  }`}
                >
                  Builder
                </button>
                <button
                  type="button"
                  onClick={() => setPredicateMode('sql')}
                  className={`px-2 py-1 text-[10px] uppercase tracking-wide transition-colors border-l border-border ${
                    predicateMode === 'sql'
                      ? 'bg-primary text-primary-foreground'
                      : 'text-muted-foreground hover:bg-muted/50'
                  }`}
                >
                  SQL
                </button>
              </div>
              <span className="text-[11px] text-muted-foreground">
                {predicateMode === 'structured'
                  ? 'Predicate true = fail'
                  : 'Returns rows = fail'}
              </span>
              {predicateMode === 'sql' && canEdit && (
                <button
                  type="button"
                  onClick={() => setShowAiAssist((v) => !v)}
                  className={`flex items-center gap-1 px-2 py-1 rounded text-[11px] font-medium transition-colors ${
                    showAiAssist
                      ? 'bg-primary/10 text-primary'
                      : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'
                  }`}
                  title="Describe the rule in plain English; an AI assistant drafts the SQL"
                >
                  <Sparkles className="h-3 w-3" />
                  AI assist
                </button>
              )}
            </div>
          </div>

          {predicateMode === 'structured' && (
            <>
              <p className="text-[11px] text-muted-foreground">
                Build the failure condition — when the condition is true, the row is rejected.
                Use ALL groups for AND, ANY for OR. No SQL knowledge required.
              </p>
              <ConditionTreeBuilder
                value={structuredPredicate}
                onChange={setStructuredPredicate}
                fields={scopeTable?.fields ?? []}
                readOnly={!canEdit}
                defaultGroupOp="any"
              />
              <div className="rounded-lg border border-border bg-surface p-3 text-xs text-muted-foreground">
                Operators: <code className="font-mono">eq · neq · gt · gte · lt · lte · contains · starts_with · ends_with · regex · empty · not_empty</code>.
                Numeric operators auto-coerce string values. Need joins, aggregates, or subqueries? Switch to <strong>SQL</strong> mode.
              </div>

              {/* Show-violators — run the structured predicate against
                  existing rows and surface failures BEFORE binding. */}
              {scopeTable && (
                <ShowViolators
                  ruleId={ruleId!}
                  scopeTable={scopeTable.name}
                  result={violators}
                  error={violatorsError}
                  onRun={async () => {
                    setViolatorsError(null); setViolators(null)
                    try {
                      const r = await rulesApi.listViolators(ruleId!, { table_name: scopeTable.name })
                      setViolators(r)
                    } catch (e) {
                      const err = e as { response?: { data?: { detail?: string } }; message?: string }
                      setViolatorsError(err?.response?.data?.detail ?? err?.message ?? 'Failed.')
                    }
                  }}
                />
              )}
            </>
          )}

          {predicateMode === 'sql' && (<>
          {/* Prefer a saved SQL View as the predicate source. */}
          <ViewSqlPicker key={viewId ?? 'none'} views={views} viewId={viewId} onChange={setViewId} canEdit={canEdit} scopeFields={scopeTable?.fields ?? []} paramColumn={viewParamColumn} onParamColumnChange={setViewParamColumn} />
          {!viewId && showAiAssist && (
            <AiChatPanel
              appId={appId!}
              currentSql={predicateSql}
              tableFields={(scopeTable?.fields ?? []).map((f) => ({ name: f.name, field_type: f.field_type }))}
              onApply={(sql) => setPredicateSql(sql)}
              onClose={() => setShowAiAssist(false)}
            />
          )}
          {!viewId && (
          <div className="min-h-[260px] flex-1 rounded-lg overflow-hidden border border-border bg-surface">
            <CodeMirror
              value={predicateSql}
              height="100%"
              theme={isLight ? 'light' : dracula}
              onChange={setPredicateSql}
              editable={canEdit}
              extensions={[sql()]}
              basicSetup={{
                lineNumbers: true,
                highlightActiveLine: true,
                foldGutter: true,
                indentOnInput: true,
                bracketMatching: true,
                closeBrackets: true,
                autocompletion: true,
              }}
              style={{ height: '100%', fontSize: '13px' }}
            />
          </div>
          )}
          <div className="rounded-lg border border-border bg-surface p-3">
            <div className="flex items-center justify-between mb-2">
              <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Params Schema</p>
              {canEdit && (
                <button
                  onClick={() => handleFormatJson(paramsSchemaText, setParamsSchemaText, setParamsSchemaError)}
                  className="flex items-center gap-1 text-[10px] text-muted-foreground hover:text-foreground transition-colors"
                >
                  <Sparkles className="h-3 w-3" /> Format
                </button>
              )}
            </div>
            <div className="h-24 rounded border border-border bg-background overflow-hidden">
              <CodeMirror
                value={paramsSchemaText}
                height="100%"
                theme={isLight ? 'light' : dracula}
                onChange={(v) => { setParamsSchemaText(v); setParamsSchemaError(null) }}
                editable={canEdit}
                extensions={[jsonLang()]}
                placeholder={'{\n  "qty": { "type": "number", "description": "Order quantity" }\n}'}
                basicSetup={{ lineNumbers: true, foldGutter: false, bracketMatching: true }}
                style={{ height: '100%', fontSize: '12px' }}
              />
            </div>
            {paramsSchemaError && <p className="text-[11px] text-destructive mt-1">{paramsSchemaError}</p>}
          </div>
          </>)}
            </>
          )}
        </div>

        {/* Right: preview */}
        <div className="flex flex-col gap-3 overflow-y-auto border-l border-border pl-6">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Preview</p>
          {kind === 'visibility' ? (
            <p className="text-[11px] text-muted-foreground">
              Visibility runs client-side as the user types into a form — there's no server-side preview. To verify the rule, bind it to a form field and try it in the form preview.
            </p>
          ) : (
          <p className="text-[11px] text-muted-foreground">
            {kind === 'formula'
              ? 'Evaluate the formula(s) against a sample row to see the resolved values. Honors the when-clause and surfaces eval errors inline.'
              : kind === 'default'
                ? 'Evaluate the when-clause against a sample row to see whether the rule would fire and what values it would write.'
                : 'Run the predicate against a sample row to see if it passes or fails before binding it anywhere.'}
          </p>
          )}
          {kind !== 'visibility' && (
          <>
          <div>
            <div className="flex items-center justify-between mb-1">
              <p className="text-[11px] text-muted-foreground">Sample record (JSON)</p>
              <button
                onClick={generateSampleRecord}
                disabled={!scopeTable || (scopeTable?.fields?.length ?? 0) === 0}
                className="h-6 px-2 rounded border border-border text-[10px] text-muted-foreground hover:text-foreground hover:bg-muted/50 disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-1 transition-colors"
                title="Fill with one entry per column, typed by field"
              >
                <Sparkles className="h-3 w-3" />
                Generate sample
              </button>
            </div>
            <div className="h-24 rounded-md border border-border bg-background overflow-hidden">
              <CodeMirror
                value={previewRecordJson}
                height="100%"
                theme={isLight ? 'light' : dracula}
                onChange={setPreviewRecordJson}
                extensions={[jsonLang()]}
                basicSetup={{ lineNumbers: true, bracketMatching: true }}
                style={{ height: '100%', fontSize: '12px' }}
              />
            </div>
          </div>
          <div>
            <p className="text-[11px] text-muted-foreground mb-1">Params override (JSON)</p>
            <div className="h-24 rounded-md border border-border bg-background overflow-hidden">
              <CodeMirror
                value={previewParamsJson}
                height="100%"
                theme={isLight ? 'light' : dracula}
                onChange={setPreviewParamsJson}
                extensions={[jsonLang()]}
                basicSetup={{ lineNumbers: true, bracketMatching: true }}
                style={{ height: '100%', fontSize: '12px' }}
              />
            </div>
          </div>
          <button
            onClick={runPreview}
            disabled={previewMutation.isPending}
            className="w-full rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 px-3 py-2 text-sm font-medium transition-colors flex items-center justify-center gap-1.5"
          >
            <Play className="h-3.5 w-3.5" />
            {previewMutation.isPending ? 'Running…' : 'Run Preview'}
          </button>

          {previewError && (
            <div className="rounded-md border border-destructive/40 bg-destructive/5 p-2 text-xs text-destructive flex items-start gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
              <span>{previewError}</span>
            </div>
          )}

          {previewResult && (() => {
            // Default-kind AND formula-kind rules both report `would_fire`
            // + `would_write` (gate result + resolved column→value map),
            // not pass/fail. Validation-kind rules report `fails`. Branch
            // the result card's colors and headline accordingly.
            const isComputePreview = (kind === 'default' || kind === 'formula') && previewResult.would_fire !== undefined && previewResult.would_fire !== null
            const cardClass = isComputePreview
              ? (previewResult.would_fire
                  ? 'border-info/40 bg-info/5 text-info'
                  : 'border-warning/40 bg-warning/5 text-warning')
              : (previewResult.fails
                  ? 'border-destructive/40 bg-destructive/5 text-destructive'
                  : 'border-success/40 bg-success/5 text-success')
            const fireHeadline = kind === 'formula'
              ? (previewResult.would_fire ? 'COMPUTED' : 'WOULD NOT RUN (when-clause is false)')
              : (previewResult.would_fire ? 'WOULD FIRE' : 'WOULD NOT FIRE (when-clause is false)')
            const headline = isComputePreview
              ? fireHeadline
              : (previewResult.fails ? 'FAILS' : 'PASSES')
            const writeLabel = kind === 'formula' ? 'Resolved values' : 'Would write'
            return (
            <div className={`rounded-md border p-3 text-xs ${cardClass}`}>
              <p className="font-semibold">{headline}</p>
              {isComputePreview && previewResult.would_fire && previewResult.would_write && (
                Object.keys(previewResult.would_write).length > 0 ? (
                  <div className="mt-2">
                    <p className="text-[10px] uppercase tracking-widest opacity-70 mb-1">{writeLabel}</p>
                    <pre className="text-[11px] font-mono whitespace-pre-wrap break-all opacity-95">
                      {JSON.stringify(previewResult.would_write, null, 2)}
                    </pre>
                  </div>
                ) : (
                  <p className="mt-1 opacity-80">No {kind === 'formula' ? 'expressions' : 'field assignments'} configured — rule would fire but produce no writes.</p>
                )
              )}
              {previewResult.rendered_message && (
                <p className="mt-1">{previewResult.rendered_message}</p>
              )}
              {previewResult.error && (
                <p className="mt-1 font-mono text-[11px]">{previewResult.error}</p>
              )}
              {previewResult.returned_rows.length > 0 && (
                <details className="mt-2">
                  <summary className="cursor-pointer text-[11px]">
                    Returned rows ({previewResult.returned_rows.length})
                  </summary>
                  <pre className="mt-1 text-[11px] font-mono whitespace-pre-wrap break-all">
                    {JSON.stringify(previewResult.returned_rows, null, 2)}
                  </pre>
                </details>
              )}
              {/* Diagnostic dump — shows the mode and the row the evaluator
                  actually saw. Critical for figuring out "why did this pass?"
                  questions: did the predicate make it to the server? did the
                  sample's keys line up with the table's columns? etc. */}
              {previewResult.debug && (
                <details className="mt-2 not-italic">
                  <summary className="cursor-pointer text-[11px] opacity-80">
                    Debug ({String((previewResult.debug as Record<string, unknown>).mode ?? 'unknown')} mode)
                  </summary>
                  <pre className="mt-1 text-[11px] font-mono whitespace-pre-wrap break-all opacity-90">
                    {JSON.stringify(previewResult.debug, null, 2)}
                  </pre>
                </details>
              )}
            </div>
            )
          })()}
          </>
          )}
        </div>
      </div>
    </div>
  )
}
