import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useMemo, useRef } from 'react'
import { ArrowLeft, Save, Clock, ChevronLeft, ChevronRight, Search, X } from 'lucide-react'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { useAuthStore } from '@/store/authStore'
import { GlobalFilterPanel, useScopeChain } from '@/components/ui/GlobalFilterPanel'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import type { TimesheetConfig } from '@/types/report'

export type { TimesheetConfig }

// ── Date helpers (no external library) ───────────────────────────────────────

function getMondayOf(date: Date): Date {
  const d = new Date(date)
  const day = d.getDay()
  const diff = day === 0 ? -6 : 1 - day
  d.setDate(d.getDate() + diff)
  d.setHours(0, 0, 0, 0)
  return d
}

function addDays(date: Date, n: number): Date {
  const d = new Date(date)
  d.setDate(d.getDate() + n)
  return d
}

function toDateStr(date: Date): string {
  return date.toISOString().slice(0, 10)
}

function formatDayHeader(date: Date): string {
  return date.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' })
}

function formatWeekRange(weekStart: Date): string {
  const end = addDays(weekStart, 6)
  const startStr = weekStart.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
  const endStr = end.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
  return `${startStr} – ${endStr}`
}

function isToday(date: Date): boolean {
  return toDateStr(date) === toDateStr(new Date())
}

// ── WeekJumpPicker ────────────────────────────────────────────────────────────

const MONTHS_SHORT = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']

