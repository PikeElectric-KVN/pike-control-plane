import { useState } from 'react'
import { Users } from 'lucide-react'
import type { Field } from '@/types'
import { parseDate, fmtDate, stringToColor, isDoneStatus, priorityColor } from './viewUtils'
import { cn } from '@/utils/cn'

type Rec = Record<string, unknown>

interface Props {
  records: Rec[]
  /** Click a bar to open the record. Omitted in read-only embeds. */
  onRecordClick?: (record: Rec) => void
  titleField?: Field
  startDateField?: Field
  dueDateField?: Field
  assigneeField?: Field
  statusField?: Field
  priorityField?: Field
}

const DAY_W = 28 // px per day column
const TITLE_W = 200 // px for task title column

function addDays(d: Date, n: number): Date {
  const r = new Date(d); r.setDate(r.getDate() + n); return r
}
function diffDays(a: Date, b: Date): number {
  return Math.round((b.getTime() - a.getTime()) / 86_400_000)
}
function isSameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

// Build array of Date objects for the range
function buildDays(start: Date, end: Date): Date[] {
  const days: Date[] = []
  let cur = new Date(start)
  while (cur <= end) { days.push(new Date(cur)); cur = addDays(cur, 1) }
  return days
}

// ── Tooltip ───────────────────────────────────────────────────────────────────

function BarTooltip({ record, titleField, statusField, priorityField, assigneeField, startDateField, dueDateField }: {
  record: Rec; titleField?: Field; statusField?: Field; priorityField?: Field
  assigneeField?: Field; startDateField?: Field; dueDateField?: Field
}) {
  return (
    <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-1 z-50 w-52 rounded-lg border border-border bg-surface-raised shadow-xl p-2.5 space-y-1 pointer-events-none">
      <p className="text-xs font-medium text-foreground">{titleField ? String(record[titleField.name] ?? 'Untitled') : 'Task'}</p>
      {statusField != null && record[statusField.name] != null && record[statusField.name] !== '' && (
        <p className="text-[10px] text-muted-foreground">Status: <span className="text-foreground">{String(record[statusField.name])}</span></p>
      )}
      {priorityField != null && record[priorityField.name] != null && record[priorityField.name] !== '' && (
        <p className="text-[10px] text-muted-foreground">Priority: <span className={cn('font-medium', priorityColor(record[priorityField.name]))}>{String(record[priorityField.name])}</span></p>
      )}
      {assigneeField != null && record[assigneeField.name] != null && record[assigneeField.name] !== '' && (
        <p className="text-[10px] text-muted-foreground">Assignee: <span className="text-foreground">{String(record[assigneeField.name])}</span></p>
      )}
      {startDateField != null && record[startDateField.name] != null && record[startDateField.name] !== '' && (
        <p className="text-[10px] text-muted-foreground">Start: <span className="text-foreground">{fmtDate(record[startDateField.name])}</span></p>
      )}
      {dueDateField != null && record[dueDateField.name] != null && record[dueDateField.name] !== '' && (
        <p className="text-[10px] text-muted-foreground">Due: <span className="text-foreground">{fmtDate(record[dueDateField.name])}</span></p>
      )}
    </div>
  )
}

// ── Main timeline view ────────────────────────────────────────────────────────

