import { useState } from 'react'
import { ChevronLeft, ChevronRight, X } from 'lucide-react'
import type { Field } from '@/types'
import { parseDate, fmtDateLong, stringToBadgeStyle, priorityColor } from './viewUtils'
import { cn } from '@/utils/cn'

type Rec = Record<string, unknown>

interface Props {
  records: Rec[]
  dueDateField?: Field
  titleField?: Field
  statusField?: Field
  priorityField?: Field
  assigneeField?: Field
}

const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December']

function buildCalendarDays(year: number, month: number): Date[] {
  const first = new Date(year, month, 1)
  const last = new Date(year, month + 1, 0)
  const days: Date[] = []

  // Leading days from previous month
  for (let i = 0; i < first.getDay(); i++) {
    days.push(new Date(year, month, -first.getDay() + i + 1))
  }
  // Days in month
  for (let d = 1; d <= last.getDate(); d++) days.push(new Date(year, month, d))
  // Trailing days to fill 6 rows
  const remaining = 42 - days.length
  for (let i = 1; i <= remaining; i++) days.push(new Date(year, month + 1, i))

  return days
}

function isSameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
}

// ── Task chip ─────────────────────────────────────────────────────────────────

function TaskChip({ record, titleField, statusField, onClick }: {
  record: Rec
  titleField?: Field
  statusField?: Field
  onClick: () => void
}) {
  const title = titleField ? String(record[titleField.name] ?? 'Untitled') : 'Task'
  const status = statusField ? String(record[statusField.name] ?? '') : ''
  const badgeStyle = status ? stringToBadgeStyle(status) : undefined

  return (
    <button
      onClick={(e) => { e.stopPropagation(); onClick() }}
      className="w-full text-left px-1.5 py-0.5 rounded text-[10px] truncate hover:opacity-80 transition-opacity"
      style={badgeStyle ?? { background: 'hsl(250,40%,20%)', color: 'hsl(250,70%,75%)' }}
      title={title}
    >
      {title}
    </button>
  )
}

// ── Detail popover ────────────────────────────────────────────────────────────

function TaskDetailPopover({ record, titleField, statusField, priorityField, assigneeField, dueDateField, onClose }: {
  record: Rec
  titleField?: Field
  statusField?: Field
  priorityField?: Field
  assigneeField?: Field
  dueDateField?: Field
  onClose: () => void
}) {
  const title = titleField ? String(record[titleField.name] ?? 'Untitled') : 'Task'
  const status = statusField ? String(record[statusField.name] ?? '') : ''
  const priority = priorityField ? String(record[priorityField.name] ?? '') : ''
  const assignee = assigneeField ? String(record[assigneeField.name] ?? '') : ''
  // Coerce to string for the JSX guard so React's ReactNode constraint
  // is satisfied (unknown → boolean conversion via `&&` isn't allowed
  // directly). Empty string when missing → falls through the conditional.
  const dueDateRaw = dueDateField ? record[dueDateField.name] : null
  const dueDate = dueDateRaw != null && dueDateRaw !== '' ? String(dueDateRaw) : ''

  return (
    <div className="absolute z-50 w-56 rounded-lg border border-border bg-surface-raised shadow-xl p-3 space-y-2 top-full left-0 mt-1">
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-medium text-foreground leading-snug">{title}</p>
        <button onClick={onClose} className="text-muted-foreground hover:text-foreground shrink-0">
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="space-y-1 text-xs">
        {status && (
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground w-14 shrink-0">Status</span>
            <span
              className="px-1.5 py-0.5 rounded text-[10px]"
              style={stringToBadgeStyle(status)}
            >{status}</span>
          </div>
        )}
        {priority && (
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground w-14 shrink-0">Priority</span>
            <span className={cn('px-1.5 py-0.5 rounded text-[10px]', priorityColor(priority))}>{priority}</span>
          </div>
        )}
        {assignee && (
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground w-14 shrink-0">Assignee</span>
            <span className="text-foreground">{assignee}</span>
          </div>
        )}
        {dueDate && (
          <div className="flex items-center gap-1.5">
            <span className="text-muted-foreground w-14 shrink-0">Due</span>
            <span className="text-foreground">{fmtDateLong(dueDate)}</span>
          </div>
        )}
      </div>
    </div>
  )
}

// ── Main calendar view ────────────────────────────────────────────────────────