export function WeekJumpPicker({
  weekStart,
  onJump,
  label,
}: {
  weekStart: Date
  onJump: (monday: Date) => void
  label: string
}) {
  const [open, setOpen] = useState(false)
  const [pickerYear, setPickerYear] = useState(weekStart.getFullYear())
  const ref = useRef<HTMLDivElement>(null)

  // Close on outside click
  useEffect(() => {
    if (!open) return
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open])

  const jumpToMonth = (year: number, month: number) => {
    // Jump to Monday of the week containing the 1st of the selected month
    const d = new Date(year, month, 1)
    const day = d.getDay()
    const diff = day === 0 ? -6 : 1 - day
    d.setDate(d.getDate() + diff)
    d.setHours(0, 0, 0, 0)
    onJump(d)
    setOpen(false)
  }

  const currentMonth = weekStart.getMonth()
  const currentYear = weekStart.getFullYear()

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => { setPickerYear(currentYear); setOpen((v) => !v) }}
        className="text-xs text-foreground font-medium px-2 py-0.5 rounded hover:bg-muted/50 hover:text-primary transition-colors"
      >
        {label} ▾
      </button>
      {open && (
        <div className="absolute z-50 top-full left-1/2 -translate-x-1/2 mt-1 p-3 rounded-lg border border-border bg-surface shadow-xl w-56">
          {/* Year navigation */}
          <div className="flex items-center justify-between mb-2">
            <button
              onClick={() => setPickerYear((y) => y - 1)}
              className="p-0.5 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="text-xs font-semibold text-foreground">{pickerYear}</span>
            <button
              onClick={() => setPickerYear((y) => y + 1)}
              className="p-0.5 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
          {/* Month grid */}
          <div className="grid grid-cols-3 gap-1">
            {MONTHS_SHORT.map((ml, mi) => {
              const isSelected = pickerYear === currentYear && mi === currentMonth
              return (
                <button
                  key={ml}
                  onClick={() => jumpToMonth(pickerYear, mi)}
                  className={cn(
                    'text-xs px-1 py-1.5 rounded transition-colors',
                    isSelected
                      ? 'bg-primary text-primary-foreground'
                      : 'text-foreground hover:bg-muted/50',
                  )}
                >
                  {ml}
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

// ── TimesheetCell ─────────────────────────────────────────────────────────────

function TimesheetCell({
  hours,
  isPreview,
  onSave,
}: {
  hours: number | null
  isPreview: boolean
  onSave?: (hours: number) => void
}) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  // Guard against double-fire: Enter key calls commit, which unmounts the input,
  // which triggers onBlur, which would call commit a second time.
  const committed = useRef(false)

  const startEdit = () => {
    if (isPreview || !onSave) return
    committed.current = false
    setValue(hours != null && hours > 0 ? String(hours) : '')
    setEditing(true)
  }

  const commit = () => {
    if (committed.current) return
    committed.current = true
    setEditing(false)
    const n = parseFloat(value)
    if (!isNaN(n) && n >= 0) onSave?.(n)
    else if (value === '' && hours != null) onSave?.(0)
  }

  if (editing) {
    return (
      <td className="border border-border p-0">
        <input
          autoFocus
          type="number"
          min={0}
          step={0.5}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit()
            if (e.key === 'Escape') { committed.current = true; setEditing(false) }
          }}
          className="w-full h-full px-2 py-1.5 text-xs text-center bg-primary/10 outline-none focus:ring-1 focus:ring-primary border-0 min-w-[56px]"
        />
      </td>
    )
  }

  return (
    <td
      onClick={startEdit}
      className={cn(
        'border border-border px-2 py-1.5 text-xs text-center min-w-[56px]',
        !isPreview && onSave && 'cursor-pointer hover:bg-muted/30',
        hours != null && hours > 0 ? 'text-foreground font-medium' : 'text-transparent',
      )}
    >
      {hours != null && hours > 0 ? hours : (
        !isPreview && onSave ? <span className="text-muted-foreground/20 group-hover:text-muted-foreground/40">+</span> : ''
      )}
    </td>
  )
}

// ── TimesheetGrid (exported for dashboard widget) ────────────────────────────

export function TimesheetGrid({
  config,
  records,
  rowItems,
  rowTableFields,
  weekStart,
  orgId,
  appId,
  rowTableId,
  isPreview = false,
  onUpsert,
  searchText,
  showEntriesOnly,
  myEntriesOnly,
  currentUserId,
}: {
  config: TimesheetConfig
  records: Record<string, unknown>[]
  rowItems: Record<string, unknown>[]
  rowTableFields?: { name: string; field_type: string; is_primary_key?: boolean; linked_form_id?: string | null }[]
  weekStart: Date
  orgId?: string
  appId?: string
  rowTableId?: string
  isPreview?: boolean
  onUpsert?: (dateStr: string, rowId: string, hours: number, existingId?: string) => void
  searchText?: string
  showEntriesOnly?: boolean
  myEntriesOnly?: boolean
  currentUserId?: string
}) {
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart, i)), [weekStart])
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string } | null>(null)

  // Resolve row label field — prefer schema-based lookup, fall back to key heuristic
  const SYSTEM = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])
  const labelField = useMemo(() => {
    if (rowTableFields?.length) {
      const TEXT_TYPES = new Set(['text', 'varchar', 'string', 'email', 'url', 'phone', 'textarea'])
      const eligible = rowTableFields.filter(
        (f) => !f.is_primary_key && !SYSTEM.has(f.name),
      )
      // Prefer a field literally named "name" or "title", then first text-like field, then any
      return (
        eligible.find((f) => f.name === 'name' || f.name === 'title')?.name ??
        eligible.find((f) => TEXT_TYPES.has(f.field_type))?.name ??
        eligible[0]?.name ??
        null
      )
    }
    if (!rowItems.length) return null
    const first = rowItems[0]
    return Object.keys(first).find((k) => !SYSTEM.has(k) && k !== 'id') ?? null
  }, [rowTableFields, rowItems])

  const labelFieldLinkedFormId = useMemo(() =>
    labelField ? (rowTableFields?.find((f) => f.name === labelField)?.linked_form_id ?? null) : null,
  [labelField, rowTableFields])

  const rowLabels = useMemo(() => {
    const map: Record<string, string> = {}
    for (const item of rowItems) {
      const id = String(item['id'] ?? '')
      map[id] = labelField && item[labelField] != null ? String(item[labelField]) : id.slice(0, 8)
    }
    return map
  }, [rowItems, labelField])

  // Group records: rowId → dateStr → records[]
  const grouped = useMemo(() => {
    const map: Record<string, Record<string, Record<string, unknown>[]>> = {}
    for (const r of records) {
      const rowId = String(r[config.row_field] ?? '')
      const dateStr = String(r[config.date_field] ?? '').slice(0, 10)
      if (!rowId || !dateStr) continue
      if (!map[rowId]) map[rowId] = {}
      if (!map[rowId][dateStr]) map[rowId][dateStr] = []
      map[rowId][dateStr].push(r)
    }
    return map
  }, [records, config])

  // Row IDs: union of records + rowItems (so empty rows still show if in rowItems)
  const rowIds = useMemo(() => {
    const fromRecords = records.map((r) => String(r[config.row_field] ?? '')).filter(Boolean)
    const fromItems = rowItems.map((r) => String(r['id'] ?? '')).filter(Boolean)
    return [...new Set([...fromRecords, ...fromItems])]
  }, [records, rowItems, config])

  const getCellHours = (rowId: string, dateStr: string): number | null => {
    const cellRecs = grouped[rowId]?.[dateStr] ?? []
    if (!cellRecs.length) return null
    const total = cellRecs.reduce((s, r) => s + (Number(r[config.hours_field]) || 0), 0)
    return total
  }

  const getRowTotal = (rowId: string): number =>
    days.reduce((sum, d) => sum + (getCellHours(rowId, toDateStr(d)) ?? 0), 0)

  const getDayTotal = (ids: string[], dateStr: string): number =>
    ids.reduce((sum, rowId) => sum + (getCellHours(rowId, dateStr) ?? 0), 0)

  // ── Advanced search filtering ─────────────────────────────────────────────
  const filteredRowIds = useMemo(() => {
    let ids = rowIds
    // Filter by owner (my entries only)
    if (myEntriesOnly && currentUserId && config.owner_field) {
      const ownerField = config.owner_field
      const myRowIds = new Set(
        records
          .filter(r => String(r[ownerField] ?? '') === currentUserId)
          .map(r => String(r[config.row_field] ?? ''))
          .filter(Boolean)
      )
      ids = ids.filter(id => myRowIds.has(id))
    }
    // Filter by search text (match row label)
    if (searchText?.trim()) {
      const lower = searchText.trim().toLowerCase()
      ids = ids.filter(id => (rowLabels[id] ?? id).toLowerCase().includes(lower))
    }
    // Filter to only rows with hours this week
    if (showEntriesOnly) {
      ids = ids.filter(id => days.some(d => (getCellHours(id, toDateStr(d)) ?? 0) > 0))
    }
    return ids
  }, [rowIds, myEntriesOnly, currentUserId, config, records, searchText, rowLabels, showEntriesOnly, days])

  const grandTotal = filteredRowIds.reduce((sum, rowId) => sum + getRowTotal(rowId), 0)

  if (!config.date_field || !config.hours_field || !config.row_field) {
    return (
      <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">
        Configure Date, Hours, and Row fields to preview the timesheet
      </div>
    )
  }

  return (
    <>
    <div className="overflow-x-auto rounded-lg border border-border bg-card">
      <table className="w-full border-collapse text-xs">
        <thead>
          <tr className="bg-surface border-b border-border">
            <th className="text-left px-3 py-2 text-xs font-semibold text-muted-foreground border-r border-border min-w-[160px]">
              Task / Project
            </th>
            {days.map((d) => {
              const today = isToday(d)
              return (
                <th
                  key={toDateStr(d)}
                  className={cn(
                    'px-2 py-2 text-xs font-semibold text-center border-r border-border whitespace-nowrap min-w-[64px]',
                    today ? 'text-primary bg-primary/5' : 'text-muted-foreground',
                  )}
                >
                  {formatDayHeader(d)}
                </th>
              )
            })}
            <th className="px-3 py-2 text-xs font-semibold text-right text-muted-foreground min-w-[56px]">
              Total
            </th>
          </tr>
        </thead>
        <tbody>
          {filteredRowIds.length === 0 ? (
            <tr>
              <td colSpan={9} className="text-center py-10 text-muted-foreground text-xs">
                {rowIds.length === 0 ? 'No data for this week' : 'No rows match your search'}
              </td>
            </tr>
          ) : (
            filteredRowIds.map((rowId, ri) => {
              const rowTotal = getRowTotal(rowId)
              return (
                <tr
                  key={rowId}
                  className={cn(
                    'group border-b border-border/50',
                    ri % 2 === 0 ? 'bg-background' : 'bg-surface',
                  )}
                >
                  <td className="px-3 py-1.5 font-medium text-foreground border-r border-border truncate max-w-[200px]">
                    {labelFieldLinkedFormId && appId && rowTableId ? (
                      <button
                        type="button"
                        onClick={() => setFormPopup({ formId: labelFieldLinkedFormId, recordId: rowId })}
                        className="text-accent hover:underline text-left truncate w-full"
                      >
                        {rowLabels[rowId] ?? rowId.slice(0, 8)}
                      </button>
                    ) : (
                      rowLabels[rowId] ?? rowId.slice(0, 8)
                    )}
                  </td>
                  {days.map((d) => {
                    const dateStr = toDateStr(d)
                    const hours = getCellHours(rowId, dateStr)
                    const existingId = grouped[rowId]?.[dateStr]?.[0]
                      ? String(grouped[rowId][dateStr][0]['id'] ?? '')
                      : undefined
                    return (
                      <TimesheetCell
                        key={dateStr}
                        hours={hours}
                        isPreview={isPreview}
                        onSave={onUpsert ? (h) => onUpsert(dateStr, rowId, h, existingId) : undefined}
                      />
                    )
                  })}
                  <td className="px-3 py-1.5 text-right font-semibold text-foreground border-l border-border">
                    {rowTotal > 0 ? `${rowTotal}h` : ''}
                  </td>
                </tr>
              )
            })
          )}
        </tbody>
        <tfoot>
          <tr className="bg-surface border-t-2 border-border font-semibold">
            <td className="px-3 py-2 text-xs font-semibold text-muted-foreground border-r border-border">
              Total
            </td>
            {days.map((d) => {
              const dateStr = toDateStr(d)
              const total = getDayTotal(filteredRowIds, dateStr)
              return (
                <td key={dateStr} className="px-2 py-2 text-xs text-center border-r border-border text-foreground">
                  {total > 0 ? `${total}h` : ''}
                </td>
              )
            })}
            <td className="px-3 py-2 text-right text-xs text-foreground border-l border-border">
              {grandTotal > 0 ? `${grandTotal}h` : ''}
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
    {formPopup && appId && rowTableId && (
      <FormPopupModal
        formId={formPopup.formId}
        tableId={rowTableId}
        recordId={formPopup.recordId}
        orgId={orgId!}
        appId={appId}
        onClose={() => setFormPopup(null)}
        onSuccess={() => setFormPopup(null)}
      />
    )}
    </>
  )
}

