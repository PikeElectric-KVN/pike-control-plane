import cronstrue from 'cronstrue'
import { useState, useEffect } from 'react'
import { useParams, Link } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Zap, Plus, Trash2, ArrowRight, Loader2, Pencil, Clock, CheckCircle2, XCircle, ChevronUp, Search, ExternalLink } from 'lucide-react'
import { workflowsApi } from '@/api/workflows'
import type { WorkflowRun } from '@/api/workflows'
import { PageHeader } from '@/components/ui/page-header'
import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { WorkflowTrigger, TriggerType } from '@/types'

// ── Cron picker ───────────────────────────────────────────────────────────────

const HOURS = Array.from({ length: 24 }, (_, i) => ({
  value: String(i),
  label: `${String(i).padStart(2, '0')}:00`,
}))
const MINUTES_OPTIONS = [
  { value: '0', label: 'at the start of the hour (:00)' },
  { value: '15', label: 'at quarter past (:15)' },
  { value: '30', label: 'at half past (:30)' },
  { value: '45', label: 'at quarter to (:45)' },
]
const WEEKDAYS = [
  { value: '1', label: 'Monday' }, { value: '2', label: 'Tuesday' },
  { value: '3', label: 'Wednesday' }, { value: '4', label: 'Thursday' },
  { value: '5', label: 'Friday' }, { value: '6', label: 'Saturday' },
  { value: '0', label: 'Sunday' },
]
const MONTH_DAYS = Array.from({ length: 28 }, (_, i) => ({ value: String(i + 1), label: `${i + 1}` }))
const INTERVALS = [
  { value: '1', label: 'Every minute' },
  { value: '5', label: 'Every 5 minutes' },
  { value: '10', label: 'Every 10 minutes' },
  { value: '15', label: 'Every 15 minutes' },
  { value: '30', label: 'Every 30 minutes' },
]

type CronMode = 'interval' | 'hourly' | 'daily' | 'weekly' | 'monthly' | 'custom'

interface CronState {
  mode: CronMode
  interval: string   // minutes interval
  hour: string       // 0-23
  minute: string     // 0|15|30|45
  weekday: string    // 0-6
  monthDay: string   // 1-28
  custom: string
}

function buildCron(s: CronState): string {
  switch (s.mode) {
    case 'interval': return `*/${s.interval} * * * *`
    case 'hourly':   return `${s.minute} * * * *`
    case 'daily':    return `${s.minute} ${s.hour} * * *`
    case 'weekly':   return `${s.minute} ${s.hour} * * ${s.weekday}`
    case 'monthly':  return `${s.minute} ${s.hour} ${s.monthDay} * *`
    case 'custom':   return s.custom
    default:         return s.custom
  }
}

function describeCron(s: CronState): string {
  const h = String(s.hour).padStart(2, '0')
  const m = String(s.minute).padStart(2, '0')
  const dayName = WEEKDAYS.find((d) => d.value === s.weekday)?.label ?? 'Monday'
  switch (s.mode) {
    case 'interval': return s.interval === '1' ? 'Every minute' : `Every ${s.interval} minutes`
    case 'hourly':   return `Every hour at :${m}`
    case 'daily':    return `Every day at ${h}:${m}`
    case 'weekly':   return `Every ${dayName} at ${h}:${m}`
    case 'monthly':  return `On the ${s.monthDay}${['1','21'].includes(s.monthDay)?'st':['2','22'].includes(s.monthDay)?'nd':['3','23'].includes(s.monthDay)?'rd':'th'} of each month at ${h}:${m}`
    case 'custom': {
      if (!s.custom) return 'Enter a cron expression'
      try { return cronstrue.toString(s.custom) } catch { return `Invalid expression: ${s.custom}` }
    }
    default:         return ''
  }
}

const DEFAULT_CRON: CronState = { mode: 'daily', interval: '15', hour: '9', minute: '0', weekday: '1', monthDay: '1', custom: '' }