export function CalendarView({ records, dueDateField, titleField, statusField, priorityField, assigneeField }: Props) {
  const today = new Date()
  const [year, setYear] = useState(today.getFullYear())
  const [month, setMonth] = useState(today.getMonth())
  const [selectedRecord, setSelectedRecord] = useState<{ record: Rec; dayIdx: number } | null>(null)

  const days = buildCalendarDays(year, month)

  const prevMonth = () => {
    if (month === 0) { setYear(y => y - 1); setMonth(11) }
    else setMonth(m => m - 1)
    setSelectedRecord(null)
  }
  const nextMonth = () => {
    if (month === 11) { setYear(y => y + 1); setMonth(0) }
    else setMonth(m => m + 1)
    setSelectedRecord(null)
  }

  if (!dueDateField) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <p className="text-sm font-medium text-muted-foreground">No date field detected</p>
        <p className="text-xs text-muted-foreground mt-1">
          Add a field named <code className="bg-muted px-1 rounded">due_date</code> or <code className="bg-muted px-1 rounded">deadline</code> to use this view
        </p>
      </div>
    )
  }

  const recordsForDay = (day: Date): Rec[] =>
    records.filter(r => {
      const d = parseDate(r[dueDateField.name])
      return d ? isSameDay(d, day) : false
    })

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Month navigation */}
      <div className="flex items-center gap-3 shrink-0">
        <button
          onClick={prevMonth}
          className="p-1.5 rounded-md border border-border text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ChevronLeft className="h-4 w-4" />
        </button>
        <h2 className="text-base font-semibold text-foreground min-w-[160px] text-center">
          {MONTHS[month]} {year}
        </h2>
        <button
          onClick={nextMonth}
          className="p-1.5 rounded-md border border-border text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ChevronRight className="h-4 w-4" />
        </button>
        <button
          onClick={() => { setYear(today.getFullYear()); setMonth(today.getMonth()) }}
          className="ml-2 text-xs text-primary hover:underline"
        >
          Today
        </button>
        <span className="ml-auto text-xs text-muted-foreground">
          {records.filter(r => {
            const d = parseDate(r[dueDateField.name])
            return d && d.getFullYear() === year && d.getMonth() === month
          }).length} tasks this month
        </span>
      </div>

      {/* Day-of-week header */}
      <div className="grid grid-cols-7 border-b border-border shrink-0">
        {DAYS.map(d => (
          <div key={d} className="text-center text-xs font-medium text-muted-foreground py-1.5">
            {d}
          </div>
        ))}
      </div>

      {/* Calendar grid */}
      <div className="grid grid-cols-7 flex-1 min-h-0 overflow-y-auto" style={{ gridTemplateRows: 'repeat(6, minmax(80px, 1fr))' }}>
        {days.map((day, idx) => {
          const isCurrentMonth = day.getMonth() === month
          const isTodayDay = isSameDay(day, today)
          const dayRecords = recordsForDay(day)
          const MAX_VISIBLE = 3
          const overflow = dayRecords.length - MAX_VISIBLE

          return (
            <div
              key={idx}
              className={cn(
                'border-b border-r border-border p-1 relative min-h-[80px]',
                !isCurrentMonth && 'bg-muted/20',
                isTodayDay && 'bg-primary/5',
              )}
            >
              <span className={cn(
                'text-xs font-medium inline-flex items-center justify-center w-5 h-5 rounded-full mb-0.5',
                isTodayDay ? 'bg-primary text-primary-foreground' : isCurrentMonth ? 'text-foreground' : 'text-muted-foreground/40',
              )}>
                {day.getDate()}
              </span>

              <div className="space-y-0.5">
                {dayRecords.slice(0, MAX_VISIBLE).map(record => (
                  <div key={record.id as string} className="relative">
                    <TaskChip
                      record={record}
                      titleField={titleField}
                      statusField={statusField}
                      onClick={() => setSelectedRecord(
                        selectedRecord?.record.id === record.id ? null : { record, dayIdx: idx }
                      )}
                    />
                    {selectedRecord != null && selectedRecord.record.id === record.id && selectedRecord.dayIdx === idx && (
                      <TaskDetailPopover
                        record={record}
                        titleField={titleField}
                        statusField={statusField}
                        priorityField={priorityField}
                        assigneeField={assigneeField}
                        dueDateField={dueDateField}
                        onClose={() => setSelectedRecord(null)}
                      />
                    )}
                  </div>
                ))}
                {overflow > 0 && (
                  <p className="text-[10px] text-muted-foreground px-1">+{overflow} more</p>
                )}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}