export function TimelineView({ records, onRecordClick, titleField, startDateField, dueDateField, assigneeField, statusField, priorityField }: Props) {
  const [groupByAssignee, setGroupByAssignee] = useState(false)
  const [hoveredId, setHoveredId] = useState<string | null>(null)

  if (!startDateField && !dueDateField) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <p className="text-sm font-medium text-muted-foreground">No date fields detected</p>
        <p className="text-xs text-muted-foreground mt-1 max-w-xs">
          Add fields named <code className="bg-muted px-1 rounded">start_date</code> and <code className="bg-muted px-1 rounded">due_date</code> to use this view
        </p>
      </div>
    )
  }

  // Compute date range
  const today = new Date(); today.setHours(0, 0, 0, 0)
  let rangeStart = new Date(today); rangeStart.setDate(1) // start of current month
  let rangeEnd = addDays(rangeStart, 29)

  for (const r of records) {
    const s = startDateField ? parseDate(r[startDateField.name]) : null
    const e = dueDateField ? parseDate(r[dueDateField.name]) : null
    if (s && s < rangeStart) rangeStart = new Date(s)
    if (e && e > rangeEnd) rangeEnd = new Date(e)
  }
  // Clamp to 90 days
  if (diffDays(rangeStart, rangeEnd) > 90) rangeEnd = addDays(rangeStart, 90)
  // Add a 2-day buffer each side
  rangeStart = addDays(rangeStart, -2)
  rangeEnd = addDays(rangeEnd, 2)

  const days = buildDays(rangeStart, rangeEnd)
  const totalWidth = days.length * DAY_W

  // Group month spans for header
  const monthSpans: { label: string; count: number }[] = []
  let curMonth = ''
  for (const d of days) {
    const label = d.toLocaleDateString(undefined, { month: 'short', year: '2-digit' })
    if (label !== curMonth) { monthSpans.push({ label, count: 1 }); curMonth = label }
    else monthSpans[monthSpans.length - 1].count++
  }

  // Group records
  type Group = { label: string; rows: Rec[] }
  const groups: Group[] = []

  if (groupByAssignee && assigneeField) {
    const map = new Map<string, Rec[]>()
    for (const r of records) {
      const key = String(r[assigneeField.name] ?? 'Unassigned')
      if (!map.has(key)) map.set(key, [])
      map.get(key)!.push(r)
    }
    for (const [label, rows] of map) groups.push({ label, rows })
  } else {
    groups.push({ label: '', rows: records })
  }

  const barLeft = (record: Rec): number => {
    const s = startDateField ? parseDate(record[startDateField.name]) : null
    const ref = s ?? (dueDateField ? parseDate(record[dueDateField.name]) : null) ?? today
    return Math.max(0, diffDays(rangeStart, ref)) * DAY_W
  }

  const barWidth = (record: Rec): number => {
    const s = startDateField ? parseDate(record[startDateField.name]) : null
    const e = dueDateField ? parseDate(record[dueDateField.name]) : null
    if (s && e) return Math.max(DAY_W, diffDays(s, e) * DAY_W)
    return DAY_W * 2
  }

  /** Bar fill plus the text colour that stays legible on it. Inline `style`
   *  resolves `var()`, so the two token cases track every theme; the hashed
   *  status colours are mid-lightness saturated hues, which white sits on. */
  const barColors = (record: Rec): { bg: string; fg: string } => {
    if (statusField && record[statusField.name]) {
      if (isDoneStatus(record[statusField.name])) {
        return { bg: 'hsl(var(--success))', fg: 'hsl(var(--success-foreground))' }
      }
      return { bg: stringToColor(String(record[statusField.name])), fg: '#fff' }
    }
    return { bg: 'hsl(var(--primary))', fg: 'hsl(var(--primary-foreground))' }
  }

  const todayOffset = diffDays(rangeStart, today)

  return (
    <div className="flex flex-col h-full gap-2">
      {/* Controls */}
      <div className="flex items-center gap-3 shrink-0">
        <span className="text-xs text-muted-foreground">{records.length} tasks</span>
        {assigneeField && (
          <button
            onClick={() => setGroupByAssignee(v => !v)}
            className={cn(
              'flex items-center gap-1.5 text-xs px-2 py-1 rounded-md border transition-colors',
              groupByAssignee ? 'border-primary bg-primary/10 text-primary' : 'border-border text-muted-foreground hover:text-foreground',
            )}
          >
            <Users className="h-3 w-3" />
            Group by assignee
          </button>
        )}
        <span className="text-xs text-muted-foreground ml-auto">
          {fmtDate(rangeStart)} — {fmtDate(rangeEnd)}
        </span>
      </div>

      {/* Scrollable timeline */}
      <div className="flex-1 min-h-0 overflow-auto rounded-lg border border-border bg-card">
        <div style={{ display: 'flex', width: TITLE_W + totalWidth }}>

          {/* Left: title column headers */}
          <div style={{ width: TITLE_W }} className="shrink-0 sticky left-0 z-20 bg-muted/90 border-r border-border">
            {/* Month row placeholder */}
            <div className="h-7 border-b border-border" />
            {/* Day row placeholder */}
            <div className="h-7 border-b border-border" />
          </div>

          {/* Right: date headers */}
          <div style={{ width: totalWidth }} className="shrink-0">
            {/* Month row */}
            <div className="flex h-7 border-b border-border">
              {monthSpans.map((ms, i) => (
                <div
                  key={i}
                  style={{ width: ms.count * DAY_W }}
                  className="text-[10px] font-semibold text-muted-foreground flex items-center px-2 border-r border-border/40 shrink-0"
                >
                  {ms.label}
                </div>
              ))}
            </div>
            {/* Day row */}
            <div className="flex h-7 border-b border-border">
              {days.map((d, i) => {
                const isWknd = d.getDay() === 0 || d.getDay() === 6
                const isTodayD = isSameDay(d, today)
                return (
                  <div
                    key={i}
                    style={{ width: DAY_W }}
                    className={cn(
                      'shrink-0 flex items-center justify-center text-[9px] border-r border-border/20',
                      isWknd ? 'text-muted-foreground/40 bg-muted/20' : 'text-muted-foreground',
                      isTodayD && 'bg-primary/10 text-primary font-bold',
                    )}
                  >
                    {d.getDate()}
                  </div>
                )
              })}
            </div>
          </div>
        </div>

        {/* Groups + rows */}
        {groups.map((group, gi) => (
          <div key={gi}>
            {groupByAssignee && group.label && (
              <div
                style={{ width: TITLE_W + totalWidth }}
                className="flex items-center gap-2 px-3 py-1 bg-muted/50 border-b border-border sticky left-0"
              >
                <div className="w-6 h-6 rounded-full bg-primary/20 flex items-center justify-center text-[10px] font-semibold text-primary shrink-0">
                  {group.label[0]?.toUpperCase()}
                </div>
                <span className="text-xs font-medium text-foreground">{group.label}</span>
                <span className="text-xs text-muted-foreground">({group.rows.length})</span>
              </div>
            )}

            {group.rows.map((record, ri) => {
              const left = barLeft(record)
              const width = barWidth(record)
              const { bg: barBg, fg: barFg } = barColors(record)
              const title = titleField ? String(record[titleField.name] ?? 'Untitled') : String(record.id)
              const isHovered = hoveredId === record.id

              return (
                <div
                  key={record.id as string}
                  style={{ display: 'flex', width: TITLE_W + totalWidth }}
                  className={cn('border-b border-border/40', ri % 2 === 0 ? 'bg-surface' : 'bg-background')}
                >
                  {/* Title cell */}
                  <div
                    style={{ width: TITLE_W }}
                    className="shrink-0 sticky left-0 z-10 px-3 py-2 border-r border-border bg-inherit flex items-center"
                  >
                    <span className="text-xs text-foreground truncate" title={title}>{title}</span>
                  </div>

                  {/* Bar area */}
                  <div style={{ width: totalWidth, position: 'relative', height: 36 }}>
                    {/* Weekend shading */}
                    {days.map((d, i) => {
                      const isWknd = d.getDay() === 0 || d.getDay() === 6
                      return isWknd ? (
                        <div
                          key={i}
                          style={{ position: 'absolute', left: i * DAY_W, width: DAY_W, top: 0, bottom: 0 }}
                          className="bg-muted/20"
                        />
                      ) : null
                    })}

                    {/* Today line */}
                    {todayOffset >= 0 && todayOffset < days.length && (
                      <div
                        style={{ position: 'absolute', left: todayOffset * DAY_W + DAY_W / 2, top: 0, bottom: 0, width: 1 }}
                        className="bg-primary/50 z-10"
                      />
                    )}

                    {/* Task bar */}
                    <div
                      style={{
                        position: 'absolute',
                        left,
                        width,
                        top: 6,
                        height: 24,
                        background: barBg,
                        borderRadius: 4,
                        opacity: 0.85,
                        cursor: onRecordClick ? 'pointer' : 'default',
                      }}
                      className="hover:opacity-100 transition-opacity"
                      onMouseEnter={() => setHoveredId(record.id as string)}
                      onMouseLeave={() => setHoveredId(null)}
                      onClick={onRecordClick ? () => onRecordClick(record) : undefined}
                      title={onRecordClick ? `${title} — click to open` : title}
                    >
                      <span
                        style={{ position: 'absolute', inset: '0 4px', display: 'flex', alignItems: 'center', color: barFg }}
                        className="text-[10px] font-medium truncate"
                      >
                        {title}
                      </span>

                      {isHovered && (
                        <BarTooltip
                          record={record}
                          titleField={titleField}
                          statusField={statusField}
                          priorityField={priorityField}
                          assigneeField={assigneeField}
                          startDateField={startDateField}
                          dueDateField={dueDateField}
                        />
                      )}
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        ))}

        {records.length === 0 && (
          <div className="py-16 text-center text-sm text-muted-foreground">
            No tasks yet — add records with start and due dates to see them here
          </div>
        )}
      </div>
    </div>
  )
}