function parseCron(cron: string): CronState {
  if (!cron) return DEFAULT_CRON
  const parts = cron.trim().split(/\s+/)
  if (parts.length !== 5) return { ...DEFAULT_CRON, mode: 'custom', custom: cron }
  const [min, hour, dom, month, dow] = parts
  if (/^\*\/\d+$/.test(min) && hour === '*' && dom === '*' && month === '*' && dow === '*')
    return { ...DEFAULT_CRON, mode: 'interval', interval: min.slice(2) }
  if (/^\d+$/.test(min) && hour === '*' && dom === '*' && month === '*' && dow === '*')
    return { ...DEFAULT_CRON, mode: 'hourly', minute: min }
  if (/^\d+$/.test(min) && /^\d+$/.test(hour) && dom === '*' && month === '*' && dow === '*')
    return { ...DEFAULT_CRON, mode: 'daily', minute: min, hour }
  if (/^\d+$/.test(min) && /^\d+$/.test(hour) && dom === '*' && month === '*' && /^\d+$/.test(dow))
    return { ...DEFAULT_CRON, mode: 'weekly', minute: min, hour, weekday: dow }
  if (/^\d+$/.test(min) && /^\d+$/.test(hour) && /^\d+$/.test(dom) && month === '*' && dow === '*')
    return { ...DEFAULT_CRON, mode: 'monthly', minute: min, hour, monthDay: dom }
  return { ...DEFAULT_CRON, mode: 'custom', custom: cron }
}

