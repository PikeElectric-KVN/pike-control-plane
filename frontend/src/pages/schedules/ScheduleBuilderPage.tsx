import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useMemo, useRef } from 'react'
import { ArrowLeft, Save, CalendarDays, ChevronLeft, ChevronRight, List, Search, X } from 'lucide-react'
import {
  DndContext, DragOverlay, closestCenter, PointerSensor,
  useSensor, useSensors, useDroppable, useDraggable,
  type DragEndEvent, type DragStartEvent,
} from '@dnd-kit/core'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { GlobalFilterPanel, useScopeChain } from '@/components/ui/GlobalFilterPanel'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'

// ── Types ─────────────────────────────────────────────────────────────────────

export interface ScheduleConfig {
  table_id: string
  date_field: string
  end_date_field?: string
  title_field: string
  color_field?: string
  // Index signature so ScheduleConfig is assignable to Report.config.
  [key: string]: unknown
}

// ── Event colours ─────────────────────────────────────────────────────────────

const EVENT_COLORS = [
  'bg-[hsl(var(--accent)/0.8)] text-white',
  'bg-[hsl(var(--success)/0.8)] text-white',
  'bg-[hsl(var(--warning)/0.8)] text-white',
  'bg-[hsl(var(--info)/0.8)] text-white',
  'bg-[hsl(var(--destructive)/0.8)] text-white',
]

function hashStr(s: string): number {
  let h = 0
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0
  return Math.abs(h)
}

function colorForValue(val: string | undefined): string {
  if (!val) return EVENT_COLORS[0]
  return EVENT_COLORS[hashStr(val) % EVENT_COLORS.length]
}

// ── Date helpers ──────────────────────────────────────────────────────────────

function toDateStr(v: unknown): string | null {
  if (!v) return null
  const d = new Date(String(v))
  if (isNaN(d.getTime())) return null
  return d.toISOString().slice(0, 10)
}

function formatNewDate(date: Date, fieldType: 'date' | 'datetime'): string {
  const iso = date.toISOString().slice(0, 10)
  return fieldType === 'date' ? iso : `${iso}T00:00:00`
}

function addDays(date: Date, n: number): Date {
  const d = new Date(date)
  d.setDate(d.getDate() + n)
  return d
}

function diffDays(fromStr: string, toStr: string): number {
  const from = new Date(fromStr + 'T00:00:00')
  const to = new Date(toStr + 'T00:00:00')
  return Math.round((to.getTime() - from.getTime()) / 86400000)
}

/**
 * A chip/bar is both draggable (reschedule) and clickable (open the record), and
 * a pointer-up after a drag still fires a `click`. dnd-kit's PointerSensor only
 * activates past a distance threshold, so the same threshold cleanly separates
 * the two: if the pointer never travelled that far, it was a click.
 *
 * Returns handlers to spread AFTER `{...listeners}` — the pointerdown chains
 * through to dnd-kit so dragging keeps working.
 */
function useClickWithoutDrag(
  onOpen: (() => void) | undefined,
  // dnd-kit types its listener map as `Record<string, Function>`, which is not
  // callable under strict mode — hence the cast at the call below. The type
  // itself isn't exported from the package root, so borrow it from the hook.
  listeners: ReturnType<typeof useDraggable>['listeners'],
  threshold: number,
) {
  const downAt = useRef<{ x: number; y: number } | null>(null)
  return {
    onPointerDown: (e: React.PointerEvent) => {
      downAt.current = { x: e.clientX, y: e.clientY }
      ;(listeners?.onPointerDown as ((event: React.PointerEvent) => void) | undefined)?.(e)
    },
    onClick: (e: React.MouseEvent) => {
      if (!onOpen) return
      const d = downAt.current
      if (d && Math.hypot(e.clientX - d.x, e.clientY - d.y) >= threshold) return
      onOpen()
    },
  }
}

// ═══════════════════════════════════════════════════════════════════════════════
// CALENDAR VIEW
// ═══════════════════════════════════════════════════════════════════════════════

// ── Draggable event chip ───────────────────────────────────────────────────────

function DraggableChip({
  recordId, title, colorClass, isPreview, currentDate, onOpen,
}: {
  recordId: string; title: string; colorClass: string; isPreview: boolean; currentDate: string
  onOpen?: (recordId: string) => void
}) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: recordId,
    data: { currentDate },
    disabled: isPreview,
  })
  const clickable = !isPreview && !!onOpen
  const click = useClickWithoutDrag(clickable ? () => onOpen!(recordId) : undefined, listeners, 8)

  return (
    <div
      ref={setNodeRef}
      style={{ opacity: isDragging ? 0.25 : 1 }}
      className={cn(
        'text-[10px] px-1.5 py-0.5 rounded-sm truncate font-medium leading-tight select-none',
        colorClass,
        !isPreview && 'cursor-grab active:cursor-grabbing',
        clickable && 'hover:brightness-110',
      )}
      title={clickable ? `${title} — click to open, drag to reschedule` : title}
      {...attributes}
      {...listeners}
      {...click}
    >
      {title}
    </div>
  )
}

function CalChipGhost({ title, colorClass }: { title: string; colorClass: string }) {
  return (
    <div className={cn(
      'text-[10px] px-1.5 py-0.5 rounded-sm font-medium leading-tight shadow-lg rotate-2 w-28 cursor-grabbing select-none',
      colorClass,
    )}>
      {title}
    </div>
  )
}

// ── Droppable day cell ────────────────────────────────────────────────────────