// ── Builder Page ──────────────────────────────────────────────────────────────

const SYSTEM_FIELDS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])
const selClass = 'w-full h-8 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

export function TimesheetBuilderPage() {
  const { orgId, appId, timesheetId } = useParams<{ orgId: string; appId: string; timesheetId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const currentUser = useAuthStore((s) => s.user)

  const { data: timesheet } = useQuery({
    queryKey: ['report', timesheetId],
    queryFn: () => reportsApi.get(orgId!, appId!, timesheetId!),
    enabled: !!timesheetId,
  })

  const remoteConfig = timesheet?.config as TimesheetConfig | undefined

  const [cfg, setCfg] = useState<TimesheetConfig>({
    table_id: '',
    date_field: '',
    hours_field: '',
    row_field: '',
  })
  const [initialized, setInitialized] = useState(false)
  const [weekStart, setWeekStart] = useState<Date>(() => getMondayOf(new Date()))
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saved' | 'error'>('idle')

  useEffect(() => {
    if (remoteConfig && !initialized) {
      setCfg({
        // Reports created by the App Builder before it set config.table_id
        // carry the table only on the report itself.
        table_id: remoteConfig.table_id || timesheet?.table_id || '',
        date_field: remoteConfig.date_field ?? '',
        hours_field: remoteConfig.hours_field ?? '',
        row_field: remoteConfig.row_field ?? '',
        row_table_id: remoteConfig.row_table_id,
        description_field: remoteConfig.description_field,
        owner_field: remoteConfig.owner_field,
      })
      setInitialized(true)
    }
  }, [remoteConfig, initialized, timesheet?.table_id])

  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg.table_id],
    queryFn: () => tablesApi.get(orgId!, cfg.table_id),
    enabled: !!cfg.table_id,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(tableInfo, orgId!)

  const { data: allRecordsResult } = useQuery({
    queryKey: ['all-records', cfg.table_id, scopeChain],
    queryFn: () => tablesApi.listRecords(orgId!, cfg.table_id, {
      page_size: 2000,
      scope_chain: scopeChain ?? undefined,
    }),
    enabled: !!cfg.table_id,
    staleTime: 15_000,
  })
  const allRecords = allRecordsResult?.items ?? []

  // All tables in app (for row source picker)
  const { data: appTables } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 300_000,
  })

  // Related table for row labels — auto from field metadata, or manual override
  const rowFieldMeta = (tableInfo?.fields ?? []).find((f) => f.name === cfg.row_field)
  const autoRelatedTableId = rowFieldMeta?.field_type === 'relation' ? (rowFieldMeta.related_table_id ?? null) : null
  const effectiveRowTableId = autoRelatedTableId ?? cfg.row_table_id ?? null

  const { data: rowRelatedInfo } = useQuery({
    queryKey: ['table', effectiveRowTableId],
    queryFn: () => tablesApi.get(orgId!, effectiveRowTableId!),
    enabled: !!effectiveRowTableId,
    staleTime: 300_000,
  })

  const { data: rowItemsResult } = useQuery({
    queryKey: ['all-records', effectiveRowTableId],
    queryFn: () => tablesApi.listRecords(orgId!, effectiveRowTableId!, { page_size: 500 }),
    enabled: !!effectiveRowTableId,
    staleTime: 60_000,
  })
  const rowItems = rowItemsResult?.items ?? []

  const saveMutation = useMutation({
    mutationFn: () => reportsApi.update(orgId!, appId!, timesheetId!, { config: cfg, table_id: cfg.table_id }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['report', timesheetId] })
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setSaveStatus('saved')
      setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('error'),
  })

  const [searchText, setSearchText] = useState('')
  const [showEntriesOnly, setShowEntriesOnly] = useState(false)
  const [myEntriesOnly, setMyEntriesOnly] = useState(false)

  const upsertMutation = useMutation({
    mutationFn: async ({ dateStr, rowId, hours, existingId }: { dateStr: string; rowId: string; hours: number; existingId?: string }) => {
      if (existingId) {
        return tablesApi.updateRecord(orgId!, cfg.table_id, existingId, {
          [cfg.hours_field]: hours,
        })
      }
      return tablesApi.createRecord(orgId!, cfg.table_id, {
        [cfg.date_field]: dateStr,
        [cfg.row_field]: rowId,
        [cfg.hours_field]: hours,
        ...(cfg.owner_field && currentUser ? { [cfg.owner_field]: currentUser.id } : {}),
      })
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', cfg.table_id] }),
  })

  const fields = (tableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name))
  const dateFields = fields.filter((f) => ['date', 'datetime', 'timestamp'].includes(f.field_type))
  const numberFields = fields.filter((f) => ['number', 'integer', 'float', 'decimal'].includes(f.field_type))
  const relationFields = fields.filter((f) => !['date', 'datetime', 'timestamp', 'number', 'integer', 'float', 'decimal', 'boolean', 'checkbox', 'svg', 'file', 'formula'].includes(f.field_type))
  const textFields = fields.filter((f) => ['text', 'longtext', 'email'].includes(f.field_type))
  const userFields = fields.filter((f) => f.field_type === 'user')

  const prevWeek = () => setWeekStart((w) => addDays(w, -7))
  const nextWeek = () => setWeekStart((w) => addDays(w, 7))
  const goToday = () => setWeekStart(getMondayOf(new Date()))

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-5 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/timesheets`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="flex items-center gap-2 flex-1">
          <Clock className="h-5 w-5 text-primary" />
          <h1 className="text-xl font-semibold text-foreground">{timesheet?.name ?? 'Timesheet Builder'}</h1>
        </div>
        <Button
          size="sm"
          onClick={() => saveMutation.mutate()}
          isLoading={saveMutation.isPending}
          variant={saveStatus === 'error' ? 'destructive' : saveStatus === 'saved' ? 'outline' : 'default'}
        >
          <Save className="h-3.5 w-3.5" />
          {saveStatus === 'saved' ? 'Saved!' : saveStatus === 'error' ? 'Failed' : 'Save'}
        </Button>
      </div>

      <div className="flex gap-5 flex-1 min-h-0 overflow-hidden">
        {/* ── Left: config panel ──────────────────────────────────────────── */}
        <div className="w-72 shrink-0 flex flex-col gap-5 overflow-y-auto">

          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Field Mapping</p>
            <div className="space-y-3">

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Date field <span className="text-muted-foreground">(determines the day column)</span>
                </label>
                <select
                  value={cfg.date_field}
                  onChange={(e) => setCfg((p) => ({ ...p, date_field: e.target.value }))}
                  className={selClass}
                >
                  <option value="">— select a field —</option>
                  {dateFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Hours field <span className="text-muted-foreground">(cell value)</span>
                </label>
                <select
                  value={cfg.hours_field}
                  onChange={(e) => setCfg((p) => ({ ...p, hours_field: e.target.value }))}
                  className={selClass}
                >
                  <option value="">— select a field —</option>
                  {numberFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Row field <span className="text-muted-foreground">(task or project)</span>
                </label>
                <select
                  value={cfg.row_field}
                  onChange={(e) => setCfg((p) => ({ ...p, row_field: e.target.value }))}
                  className={selClass}
                >
                  <option value="">— select a field —</option>
                  {relationFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
                {autoRelatedTableId && rowRelatedInfo && (
                  <p className="text-[10px] text-muted-foreground px-1">→ {rowRelatedInfo.name}</p>
                )}
              </div>

              {/* Row source table — shown when relation field has no auto-detected related_table_id */}
              {cfg.row_field && !autoRelatedTableId && (
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">
                    Row source table <span className="text-muted-foreground">(which table provides the rows?)</span>
                  </label>
                  <select
                    value={cfg.row_table_id ?? ''}
                    onChange={(e) => setCfg((p) => ({ ...p, row_table_id: e.target.value || undefined }))}
                    className={selClass}
                  >
                    <option value="">— select a table —</option>
                    {(appTables ?? [])
                      .filter((t) => t.id !== cfg.table_id)
                      .map((t) => <option key={t.id} value={t.id}>{t.display_name || t.name}</option>)}
                  </select>
                  {rowRelatedInfo && (
                    <p className="text-[10px] text-muted-foreground px-1">→ {rowRelatedInfo.name}</p>
                  )}
                </div>
              )}

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Notes field <span className="text-muted-foreground">(optional)</span>
                </label>
                <select
                  value={cfg.description_field ?? ''}
                  onChange={(e) => setCfg((p) => ({ ...p, description_field: e.target.value || undefined }))}
                  className={selClass}
                >
                  <option value="">— none —</option>
                  {textFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Owner field <span className="text-muted-foreground">(optional · auto-filled on create)</span>
                </label>
                <select
                  value={cfg.owner_field ?? ''}
                  onChange={(e) => setCfg((p) => ({ ...p, owner_field: e.target.value || undefined }))}
                  className={selClass}
                >
                  <option value="">— none —</option>
                  {userFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

            </div>
          </section>

          <GlobalFilterPanel orgId={orgId!} />
        </div>

        {/* ── Right: live preview ──────────────────────────────────────────── */}
        <div className="flex-1 min-w-0 overflow-auto">
          <div className="flex items-center justify-between mb-3">
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">
              Live Preview
              <span className="ml-2 normal-case font-normal text-muted-foreground/60">
                ({allRecords.length} records · click cells to edit)
              </span>
            </p>

            {/* Advanced search + week navigation */}
            <div className="flex items-center gap-2">
              {/* Search input */}
              <div className="relative">
                <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground pointer-events-none" />
                <input
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="Search rows…"
                  className="h-7 pl-6 pr-6 text-xs rounded-md border border-input bg-background text-foreground placeholder:text-muted-foreground/60 outline-none focus:ring-1 focus:ring-ring w-36"
                />
                {searchText && (
                  <button
                    onClick={() => setSearchText('')}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </div>

              {/* Filter toggles */}
              <button
                onClick={() => setShowEntriesOnly((v) => !v)}
                className={cn(
                  'h-7 px-2.5 text-xs rounded-md border transition-colors',
                  showEntriesOnly
                    ? 'bg-primary/10 border-primary/40 text-primary'
                    : 'border-input text-muted-foreground hover:text-foreground hover:border-border',
                )}
              >
                This week only
              </button>

              {cfg.owner_field && (
                <button
                  onClick={() => setMyEntriesOnly((v) => !v)}
                  className={cn(
                    'h-7 px-2.5 text-xs rounded-md border transition-colors',
                    myEntriesOnly
                      ? 'bg-primary/10 border-primary/40 text-primary'
                      : 'border-input text-muted-foreground hover:text-foreground hover:border-border',
                  )}
                >
                  My entries
                </button>
              )}

              <div className="w-px h-5 bg-border mx-0.5" />

              {/* Week navigation */}
            <div className="flex items-center gap-1.5">
              <button
                onClick={prevWeek}
                className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              >
                <ChevronLeft className="h-4 w-4" />
              </button>
              <button
                onClick={goToday}
                className="px-2 py-0.5 text-xs rounded-md border border-border text-muted-foreground hover:text-foreground hover:border-primary/50 transition-colors"
              >
                Today
              </button>
              <WeekJumpPicker
                weekStart={weekStart}
                onJump={setWeekStart}
                label={formatWeekRange(weekStart)}
              />
              <button
                onClick={nextWeek}
                className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              >
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
            </div>
          </div>

          <TimesheetGrid
            config={cfg}
            records={allRecords as Record<string, unknown>[]}
            rowItems={rowItems as Record<string, unknown>[]}
            rowTableFields={rowRelatedInfo?.fields}
            weekStart={weekStart}
            orgId={orgId!}
            appId={appId!}
            rowTableId={effectiveRowTableId ?? undefined}
            isPreview={false}
            onUpsert={(dateStr, rowId, hours, existingId) => upsertMutation.mutate({ dateStr, rowId, hours, existingId })}
            searchText={searchText}
            showEntriesOnly={showEntriesOnly}
            myEntriesOnly={myEntriesOnly}
            currentUserId={currentUser?.id}
          />
        </div>
      </div>
    </div>
  )
}