function CronPicker({ value, onChange }: { value: string; onChange: (cron: string) => void }) {
  const [state, setState] = useState<CronState>(() => parseCron(value))

  // Fire onChange on mount so the parent form always has the current value
  // even if the user never interacts with the picker.
  useEffect(() => { onChange(buildCron(state)) }, [])

  const update = (patch: Partial<CronState>) => {
    const next = { ...state, ...patch }
    setState(next)
    onChange(buildCron(next))
  }

  const sel = 'h-8 text-sm bg-background border border-border rounded px-2 text-foreground'

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 flex-wrap">
        <select value={state.mode} onChange={(e) => update({ mode: e.target.value as CronMode })} className={sel}>
          <option value="interval">Every N minutes</option>
          <option value="hourly">Hourly</option>
          <option value="daily">Daily</option>
          <option value="weekly">Weekly</option>
          <option value="monthly">Monthly</option>
          <option value="custom">Custom expression</option>
        </select>

        {state.mode === 'interval' && (
          <select value={state.interval} onChange={(e) => update({ interval: e.target.value })} className={sel}>
            {INTERVALS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        )}

        {state.mode === 'hourly' && (
          <select value={state.minute} onChange={(e) => update({ minute: e.target.value })} className={sel}>
            {MINUTES_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        )}

        {['daily', 'weekly', 'monthly'].includes(state.mode) && (
          <>
            <span className="text-xs text-muted-foreground">at</span>
            <select value={state.hour} onChange={(e) => update({ hour: e.target.value })} className={sel}>
              {HOURS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            <select value={state.minute} onChange={(e) => update({ minute: e.target.value })} className={sel}>
              <option value="0">:00</option>
              <option value="15">:15</option>
              <option value="30">:30</option>
              <option value="45">:45</option>
            </select>
          </>
        )}

        {state.mode === 'weekly' && (
          <>
            <span className="text-xs text-muted-foreground">on</span>
            <select value={state.weekday} onChange={(e) => update({ weekday: e.target.value })} className={sel}>
              {WEEKDAYS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </>
        )}

        {state.mode === 'monthly' && (
          <>
            <span className="text-xs text-muted-foreground">on day</span>
            <select value={state.monthDay} onChange={(e) => update({ monthDay: e.target.value })} className={sel}>
              {MONTH_DAYS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </>
        )}
      </div>

      {state.mode === 'custom' && (
        <Input
          placeholder="e.g. 0 9 * * 1-5"
          value={state.custom}
          onChange={(e) => update({ custom: e.target.value })}
          className="h-8 text-sm font-mono"
        />
      )}

      <p className="text-[11px] text-emerald-400">{describeCron(state)}</p>
    </div>
  )
}

function formatRunTime(iso: string): string {
  const d = new Date(iso)
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

const TRIGGER_LABELS: Record<string, string> = {
  record_created: 'Record Created',
  record_updated: 'Record Updated',
  record_deleted: 'Record Deleted',
  scheduled: 'Scheduled',
  manual: 'Manual',
}

const RECORD_TRIGGERS = ['record_created', 'record_updated', 'record_deleted']

const CONCURRENCY_OPTIONS = [
  { value: 'allow',   label: 'Allow parallel runs' },
  { value: 'skip',    label: 'Skip if already running' },
  { value: 'replace', label: 'Cancel & restart' },
]

interface TriggerFormState {
  name: string
  workflow_id: string
  trigger_type: string
  table_id: string
  cron_expression: string
  watch_fields: string
  concurrency_policy: string
  depends_on_workflow_id: string
  timeout_minutes: string
  initial_context: string
}

const EMPTY_FORM: TriggerFormState = {
  name: '',
  workflow_id: '',
  trigger_type: 'record_created',
  table_id: '',
  cron_expression: '',
  watch_fields: '',
  concurrency_policy: 'allow',
  depends_on_workflow_id: '',
  timeout_minutes: '',
  initial_context: '',
}

export function WorkflowTriggersPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()

  const [showForm, setShowForm] = useState(false)
  const [form, setForm] = useState<TriggerFormState>(EMPTY_FORM)
  const [editingTriggerId, setEditingTriggerId] = useState<string | null>(null)
  const [triggerSaveError, setTriggerSaveError] = useState<string | null>(null)
  const [historyTriggerId, setHistoryTriggerId] = useState<string | null>(null)
  const [search, setSearch] = useState('')

  const cancelRunMutation = useMutation({
    mutationFn: (runId: string) => workflowsApi.cancelRun(runId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflow-runs', historyTriggerId] })
    },
  })

  const { data: triggers = [], isLoading } = useQuery({
    queryKey: ['app-triggers', appId],
    queryFn: () => workflowsApi.listAppTriggers(appId!),
    enabled: !!appId,
  })

  const historyWorkflowId = (triggers as WorkflowTrigger[]).find((t) => t.id === historyTriggerId)?.workflow_id ?? null

  const { data: workflows = [] } = useQuery({
    queryKey: ['workflows', orgId, appId],
    queryFn: () => workflowsApi.list(orgId!, appId!),
    enabled: !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!appId,
  })

  const { data: historyRuns = [] } = useQuery({
    queryKey: ['workflow-runs', historyTriggerId],
    queryFn: () => workflowsApi.listRuns('', '', historyWorkflowId!, 20, historyTriggerId!),
    enabled: !!historyWorkflowId,
    refetchInterval: 10_000,
  })

  const buildPayload = () => {
    const watchFields = form.watch_fields.split(',').map((s) => s.trim()).filter(Boolean)
    const tm = parseInt(form.timeout_minutes)
    let initial_context: Record<string, unknown> | null = null
    if (form.initial_context.trim()) {
      try { initial_context = JSON.parse(form.initial_context) } catch { initial_context = null }
    }
    return {
      name: form.name.trim() || null,
      trigger_type: form.trigger_type as TriggerType,
      table_id: form.table_id || null,
      cron_expression: form.cron_expression || null,
      trigger_config: watchFields.length > 0 ? { watch_fields: watchFields } : {},
      concurrency_policy: form.concurrency_policy as 'allow' | 'skip' | 'replace',
      depends_on_workflow_id: form.depends_on_workflow_id || null,
      timeout_minutes: !isNaN(tm) && tm > 0 ? tm : null,
      initial_context,
    }
  }

  const closeForm = () => { setShowForm(false); setEditingTriggerId(null); setForm(EMPTY_FORM); setTriggerSaveError(null) }

  const extractTriggerError = (e: unknown): string => {
    const err = e as { response?: { data?: { error?: { message?: string }; detail?: unknown } }; message?: string }
    return err?.response?.data?.error?.message
      ?? (typeof err?.response?.data?.detail === 'string' ? err.response!.data!.detail! : undefined)
      ?? err?.message
      ?? 'Save failed.'
  }

  const createMutation = useMutation({
    mutationFn: () => workflowsApi.createTrigger(form.workflow_id, { ...buildPayload(), is_active: true }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['app-triggers', appId] }); closeForm() },
    onError: (e: unknown) => { setTriggerSaveError(extractTriggerError(e)) },
  })

  const updateMutation = useMutation({
    mutationFn: () => {
      const t = triggers.find((t: WorkflowTrigger) => t.id === editingTriggerId)!
      return workflowsApi.updateTrigger(t.workflow_id, t.id, buildPayload())
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['app-triggers', appId] }); closeForm() },
    onError: (e: unknown) => { setTriggerSaveError(extractTriggerError(e)) },
  })

  const deleteMutation = useMutation({
    mutationFn: ({ workflowId, triggerId }: { workflowId: string; triggerId: string }) =>
      workflowsApi.deleteTrigger(workflowId, triggerId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['app-triggers', appId] }),
  })

  const startEdit = (t: WorkflowTrigger) => {
    setEditingTriggerId(t.id)
    setForm({
      name: t.name ?? '',
      workflow_id: t.workflow_id,
      trigger_type: t.trigger_type,
      table_id: t.table_id ?? '',
      cron_expression: t.cron_expression ?? '',
      watch_fields: ((t.trigger_config as { watch_fields?: string[] })?.watch_fields ?? []).join(', '),
      concurrency_policy: t.concurrency_policy,
      depends_on_workflow_id: t.depends_on_workflow_id ?? '',
      timeout_minutes: t.timeout_minutes != null ? String(t.timeout_minutes) : '',
      initial_context: t.initial_context ? JSON.stringify(t.initial_context, null, 2) : '',
    })
    setShowForm(true)
  }

  const workflowName = (id: string) => workflows.find((w) => w.id === id)?.name ?? id
  const tableName = (id: string | null) => {
    if (!id) return null
    const t = tables.find((t) => t.id === id)
    return t?.display_name || t?.name || id
  }

  const canSubmit = form.workflow_id && form.trigger_type &&
    (RECORD_TRIGGERS.includes(form.trigger_type) ? !!form.table_id : true)

  const filteredTriggers = search.trim()
    ? (triggers as WorkflowTrigger[]).filter((t) => {
        const q = search.toLowerCase()
        return (
          (t.name ?? '').toLowerCase().includes(q) ||
          (TRIGGER_LABELS[t.trigger_type] ?? t.trigger_type).toLowerCase().includes(q) ||
          workflowName(t.workflow_id).toLowerCase().includes(q) ||
          (tableName(t.table_id) ?? '').toLowerCase().includes(q) ||
          (t.cron_expression ? describeCron(parseCron(t.cron_expression)).toLowerCase().includes(q) : false) ||
          t.concurrency_policy.toLowerCase().includes(q)
        )
      })
    : (triggers as WorkflowTrigger[])

  return (
    <div>
      <PageHeader
        title="Triggers"
        description="Define what events start a workflow. Multiple triggers can call the same workflow."
        actions={
          <>
            <div className="relative">
              <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
              <Input
                placeholder="Search triggers…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="h-8 pl-8 text-sm w-40"
              />
            </div>
            <Button onClick={() => { setEditingTriggerId(null); setForm(EMPTY_FORM); setShowForm(true) }} disabled={showForm} className="whitespace-nowrap">
              <Plus className="h-4 w-4 mr-1" /> Add Trigger
            </Button>
          </>
        }
      />

      {/* Add form */}
      {showForm && (
        <div className="mb-6 rounded-xl border border-border p-4 space-y-4" style={{ background: 'hsl(var(--card))' }}>
          <p className="text-sm font-medium text-foreground">{editingTriggerId ? 'Edit trigger' : 'New trigger'}</p>
          <div className="grid grid-cols-2 gap-3">
            <div className="col-span-2">
              <p className="text-xs text-muted-foreground mb-1">Name <span className="text-muted-foreground/60">(optional)</span></p>
              <Input
                placeholder="e.g. Notify on new order"
                value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                className="h-8 text-sm"
              />
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Workflow</p>
              <select
                value={form.workflow_id}
                onChange={(e) => setForm((f) => ({ ...f, workflow_id: e.target.value }))}
                disabled={!!editingTriggerId}
                className="w-full h-8 text-sm bg-background border border-border rounded px-2 text-foreground disabled:opacity-50"
              >
                <option value="">Select workflow…</option>
                {workflows.map((w) => (
                  <option key={w.id} value={w.id}>{w.name}</option>
                ))}
              </select>
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Trigger type</p>
              <select
                value={form.trigger_type}
                onChange={(e) => setForm((f) => ({ ...f, trigger_type: e.target.value, table_id: '' }))}
                className="w-full h-8 text-sm bg-background border border-border rounded px-2 text-foreground"
              >
                {Object.entries(TRIGGER_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </div>
            {RECORD_TRIGGERS.includes(form.trigger_type) && (
              <div>
                <p className="text-xs text-muted-foreground mb-1">Table</p>
                <select
                  value={form.table_id}
                  onChange={(e) => setForm((f) => ({ ...f, table_id: e.target.value }))}
                  className="w-full h-8 text-sm bg-background border border-border rounded px-2 text-foreground"
                >
                  <option value="">Select table…</option>
                  {tables.map((t) => (
                    <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                  ))}
                </select>
              </div>
            )}
            {form.trigger_type === 'record_updated' && (
              <div>
                <p className="text-xs text-muted-foreground mb-1">Watch fields (optional, comma-separated)</p>
                <Input
                  placeholder="e.g. status, assigned_to"
                  value={form.watch_fields}
                  onChange={(e) => setForm((f) => ({ ...f, watch_fields: e.target.value }))}
                  className="h-8 text-sm"
                />
              </div>
            )}
            {form.trigger_type === 'scheduled' && (
              <div className="col-span-2">
                <p className="text-xs text-muted-foreground mb-1">Schedule</p>
                <CronPicker
                  key={editingTriggerId ?? 'new'}
                  value={form.cron_expression}
                  onChange={(cron) => setForm((f) => ({ ...f, cron_expression: cron }))}
                />
              </div>
            )}
            <div>
              <p className="text-xs text-muted-foreground mb-1">If already running</p>
              <select
                value={form.concurrency_policy}
                onChange={(e) => setForm((f) => ({ ...f, concurrency_policy: e.target.value }))}
                className="w-full h-8 text-sm bg-background border border-border rounded px-2 text-foreground"
              >
                {CONCURRENCY_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>{o.label}</option>
                ))}
              </select>
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Depends on workflow (optional)</p>
              <select
                value={form.depends_on_workflow_id}
                onChange={(e) => setForm((f) => ({ ...f, depends_on_workflow_id: e.target.value }))}
                className="w-full h-8 text-sm bg-background border border-border rounded px-2 text-foreground"
              >
                <option value="">No dependency</option>
                {workflows.filter((w) => w.id !== form.workflow_id).map((w) => (
                  <option key={w.id} value={w.id}>{w.name}</option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground mt-1">Only fires if this workflow's last run succeeded.</p>
            </div>
            <div>
              <p className="text-xs text-muted-foreground mb-1">Run timeout (minutes)</p>
              <Input
                type="number"
                min="1"
                placeholder="e.g. 10"
                value={form.timeout_minutes}
                onChange={(e) => setForm((f) => ({ ...f, timeout_minutes: e.target.value }))}
                className="h-8 text-sm"
              />
              <p className="text-[11px] text-muted-foreground mt-1">Auto-cancel if the run exceeds this duration. Leave blank to use the global default.</p>
            </div>
            <div className="col-span-2">
              <p className="text-xs text-muted-foreground mb-1">Initial context <span className="text-muted-foreground/60">(optional JSON — merged into context before the workflow runs)</span></p>
              <textarea
                rows={4}
                placeholder={'{\n  "region": "US",\n  "report_date": "2026-05-04"\n}'}
                value={form.initial_context}
                onChange={(e) => setForm((f) => ({ ...f, initial_context: e.target.value }))}
                className="w-full text-sm bg-background border border-border rounded px-2 py-1.5 text-foreground font-mono resize-y"
              />
              {form.initial_context.trim() && (() => {
                try { JSON.parse(form.initial_context); return null }
                catch { return <p className="text-[11px] text-destructive mt-1">Invalid JSON</p> }
              })()}
            </div>
          </div>
          {triggerSaveError && (
            <div className="flex items-start gap-2 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
              <span className="font-medium shrink-0">Error:</span>
              <span className="flex-1">{triggerSaveError}</span>
              <button onClick={() => setTriggerSaveError(null)} className="shrink-0 p-0.5 rounded hover:bg-destructive/20">✕</button>
            </div>
          )}
          <div className="flex gap-2">
            <Button
              onClick={() => { setTriggerSaveError(null); editingTriggerId ? updateMutation.mutate() : createMutation.mutate() }}
              disabled={!canSubmit || createMutation.isPending || updateMutation.isPending}
            >
              {(createMutation.isPending || updateMutation.isPending) && <Loader2 className="h-3.5 w-3.5 animate-spin mr-1" />}
              {editingTriggerId ? 'Update trigger' : 'Save trigger'}
            </Button>
            <Button variant="outline" onClick={closeForm}>Cancel</Button>
          </div>
        </div>
      )}

      {/* Trigger list */}
      {isLoading ? (
        <div className="flex items-center justify-center py-16">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        </div>
      ) : filteredTriggers.length === 0 && !showForm ? (
        <div className="rounded-xl border border-dashed border-border py-16 text-center">
          <Zap className="h-8 w-8 text-muted-foreground mx-auto mb-3" />
          {search ? (
            <p className="text-sm text-muted-foreground">No triggers match <span className="text-foreground">"{search}"</span></p>
          ) : (
            <>
              <p className="text-sm text-muted-foreground">No triggers yet</p>
              <p className="text-xs text-muted-foreground mt-1">Add a trigger to start a workflow automatically.</p>
            </>
          )}
        </div>
      ) : (
        <div className="space-y-2">
          {filteredTriggers.map((t: WorkflowTrigger) => (
            <div key={t.id} className="rounded-xl border border-border overflow-hidden" style={{ background: 'hsl(var(--card))' }}>
              {/* Trigger row */}
              <div className="flex items-center gap-4 px-4 py-3">
                <div className="flex items-center gap-2 shrink-0">
                  <Zap className="h-4 w-4 text-emerald-400" />
                  <span className="text-sm font-medium text-foreground">
                    {t.name ?? (TRIGGER_LABELS[t.trigger_type] ?? t.trigger_type)}
                  </span>
                  {t.name && (
                    <span className="text-xs text-muted-foreground">
                      {TRIGGER_LABELS[t.trigger_type] ?? t.trigger_type}
                    </span>
                  )}
                </div>

                {tableName(t.table_id) && (
                  <span className="text-sm text-muted-foreground">on <span className="text-foreground">{tableName(t.table_id)}</span></span>
                )}

                {t.trigger_type === 'scheduled' && (
                  <span className="text-xs text-muted-foreground" title={t.cron_expression ?? undefined}>
                    {t.cron_expression ? describeCron(parseCron(t.cron_expression)) : 'Scheduled'}
                  </span>
                )}

                {(t.trigger_config as { watch_fields?: string[] })?.watch_fields?.length ? (
                  <span className="text-xs text-muted-foreground">
                    watching: {(t.trigger_config as { watch_fields: string[] }).watch_fields.join(', ')}
                  </span>
                ) : null}

                <ArrowRight className="h-3.5 w-3.5 text-muted-foreground shrink-0" />

                <Link
                  to={`/orgs/${orgId}/apps/${appId}/workflows/${t.workflow_id}`}
                  className="text-sm text-primary hover:underline shrink-0"
                >
                  {workflowName(t.workflow_id)}
                </Link>

                <div className="ml-auto flex items-center gap-2">
                  {t.depends_on_workflow_id && (
                    <span className="text-xs text-muted-foreground" title={`Depends on: ${workflowName(t.depends_on_workflow_id)}`}>
                      needs <span className="text-foreground">{workflowName(t.depends_on_workflow_id)}</span>
                    </span>
                  )}
                  {t.concurrency_policy !== 'allow' && (
                    <span className={`text-[11px] px-2 py-0.5 rounded-full border ${t.concurrency_policy === 'skip' ? 'border-amber-500/40 text-amber-400 bg-amber-500/10' : 'border-blue-500/40 text-blue-400 bg-blue-500/10'}`}>
                      {t.concurrency_policy === 'skip' ? 'Skip if running' : 'Cancel & restart'}
                    </span>
                  )}
                  <span className={`text-[11px] px-2 py-0.5 rounded-full border ${t.is_active ? 'border-emerald-500/40 text-emerald-400 bg-emerald-500/10' : 'border-border text-muted-foreground'}`}>
                    {t.is_active ? 'Active' : 'Inactive'}
                  </span>
                  <button
                    onClick={() => setHistoryTriggerId((prev) => prev === t.id ? null : t.id)}
                    className="p-1.5 rounded hover:bg-muted text-muted-foreground hover:text-foreground transition-colors"
                    title="Run history"
                  >
                    {historyTriggerId === t.id
                      ? <ChevronUp className="h-3.5 w-3.5" />
                      : <Clock className="h-3.5 w-3.5" />}
                  </button>
                  <button
                    onClick={() => startEdit(t)}
                    disabled={showForm}
                    className="p-1.5 rounded hover:bg-muted text-muted-foreground hover:text-foreground transition-colors disabled:opacity-40"
                    title="Edit trigger"
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    onClick={() => deleteMutation.mutate({ workflowId: t.workflow_id, triggerId: t.id })}
                    disabled={deleteMutation.isPending}
                    className="p-1.5 rounded hover:bg-destructive/10 text-muted-foreground hover:text-destructive transition-colors"
                    title="Delete trigger"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>

              {/* History panel */}
              {historyTriggerId === t.id && (
                <div className="border-t border-border px-4 py-3 space-y-1">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-xs text-muted-foreground">Recent runs</span>
                    <button
                      onClick={() => {
                        qc.invalidateQueries({ queryKey: ['workflow-runs', historyTriggerId] })
                      }}
                      className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-foreground transition-colors"
                      title="Refresh"
                    >
                      <svg className="h-3.5 w-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16"/><path d="M8 16H3v5"/>
                      </svg>
                    </button>
                  </div>

                  {historyRuns.length === 0 ? null : (
                    historyRuns.map((run: WorkflowRun) => {
                      const isSuccess = run.status === 'success'
                      const isFailed = run.status === 'failed'
                      const isSkipped = run.status === 'skipped'
                      const isRunning = run.status === 'running'
                      const isPartial = run.status === 'partial'
                      const statusColor =
                        isSuccess ? 'text-emerald-400' :
                        isFailed  ? 'text-destructive' :
                        isSkipped ? 'text-amber-400' :
                        isRunning ? 'text-blue-400' :
                        isPartial ? 'text-amber-400' :
                        'text-muted-foreground'
                      return (
                        <div key={run.id} className="flex items-center gap-3 text-xs py-1">
                          {isSuccess ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400 shrink-0" />
                          ) : isFailed ? (
                            <XCircle className="h-3.5 w-3.5 text-destructive shrink-0" />
                          ) : isSkipped ? (
                            <span className="h-3.5 w-3.5 text-amber-400 shrink-0 text-[10px] font-bold leading-none flex items-center">—</span>
                          ) : isRunning ? (
                            <Loader2 className="h-3.5 w-3.5 text-blue-400 animate-spin shrink-0" />
                          ) : isPartial ? (
                            <CheckCircle2 className="h-3.5 w-3.5 text-amber-400 shrink-0" />
                          ) : (
                            <Loader2 className="h-3.5 w-3.5 text-muted-foreground animate-spin shrink-0" />
                          )}
                          <span className="text-muted-foreground shrink-0">
                            {formatRunTime(run.triggered_at)}
                          </span>
                          <span className={statusColor}>{run.status}</span>
                          {run.trigger_name ? (
                            <span className="text-muted-foreground text-[11px]">{run.trigger_name}</span>
                          ) : (
                            <span className="text-muted-foreground text-[11px]">{run.trigger_type}</span>
                          )}
                          {run.duration_ms != null && run.duration_ms > 0 && (
                            <span className="text-muted-foreground">
                              {run.duration_ms < 1000 ? `${run.duration_ms}ms` : `${(run.duration_ms / 1000).toFixed(1)}s`}
                            </span>
                          )}
                          {run.error && !isSkipped && (
                            <span className="text-destructive truncate max-w-[160px]" title={run.error}>{run.error}</span>
                          )}
                          {isSkipped && run.error && (
                            <span className="text-amber-400/70 truncate max-w-[160px] text-[11px]" title={run.error}>{run.error}</span>
                          )}
                          <div className="ml-auto flex items-center gap-2 shrink-0">
                            <Link
                              to={`/orgs/${orgId}/apps/${appId}/workflow-runs?run=${run.id}`}
                              className="text-muted-foreground hover:text-foreground transition-colors"
                              title="View run details"
                            >
                              <ExternalLink className="h-3 w-3" />
                            </Link>
                            {isRunning && (
                              <button
                                onClick={() => cancelRunMutation.mutate(run.id)}
                                disabled={cancelRunMutation.isPending}
                                className="text-[11px] px-2 py-0.5 rounded border border-destructive/40 text-destructive hover:bg-destructive/10 transition-colors"
                                title="Force cancel this run"
                              >
                                Cancel
                              </button>
                            )}
                          </div>
                        </div>
                      )
                    })
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