function DroppableDay({
  dateStr, dayNum, isToday, isCurrentMonth, events, colorField, isPreview, onOpenRecord,
}: {
  dateStr: string; dayNum: number; isToday: boolean; isCurrentMonth: boolean
  events: { id: string; title: string; colorVal: string | undefined }[]
  colorField: string | undefined; isPreview: boolean
  onOpenRecord?: (recordId: string) => void
}) {
  const { setNodeRef, isOver } = useDroppable({ id: dateStr })
  const visible = events.slice(0, 3)
  const overflow = events.length - 3

  return (
    <div
      ref={setNodeRef}
      className={cn(
        'min-h-[80px] p-1 border-b border-r border-border/30 flex flex-col gap-0.5 transition-colors',
        isToday && 'bg-primary/5',
        !isCurrentMonth && 'opacity-40',
        isOver && !isPreview && 'bg-info/10 ring-1 ring-inset ring-info/40',
      )}
    >
      <span className={cn(
        'text-[10px] font-medium self-start leading-none mb-0.5',
        isToday
          ? 'bg-primary text-primary-foreground rounded-full w-4 h-4 flex items-center justify-center text-[9px]'
          : 'text-muted-foreground',
      )}>
        {dayNum}
      </span>
      {visible.map((ev) => (
        <DraggableChip
          key={ev.id}
          recordId={ev.id}
          title={ev.title}
          colorClass={colorForValue(colorField ? ev.colorVal : undefined)}
          isPreview={isPreview}
          currentDate={dateStr}
          onOpen={onOpenRecord}
        />
      ))}
      {overflow > 0 && (
        <span className="text-[9px] text-muted-foreground/60 px-1">+{overflow} more</span>
      )}
    </div>
  )
}

// ── Calendar board ────────────────────────────────────────────────────────────

export function ScheduleBoard({
  config, records, orgId, isPreview = false, onOpenRecord,
}: {
  config: ScheduleConfig; records: Record<string, unknown>[]; orgId?: string; isPreview?: boolean
  /** Clicking a chip opens that record. Drag-to-reschedule is unaffected — see
   *  `useClickWithoutDrag`. Omitted in the builder preview. */
  onOpenRecord?: (recordId: string) => void
}) {
  const qc = useQueryClient()
  const [year, setYear] = useState(() => new Date().getFullYear())
  const [month, setMonth] = useState(() => new Date().getMonth())
  const [showPicker, setShowPicker] = useState(false)
  const [pickerYear, setPickerYear] = useState(() => new Date().getFullYear())
  const autoNavigated = useRef(false)

  const [pendingDates, setPendingDates] = useState<Record<string, string>>({})
  useEffect(() => { setPendingDates({}) }, [records])

  // Auto-jump to first data month on initial load
  useEffect(() => {
    if (autoNavigated.current || records.length === 0) return
    const dates = records.map((r) => toDateStr(r[config.date_field])).filter(Boolean) as string[]
    if (dates.length === 0) return
    dates.sort()
    const first = new Date(dates[0] + 'T00:00:00')
    const ey = first.getFullYear()
    const em = first.getMonth()
    const currHasData = dates.some((ds) => {
      const d = new Date(ds + 'T00:00:00')
      return d.getFullYear() === year && d.getMonth() === month
    })
    if (!currHasData) { setYear(ey); setMonth(em); setPickerYear(ey) }
    autoNavigated.current = true
  }, [records]) // eslint-disable-line react-hooks/exhaustive-deps

  const [activeDrag, setActiveDrag] = useState<{ id: string; title: string; colorVal: string | undefined } | null>(null)

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 8 } }))

  const { data: tableInfo } = useQuery({
    queryKey: ['table', config.table_id],
    queryFn: () => tablesApi.get(orgId!, config.table_id),
    enabled: !!orgId && !!config.table_id && !isPreview,
    staleTime: 60_000,
  })

  const updateMutation = useMutation({
    mutationFn: ({ recordId, newDate }: { recordId: string; newDate: string }) =>
      tablesApi.updateRecord(orgId!, config.table_id, recordId, { [config.date_field]: newDate }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', config.table_id] }),
  })

  const firstDay = new Date(year, month, 1)
  const startOffset = firstDay.getDay()
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const prevMonthDays = new Date(year, month, 0).getDate()
  const today = new Date().toISOString().slice(0, 10)

  const cells = useMemo(() => {
    const result: { dateStr: string; dayNum: number; isCurrentMonth: boolean }[] = []
    for (let i = startOffset - 1; i >= 0; i--) {
      const d = new Date(year, month - 1, prevMonthDays - i)
      result.push({ dateStr: d.toISOString().slice(0, 10), dayNum: prevMonthDays - i, isCurrentMonth: false })
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const date = new Date(year, month, d)
      result.push({ dateStr: date.toISOString().slice(0, 10), dayNum: d, isCurrentMonth: true })
    }
    let nextDay = 1
    while (result.length < 42) {
      const d = new Date(year, month + 1, nextDay++)
      result.push({ dateStr: d.toISOString().slice(0, 10), dayNum: nextDay - 1, isCurrentMonth: false })
    }
    return result
  }, [year, month, startOffset, daysInMonth, prevMonthDays])

  const eventsByDate = useMemo(() => {
    const map: Record<string, { id: string; title: string; colorVal: string | undefined }[]> = {}
    const effectiveRecords = records.map((r) => {
      const pending = pendingDates[String(r['id'])]
      return pending ? { ...r, [config.date_field]: pending } : r
    })
    for (const r of effectiveRecords) {
      const ds = toDateStr(r[config.date_field])
      if (!ds) continue
      if (!map[ds]) map[ds] = []
      const title = r[config.title_field] != null ? String(r[config.title_field]) : '(untitled)'
      const colorVal = config.color_field ? (r[config.color_field] != null ? String(r[config.color_field]) : undefined) : undefined
      map[ds].push({ id: String(r['id']), title, colorVal })
    }
    return map
  }, [records, pendingDates, config])

  const prevMonth = () => { if (month === 0) { setYear((y) => y - 1); setMonth(11) } else setMonth((m) => m - 1) }
  const nextMonth = () => { if (month === 11) { setYear((y) => y + 1); setMonth(0) } else setMonth((m) => m + 1) }
  const goToday = () => { const now = new Date(); setYear(now.getFullYear()); setMonth(now.getMonth()) }

  const handleDragStart = (event: DragStartEvent) => {
    const recordId = String(event.active.id)
    const data = event.active.data.current as { currentDate: string } | undefined
    if (!data) return
    const evs = eventsByDate[data.currentDate] ?? []
    const ev = evs.find((e) => e.id === recordId)
    if (!ev) return
    setActiveDrag({ id: recordId, title: ev.title, colorVal: ev.colorVal })
  }

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveDrag(null)
    const { active, over } = event
    if (!over) return
    const recordId = String(active.id)
    const newDateStr = String(over.id)
    const data = active.data.current as { currentDate: string } | undefined
    if (!data || data.currentDate === newDateStr) return
    const dateField = tableInfo?.fields?.find((f) => f.name === config.date_field)
    const fieldType = (dateField?.field_type === 'date') ? 'date' : 'datetime'
    setPendingDates((prev) => ({ ...prev, [recordId]: newDateStr }))
    updateMutation.mutate({ recordId, newDate: formatNewDate(new Date(newDateStr), fieldType) })
  }

  // Compute which months in pickerYear have data
  const dataDates = useMemo(() =>
    records.map((r) => toDateStr(r[config.date_field])).filter(Boolean) as string[],
    [records, config.date_field],
  )
  const dataMonthsForYear = useMemo(() => {
    const set = new Set<number>()
    for (const ds of dataDates) {
      const d = new Date(ds + 'T00:00:00')
      if (d.getFullYear() === pickerYear) set.add(d.getMonth())
    }
    return set
  }, [dataDates, pickerYear])

  if (!config.date_field || !config.title_field) {
    return (
      <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">
        Configure Date field and Title field to preview the calendar
      </div>
    )
  }

  const monthLabel = new Date(year, month).toLocaleString('default', { month: 'long', year: 'numeric' })
  const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
  const MONTHS_SHORT = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec']

  return (
    <DndContext sensors={isPreview ? [] : sensors} collisionDetection={closestCenter} onDragStart={handleDragStart} onDragEnd={handleDragEnd}>
      <div className="flex flex-col gap-2 select-none">
        <div className="flex items-center gap-2 flex-wrap">
          <button onClick={prevMonth} className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
            <ChevronLeft className="h-4 w-4" />
          </button>
          <div className="relative">
            <button
              onClick={() => { setShowPicker((v) => !v); setPickerYear(year) }}
              className="text-sm font-semibold text-foreground hover:text-primary transition-colors min-w-[140px] text-left"
            >
              {monthLabel} ▾
            </button>
            {showPicker && (
              <div className="absolute z-50 top-full left-0 mt-1 p-3 rounded-lg border border-border bg-surface shadow-xl w-52">
                <div className="flex items-center justify-between mb-2">
                  <button onClick={() => setPickerYear((y) => y - 1)} className="p-0.5 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground">
                    <ChevronLeft className="h-3.5 w-3.5" />
                  </button>
                  <span className="text-xs font-semibold text-foreground">{pickerYear}</span>
                  <button onClick={() => setPickerYear((y) => y + 1)} className="p-0.5 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground">
                    <ChevronRight className="h-3.5 w-3.5" />
                  </button>
                </div>
                <div className="grid grid-cols-3 gap-1">
                  {MONTHS_SHORT.map((ml, mi) => {
                    const isSelected = pickerYear === year && mi === month
                    const hasData = dataMonthsForYear.has(mi)
                    return (
                      <button
                        key={ml}
                        onClick={() => { setYear(pickerYear); setMonth(mi); setShowPicker(false) }}
                        className={cn(
                          'relative text-xs px-1 py-1.5 rounded transition-colors',
                          isSelected ? 'bg-primary text-primary-foreground' : 'text-foreground hover:bg-muted/50',
                        )}
                      >
                        {ml}
                        {hasData && !isSelected && (
                          <span className="absolute bottom-0.5 left-1/2 -translate-x-1/2 w-1 h-1 rounded-full bg-primary/60" />
                        )}
                      </button>
                    )
                  })}
                </div>
              </div>
            )}
          </div>
          <button onClick={nextMonth} className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
            <ChevronRight className="h-4 w-4" />
          </button>
          <button onClick={goToday} className="ml-auto text-xs px-2 py-1 rounded border border-border text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors">
            Today
          </button>
        </div>

        <div className="rounded-lg border border-border/50 overflow-hidden bg-card">
          <div className="grid grid-cols-7 bg-surface border-b border-border/30">
            {DOW.map((d) => (
              <div key={d} className="text-center text-[10px] font-semibold text-muted-foreground py-1.5">{d}</div>
            ))}
          </div>
          <div className="grid grid-cols-7">
            {cells.map((cell) => (
              <DroppableDay
                key={cell.dateStr}
                dateStr={cell.dateStr}
                dayNum={cell.dayNum}
                isToday={cell.dateStr === today}
                isCurrentMonth={cell.isCurrentMonth}
                events={eventsByDate[cell.dateStr] ?? []}
                colorField={config.color_field}
                isPreview={isPreview}
                onOpenRecord={onOpenRecord}
              />
            ))}
          </div>
        </div>
      </div>

      <DragOverlay dropAnimation={{ duration: 150, easing: 'ease' }}>
        {activeDrag && (
          <CalChipGhost
            title={activeDrag.title}
            colorClass={colorForValue(config.color_field ? activeDrag.colorVal : undefined)}
          />
        )}
      </DragOverlay>
    </DndContext>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// GANTT VIEW
// ═══════════════════════════════════════════════════════════════════════════════

const DAY_W = 28
const ROW_H = 36
const TITLE_W = 160

interface GanttEvent {
  id: string
  title: string
  startStr: string
  endStr: string | null
  colorVal: string | undefined
}

// ── Draggable Gantt bar ───────────────────────────────────────────────────────

function GanttBarItem({
  ev, leftPx, widthPx, colorClass, isPreview, onOpen,
}: {
  ev: GanttEvent; leftPx: number; widthPx: number; colorClass: string; isPreview: boolean
  onOpen?: (recordId: string) => void
}) {
  const { setNodeRef, transform, isDragging, attributes, listeners } = useDraggable({
    id: `gantt-${ev.id}`,
    data: { startStr: ev.startStr, endStr: ev.endStr },
    disabled: isPreview,
  })
  const clickable = !isPreview && !!onOpen
  // 4px, matching this board's own PointerSensor constraint (the calendar uses 8).
  const click = useClickWithoutDrag(clickable ? () => onOpen!(ev.id) : undefined, listeners, 4)

  const dx = transform?.x ?? 0

  return (
    <div
      ref={setNodeRef}
      style={{
        position: 'absolute',
        left: leftPx + dx,
        top: 4,
        width: Math.max(DAY_W - 2, widthPx),
        height: ROW_H - 8,
        zIndex: isDragging ? 20 : 1,
        opacity: isDragging ? 0.8 : 1,
      }}
      className={cn(
        'rounded flex items-center px-1.5 overflow-hidden select-none',
        colorClass,
        !isPreview && 'cursor-grab active:cursor-grabbing',
      )}
      title={clickable ? `${ev.title} — click to open, drag to reschedule` : ev.title}
      {...attributes}
      {...listeners}
      {...click}
    >
      <span className="text-[10px] truncate font-medium">{ev.title}</span>
    </div>
  )
}

// ── Gantt board ───────────────────────────────────────────────────────────────

export function GanttBoard({
  config, records, orgId, isPreview = false, onOpenRecord,
}: {
  config: ScheduleConfig; records: Record<string, unknown>[]; orgId?: string; isPreview?: boolean
  onOpenRecord?: (recordId: string) => void
}) {
  const qc = useQueryClient()

  const [rangeStart, setRangeStart] = useState(() => {
    const d = new Date()
    d.setDate(1)
    return d
  })
  const [zoom, setZoom] = useState<'2w' | '1m' | '3m' | '6m' | '1y' | 'custom'>('1m')
  const [customEnd, setCustomEnd] = useState<string>(() => {
    const d = new Date(); d.setDate(d.getDate() + 29); return d.toISOString().slice(0, 10)
  })
  const zoomDays = zoom === 'custom'
    ? Math.max(1, diffDays(rangeStart.toISOString().slice(0, 10), customEnd) + 1)
    : zoom === '2w' ? 14 : zoom === '1m' ? 30 : zoom === '3m' ? 90 : zoom === '6m' ? 182 : 365
  const autoNavigated = useRef(false)

  const [pendingMoves, setPendingMoves] = useState<Record<string, string>>({})
  useEffect(() => { setPendingMoves({}) }, [records])

  // Auto-jump to first data date on initial load
  useEffect(() => {
    if (autoNavigated.current || records.length === 0) return
    const dates = records.map((r) => toDateStr(r[config.date_field])).filter(Boolean) as string[]
    if (dates.length === 0) return
    dates.sort()
    const rangeEnd = addDays(rangeStart, zoomDays)
    const rangeStartStr = rangeStart.toISOString().slice(0, 10)
    const rangeEndStr = rangeEnd.toISOString().slice(0, 10)
    const currHasData = dates.some((ds) => ds >= rangeStartStr && ds <= rangeEndStr)
    if (!currHasData) {
      const d = new Date(dates[0] + 'T00:00:00')
      d.setDate(1)
      setRangeStart(d)
    }
    autoNavigated.current = true
  }, [records]) // eslint-disable-line react-hooks/exhaustive-deps

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }))

  const { data: tableInfo } = useQuery({
    queryKey: ['table', config.table_id],
    queryFn: () => tablesApi.get(orgId!, config.table_id),
    enabled: !!orgId && !!config.table_id && !isPreview,
    staleTime: 60_000,
  })

  const updateMutation = useMutation({
    mutationFn: ({ recordId, updates }: { recordId: string; updates: Record<string, string> }) =>
      tablesApi.updateRecord(orgId!, config.table_id, recordId, updates),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', config.table_id] }),
  })

  const days = useMemo(() => Array.from({ length: zoomDays }, (_, i) => {
    const d = addDays(rangeStart, i)
    return { date: d, dateStr: d.toISOString().slice(0, 10) }
  }), [rangeStart, zoomDays])

  const rangeStartStr = days[0].dateStr
  const rangeEndStr = days[zoomDays - 1].dateStr
  const today = new Date().toISOString().slice(0, 10)

  const monthGroups = useMemo(() => {
    const groups: { label: string; count: number }[] = []
    for (const day of days) {
      const label = day.date.toLocaleString('default', { month: 'short', year: 'numeric' })
      if (groups.length === 0 || groups[groups.length - 1].label !== label) {
        groups.push({ label, count: 1 })
      } else {
        groups[groups.length - 1].count++
      }
    }
    return groups
  }, [days])

  const eventRows = useMemo(() => {
    const effectiveRecords = records.map((r) => {
      const pending = pendingMoves[String(r['id'])]
      if (!pending) return r
      const origStart = toDateStr(r[config.date_field])
      if (origStart && config.end_date_field && r[config.end_date_field]) {
        const origEnd = toDateStr(r[config.end_date_field])
        if (origEnd) {
          const dur = diffDays(origStart, origEnd)
          const newEnd = addDays(new Date(pending + 'T00:00:00'), dur).toISOString().slice(0, 10)
          return { ...r, [config.date_field]: pending, [config.end_date_field]: newEnd }
        }
      }
      return { ...r, [config.date_field]: pending }
    })

    return effectiveRecords
      .map((r) => {
        const startStr = toDateStr(r[config.date_field])
        if (!startStr) return null
        const endStr = config.end_date_field ? toDateStr(r[config.end_date_field]) : null
        const title = r[config.title_field] != null ? String(r[config.title_field]) : '(untitled)'
        const colorVal = config.color_field ? (r[config.color_field] != null ? String(r[config.color_field]) : undefined) : undefined
        return { id: String(r['id']), title, startStr, endStr, colorVal } as GanttEvent
      })
      .filter(Boolean) as GanttEvent[]
  }, [records, pendingMoves, config])

  const visibleEvents = eventRows.filter((ev) => {
    const end = ev.endStr || ev.startStr
    return ev.startStr <= rangeEndStr && end >= rangeStartStr
  })

  const todayIdx = days.findIndex((d) => d.dateStr === today)

  const step = zoom === 'custom' ? zoomDays : zoom === '2w' ? 14 : zoom === '1m' ? 30 : zoom === '3m' ? 90 : zoom === '6m' ? 91 : 182
  const prevPeriod = () => setRangeStart((d) => addDays(d, -step))
  const nextPeriod = () => setRangeStart((d) => addDays(d, step))
  const goToday = () => { const d = new Date(); d.setDate(1); setRangeStart(d) }

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, delta } = event
    const daysShifted = Math.round(delta.x / DAY_W)
    if (daysShifted === 0) return
    const recordId = String(active.id).replace('gantt-', '')
    const data = active.data.current as { startStr: string; endStr: string | null } | undefined
    if (!data) return

    const newStart = addDays(new Date(data.startStr + 'T00:00:00'), daysShifted)
    const newStartStr = newStart.toISOString().slice(0, 10)
    const dateField = tableInfo?.fields?.find((f) => f.name === config.date_field)
    const fieldType = dateField?.field_type === 'date' ? 'date' : 'datetime'

    const updates: Record<string, string> = { [config.date_field]: formatNewDate(newStart, fieldType) }

    if (config.end_date_field && data.endStr) {
      const newEnd = addDays(new Date(data.endStr + 'T00:00:00'), daysShifted)
      const endField = tableInfo?.fields?.find((f) => f.name === config.end_date_field)
      const endFieldType = endField?.field_type === 'date' ? 'date' : 'datetime'
      updates[config.end_date_field] = formatNewDate(newEnd, endFieldType)
    }

    setPendingMoves((prev) => ({ ...prev, [recordId]: newStartStr }))
    updateMutation.mutate({ recordId, updates })
  }

  if (!config.date_field || !config.title_field) {
    return (
      <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">
        Configure Date field and Title field to view the Gantt chart
      </div>
    )
  }

  return (
    <DndContext sensors={isPreview ? [] : sensors} onDragEnd={handleDragEnd}>
      <div className="flex flex-col gap-2 select-none">
        {/* Controls */}
        <div className="flex items-center gap-2 flex-wrap">
          {zoom !== 'custom' && <>
            <button onClick={prevPeriod} className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button onClick={nextPeriod} className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
              <ChevronRight className="h-4 w-4" />
            </button>
          </>}
          <span className="text-xs font-medium text-foreground">
            {days[0].date.toLocaleDateString('default', { month: 'short', day: 'numeric' })}
            {' – '}
            {days[zoomDays - 1].date.toLocaleDateString('default', { month: 'short', day: 'numeric', year: 'numeric' })}
          </span>
          {/* Zoom */}
          <div className="flex gap-0.5 rounded border border-border p-0.5 bg-muted/30 ml-1">
            {(['2w', '1m', '3m', '6m', '1y', 'custom'] as const).map((z) => (
              <button
                key={z}
                onClick={() => setZoom(z)}
                className={cn(
                  'text-[10px] px-2 py-0.5 rounded transition-colors',
                  zoom === z ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
                )}
              >
                {z}
              </button>
            ))}
          </div>
          <button onClick={goToday} className="ml-auto text-xs px-2 py-1 rounded border border-border text-muted-foreground hover:text-foreground hover:border-primary/40 transition-colors">
            Today
          </button>
        </div>

        {/* Custom range inputs */}
        {zoom === 'custom' && (
          <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs text-muted-foreground">From</span>
            <input
              type="date"
              value={rangeStart.toISOString().slice(0, 10)}
              onChange={(e) => {
                if (!e.target.value) return
                const d = new Date(e.target.value + 'T00:00:00')
                setRangeStart(d)
                if (e.target.value >= customEnd) {
                  const end = addDays(d, 29)
                  setCustomEnd(end.toISOString().slice(0, 10))
                }
              }}
              className="h-7 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring dark:[color-scheme:dark]"
            />
            <span className="text-xs text-muted-foreground">To</span>
            <input
              type="date"
              value={customEnd}
              min={rangeStart.toISOString().slice(0, 10)}
              onChange={(e) => { if (e.target.value) setCustomEnd(e.target.value) }}
              className="h-7 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring dark:[color-scheme:dark]"
            />
            <span className="text-xs text-muted-foreground/60">{zoomDays} day{zoomDays !== 1 ? 's' : ''}</span>
          </div>
        )}

        {/* Grid — single overflow:auto container so sticky left works correctly */}
        <div className="rounded-lg border border-border/50 overflow-auto max-h-[520px] bg-card">
          <div style={{ minWidth: TITLE_W + zoomDays * DAY_W }}>

          {/* Month header */}
          <div className="flex border-b border-border/30 bg-surface sticky top-0 z-20">
            <div style={{ width: TITLE_W, position: 'sticky', left: 0, zIndex: 30 }} className="shrink-0 border-r border-border/30 bg-surface" />
            {monthGroups.map((g, i) => (
              <div
                key={i}
                style={{ width: g.count * DAY_W }}
                className="shrink-0 text-[10px] font-semibold text-muted-foreground px-2 py-1 border-r border-border/20 truncate"
              >
                {g.label}
              </div>
            ))}
          </div>

          {/* Day-number header */}
          <div className="flex border-b border-border/30 bg-surface sticky top-[22px] z-20">
            <div
              style={{ width: TITLE_W, position: 'sticky', left: 0, zIndex: 30 }}
              className="shrink-0 text-[10px] font-medium text-muted-foreground px-2 py-1 border-r border-border/30 bg-surface"
            >
              Event
            </div>
            {days.map((day) => (
              <div
                key={day.dateStr}
                style={{ width: DAY_W }}
                className={cn(
                  'shrink-0 text-center text-[10px] py-1 border-r border-border/20',
                  day.dateStr === today ? 'bg-primary/10 font-bold text-primary' : 'text-muted-foreground',
                  (day.date.getDay() === 0 || day.date.getDay() === 6) && 'bg-muted/30',
                )}
              >
                {day.date.getDate()}
              </div>
            ))}
          </div>

          {/* Rows */}
          {visibleEvents.length === 0 ? (
              <div className="flex items-center justify-center h-16 text-xs text-muted-foreground">
                No events in this date range
              </div>
            ) : (
              visibleEvents.map((ev) => {
                const startDiff = diffDays(rangeStartStr, ev.startStr)
                const endDiff = ev.endStr ? diffDays(rangeStartStr, ev.endStr) : startDiff
                const clampedStart = Math.max(0, startDiff)
                const clampedEnd = Math.min(zoomDays - 1, endDiff)
                const leftPx = clampedStart * DAY_W
                const widthPx = (clampedEnd - clampedStart + 1) * DAY_W - 2
                const colorClass = colorForValue(config.color_field ? ev.colorVal : ev.id)

                return (
                  <div
                    key={ev.id}
                    className="flex border-b border-border/20 hover:bg-muted/20 transition-colors"
                    style={{ height: ROW_H }}
                  >
                    {/* Title */}
                    <div
                      style={{ width: TITLE_W, position: 'sticky', left: 0, zIndex: 10 }}
                      className="shrink-0 flex items-center px-2 border-r border-border/30 text-xs text-foreground bg-background"
                    >
                      <span className="truncate">{ev.title}</span>
                    </div>

                    {/* Bar area */}
                    <div className="relative shrink-0" style={{ width: zoomDays * DAY_W }}>
                      {/* Weekend shading */}
                      {days.map((day, i) =>
                        day.date.getDay() === 0 || day.date.getDay() === 6 ? (
                          <div
                            key={day.dateStr}
                            className="absolute top-0 bottom-0 bg-muted/20 pointer-events-none"
                            style={{ left: i * DAY_W, width: DAY_W }}
                          />
                        ) : null,
                      )}
                      {/* Today line */}
                      {todayIdx >= 0 && (
                        <div
                          className="absolute top-0 bottom-0 w-px bg-primary/40 pointer-events-none"
                          style={{ left: todayIdx * DAY_W + DAY_W / 2 }}
                        />
                      )}
                      {/* Bar */}
                      <GanttBarItem
                        ev={ev}
                        leftPx={leftPx}
                        widthPx={widthPx}
                        colorClass={colorClass}
                        isPreview={isPreview}
                        onOpen={onOpenRecord}
                      />
                    </div>
                  </div>
                )
              })
            )}
          </div>{/* end minWidth wrapper */}
        </div>{/* end overflow-auto grid */}

        {!isPreview && (
          <p className="text-[10px] text-muted-foreground/50">Drag bars left or right to reschedule</p>
        )}
      </div>
    </DndContext>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// VIEW PANEL (shared toggle wrapper used by builder + dashboard)
// ═══════════════════════════════════════════════════════════════════════════════

export function ScheduleViewPanel({
  config, records, orgId, isPreview = false, onOpenRecord,
}: {
  config: ScheduleConfig; records: Record<string, unknown>[]; orgId?: string; isPreview?: boolean
  onOpenRecord?: (recordId: string) => void
}) {
  const [viewMode, setViewMode] = useState<'calendar' | 'gantt'>('calendar')

  return (
    <div className="flex flex-col gap-3">
      {/* Toggle */}
      <div className="flex gap-0.5 rounded-md border border-border p-0.5 w-fit bg-muted/30">
        <button
          onClick={() => setViewMode('calendar')}
          className={cn(
            'flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors',
            viewMode === 'calendar'
              ? 'bg-background text-foreground shadow-sm'
              : 'text-muted-foreground hover:text-foreground',
          )}
        >
          <CalendarDays className="h-3 w-3" />
          Calendar
        </button>
        <button
          onClick={() => setViewMode('gantt')}
          className={cn(
            'flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors',
            viewMode === 'gantt'
              ? 'bg-background text-foreground shadow-sm'
              : 'text-muted-foreground hover:text-foreground',
          )}
        >
          <List className="h-3 w-3" />
          Gantt
        </button>
      </div>

      {viewMode === 'calendar' ? (
        <ScheduleBoard config={config} records={records} orgId={orgId} isPreview={isPreview} onOpenRecord={onOpenRecord} />
      ) : (
        <GanttBoard config={config} records={records} orgId={orgId} isPreview={isPreview} onOpenRecord={onOpenRecord} />
      )}
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// SEARCH BAR
// ═══════════════════════════════════════════════════════════════════════════════

export function ScheduleSearchBar({
  fields,
  totalCount,
  filteredCount,
  onSearchChange,
  onFilterChange,
}: {
  fields: { name: string; field_type: string }[]
  totalCount: number
  filteredCount: number
  onSearchChange: (s: string) => void
  onFilterChange: (f: Record<string, string>) => void
}) {
  const [search, setSearch] = useState('')
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [selectedField, setSelectedField] = useState('')
  const [filterValue, setFilterValue] = useState('')
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const handleSearch = (val: string) => {
    setSearch(val)
    clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => onSearchChange(val), 300)
  }

  const addFilter = () => {
    if (!selectedField || !filterValue.trim()) return
    const next = { ...filters, [selectedField]: filterValue.trim() }
    setFilters(next)
    onFilterChange(next)
    setSelectedField('')
    setFilterValue('')
  }

  const removeFilter = (field: string) => {
    const next = { ...filters }
    delete next[field]
    setFilters(next)
    onFilterChange(next)
  }

  const clearAll = () => {
    setSearch('')
    setFilters({})
    onSearchChange('')
    onFilterChange({})
  }

  const isFiltered = search.length > 0 || Object.keys(filters).length > 0

  return (
    <div className="flex flex-col gap-1.5 mb-3">
      <div className="flex items-center gap-2 flex-wrap">
        <div className="relative flex-1 min-w-[160px]">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
          <input
            value={search}
            onChange={(e) => handleSearch(e.target.value)}
            placeholder="Search events…"
            className="w-full pl-7 pr-2 h-7 text-xs rounded-md border border-input bg-background text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
          />
        </div>
        <select
          value={selectedField}
          onChange={(e) => setSelectedField(e.target.value)}
          className="h-7 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
        >
          <option value="">Field…</option>
          {fields.map((f) => (
            <option key={f.name} value={f.name}>{f.name.replace(/_/g, ' ')}</option>
          ))}
        </select>
        <input
          value={filterValue}
          onChange={(e) => setFilterValue(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && addFilter()}
          placeholder="Value…"
          disabled={!selectedField}
          className="h-7 w-28 text-xs rounded-md border border-input bg-background text-foreground px-2 placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40"
        />
        <button
          onClick={addFilter}
          disabled={!selectedField || !filterValue.trim()}
          className="h-7 px-2 text-xs rounded-md border border-border text-muted-foreground hover:text-foreground hover:border-primary/50 disabled:opacity-30 transition-colors"
        >
          Add
        </button>
        {isFiltered && (
          <button
            onClick={clearAll}
            className="h-7 px-2 text-xs rounded-md border border-border text-muted-foreground hover:text-destructive hover:border-destructive/50 transition-colors flex items-center gap-1"
          >
            <X className="h-3 w-3" /> Clear
          </button>
        )}
        {isFiltered && (
          <span className="text-xs text-muted-foreground whitespace-nowrap">
            {filteredCount} of {totalCount}
          </span>
        )}
      </div>
      {Object.keys(filters).length > 0 && (
        <div className="flex items-center gap-1 flex-wrap">
          {Object.entries(filters).map(([field, val]) => (
            <span
              key={field}
              className="flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full bg-primary/10 text-primary border border-primary/20"
            >
              <span className="font-medium">{field.replace(/_/g, ' ')}</span>: {val}
              <button onClick={() => removeFilter(field)} className="ml-0.5 hover:text-destructive transition-colors">
                <X className="h-2.5 w-2.5" />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// BUILDER PAGE
// ═══════════════════════════════════════════════════════════════════════════════

export function ScheduleBuilderPage() {
  const { orgId, appId, scheduleId } = useParams<{ orgId: string; appId: string; scheduleId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const { data: schedule } = useQuery({
    queryKey: ['report', scheduleId],
    queryFn: () => reportsApi.get(orgId!, appId!, scheduleId!),
    enabled: !!scheduleId,
  })

  const remoteConfig = schedule?.config as ScheduleConfig | undefined

  const { data: tableInfo } = useQuery({
    queryKey: ['table', remoteConfig?.table_id],
    queryFn: () => tablesApi.get(orgId!, remoteConfig!.table_id),
    enabled: !!remoteConfig?.table_id,
  })

  const scopeChain = useScopeChain(tableInfo, orgId!)

  const { data: allRecordsResult } = useQuery({
    queryKey: ['all-records', remoteConfig?.table_id, scopeChain],
    queryFn: () => tablesApi.listRecords(orgId!, remoteConfig!.table_id, {
      page_size: 500,
      scope_chain: scopeChain ?? undefined,
    }),
    enabled: !!remoteConfig?.table_id,
    staleTime: 30_000,
  })
  const allRecords = allRecordsResult?.items ?? []

  const [cfg, setCfg] = useState<ScheduleConfig>({ table_id: '', date_field: '', title_field: '' })
  const [initialized, setInitialized] = useState(false)
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saved' | 'error'>('idle')

  useEffect(() => {
    if (remoteConfig && !initialized) {
      setCfg({
        table_id: remoteConfig.table_id ?? '',
        date_field: remoteConfig.date_field ?? '',
        title_field: remoteConfig.title_field ?? '',
        end_date_field: remoteConfig.end_date_field ?? '',
        color_field: remoteConfig.color_field ?? '',
      })
      setInitialized(true)
    }
  }, [remoteConfig, initialized])

  const saveMutation = useMutation({
    mutationFn: () => reportsApi.update(orgId!, appId!, scheduleId!, { config: cfg, table_id: cfg.table_id }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['report', scheduleId] })
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setSaveStatus('saved')
      setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('error'),
  })

  const [search, setSearch] = useState('')
  const [fieldFilters, setFieldFilters] = useState<Record<string, string>>({})

  const SYSTEM_FIELDS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])
  const fields = (tableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name))
  const DATE_TYPES = new Set(['date', 'datetime', 'timestamp'])
  const dateFields = fields.filter((f) => DATE_TYPES.has(f.field_type))
  const allFields = fields

  const filterableFields = useMemo(
    () => fields.filter((f) => !DATE_TYPES.has(f.field_type)),
    [fields],
  )

  const filteredRecords = useMemo(() => {
    const base = allRecords as Record<string, unknown>[]
    if (!search && Object.keys(fieldFilters).length === 0) return base
    const lower = search.toLowerCase()
    return base.filter((r) => {
      if (search) {
        const hay = Object.values(r).map((v) => String(v ?? '')).join(' ').toLowerCase()
        if (!hay.includes(lower)) return false
      }
      for (const [f, v] of Object.entries(fieldFilters)) {
        if (!String(r[f] ?? '').toLowerCase().includes(v.toLowerCase())) return false
      }
      return true
    })
  }, [allRecords, search, fieldFilters])

  const selClass = 'w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-5 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/schedules`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="flex items-center gap-2 flex-1">
          <CalendarDays className="h-5 w-5 text-info" />
          <h1 className="text-xl font-semibold text-foreground">{schedule?.name ?? 'Schedule Builder'}</h1>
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
        <div className="w-64 shrink-0 flex flex-col gap-5 overflow-y-auto">
          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Field Mapping</p>
            <div className="space-y-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Date field <span className="text-muted-foreground">(event start)</span>
                </label>
                <select value={cfg.date_field} onChange={(e) => setCfg((p) => ({ ...p, date_field: e.target.value }))} className={selClass}>
                  <option value="">— select a field —</option>
                  {dateFields.length > 0 && (
                    <optgroup label="Date / DateTime fields">
                      {dateFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                    </optgroup>
                  )}
                  {allFields.filter((f) => !DATE_TYPES.has(f.field_type)).length > 0 && (
                    <optgroup label="Other fields">
                      {allFields.filter((f) => !DATE_TYPES.has(f.field_type)).map((f) => (
                        <option key={f.name} value={f.name}>{f.name}</option>
                      ))}
                    </optgroup>
                  )}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Title field <span className="text-muted-foreground">(event label)</span>
                </label>
                <select value={cfg.title_field} onChange={(e) => setCfg((p) => ({ ...p, title_field: e.target.value }))} className={selClass}>
                  <option value="">— select a field —</option>
                  {allFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  End date field <span className="text-muted-foreground">(optional, enables spans)</span>
                </label>
                <select
                  value={cfg.end_date_field ?? ''}
                  onChange={(e) => setCfg((p) => ({ ...p, end_date_field: e.target.value || undefined }))}
                  className={selClass}
                >
                  <option value="">(none)</option>
                  {dateFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Color-by field <span className="text-muted-foreground">(optional)</span>
                </label>
                <select
                  value={cfg.color_field ?? ''}
                  onChange={(e) => setCfg((p) => ({ ...p, color_field: e.target.value || undefined }))}
                  className={selClass}
                >
                  <option value="">(none — color by record)</option>
                  {allFields.map((f) => <option key={f.name} value={f.name}>{f.name}</option>)}
                </select>
              </div>
            </div>
          </section>

          <GlobalFilterPanel orgId={orgId!} />
        </div>

        {/* ── Right: live preview ──────────────────────────────────────────── */}
        <div className="flex-1 min-w-0 overflow-auto">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">
            Live Preview
            <span className="ml-2 normal-case font-normal text-muted-foreground/60">
              ({(allRecords as unknown[]).length} records · drag disabled in preview)
            </span>
          </p>
          <ScheduleSearchBar
            fields={filterableFields}
            totalCount={(allRecords as unknown[]).length}
            filteredCount={filteredRecords.length}
            onSearchChange={setSearch}
            onFilterChange={setFieldFilters}
          />
          <ScheduleViewPanel
            config={cfg}
            records={filteredRecords}
            isPreview
          />
        </div>
      </div>
    </div>
  )
}
