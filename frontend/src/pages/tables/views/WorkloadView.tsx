import { useState } from 'react'
import { ChevronDown, ChevronRight, Users } from 'lucide-react'
import type { Field } from '@/types'
import { isOverdue, isToday, isDueThisWeek, isDoneStatus, fmtDate, initials, stringToColor, priorityColor } from './viewUtils'
import { cn } from '@/utils/cn'

type Rec = Record<string, unknown>

interface Props {
  records: Rec[]
  assigneeField?: Field
  dueDateField?: Field
  statusField?: Field
  titleField?: Field
  priorityField?: Field
}

interface PersonStats {
  assignee: string
  overdue: Rec[]
  dueToday: Rec[]
  dueThisWeek: Rec[]
  future: Rec[]
  done: Rec[]
  total: number
}

function buildStats(records: Rec[], assigneeField: Field, dueDateField?: Field, statusField?: Field): PersonStats[] {
  const map = new Map<string, Rec[]>()

  for (const r of records) {
    const key = assigneeField ? String(r[assigneeField.name] ?? 'Unassigned') : 'Unassigned'
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(r)
  }

  const stats: PersonStats[] = []
  for (const [assignee, recs] of map) {
    const done: Rec[] = []
    const overdue: Rec[] = []
    const dueToday: Rec[] = []
    const dueThisWeek: Rec[] = []
    const future: Rec[] = []

    for (const r of recs) {
      const statusVal = statusField ? r[statusField.name] : null
      if (isDoneStatus(statusVal)) { done.push(r); continue }
      const dueVal = dueDateField ? r[dueDateField.name] : null
      if (!dueVal) { future.push(r); continue }
      if (isOverdue(dueVal)) { overdue.push(r); continue }
      if (isToday(dueVal)) { dueToday.push(r); continue }
      if (isDueThisWeek(dueVal)) { dueThisWeek.push(r); continue }
      future.push(r)
    }

    stats.push({ assignee, overdue, dueToday, dueThisWeek, future, done, total: recs.length })
  }

  // Sort: most overdue first, then by total desc
  stats.sort((a, b) => b.overdue.length - a.overdue.length || b.total - a.total)
  return stats
}

// ── Stat chip ─────────────────────────────────────────────────────────────────

function StatChip({ count, label, colorClass }: { count: number; label: string; colorClass: string }) {
  if (count === 0) return null
  return (
    <span className={cn('inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full font-medium', colorClass)}>
      {count} {label}
    </span>
  )
}

// ── Task list row ─────────────────────────────────────────────────────────────

function TaskRow({ record, titleField, dueDateField, statusField, priorityField }: {
  record: Rec; titleField?: Field; dueDateField?: Field; statusField?: Field; priorityField?: Field
}) {
  const title = titleField ? String(record[titleField.name] ?? 'Untitled') : String(record.id)
  // String-coerce the values used inside JSX guards so they satisfy
  // React's ReactNode constraint (the bare unknown && JSX shape fails).
  const dueRaw = dueDateField ? record[dueDateField.name] : null
  const priorityRaw = priorityField ? record[priorityField.name] : null
  const due = dueRaw != null && dueRaw !== '' ? String(dueRaw) : ''
  const status = statusField ? String(record[statusField.name] ?? '') : ''
  const priority = priorityRaw != null && priorityRaw !== '' ? String(priorityRaw) : ''
  const overdue = dueRaw ? isOverdue(dueRaw) : false
  const todayDue = dueRaw ? isToday(dueRaw) : false

  return (
    <div className="flex items-center gap-3 px-3 py-1.5 border-b border-border/30 last:border-0 hover:bg-muted/20 transition-colors">
      <span className="flex-1 text-xs text-foreground truncate">{title}</span>
      {priority && (
        <span className={cn('text-[10px] px-1.5 py-0.5 rounded shrink-0', priorityColor(priority))}>
          {String(priority)}
        </span>
      )}
      {status && (
        <span
          className="text-[10px] px-1.5 py-0.5 rounded shrink-0"
          style={{ background: `${stringToColor(status)}22`, color: stringToColor(status) }}
        >
          {status}
        </span>
      )}
      {due && (
        <span className={cn('text-[10px] shrink-0', overdue ? 'text-danger font-medium' : todayDue ? 'text-warning' : 'text-muted-foreground')}>
          {fmtDate(due)}
        </span>
      )}
    </div>
  )
}

// ── Person card ───────────────────────────────────────────────────────────────

function PersonCard({ stats, titleField, dueDateField, statusField, priorityField }: {
  stats: PersonStats; titleField?: Field; dueDateField?: Field; statusField?: Field; priorityField?: Field
}) {
  const [expanded, setExpanded] = useState(false)
  const allTasks = [...stats.overdue, ...stats.dueToday, ...stats.dueThisWeek, ...stats.future, ...stats.done]
  const avatarColor = stringToColor(stats.assignee)

  return (
    <div className="rounded-xl border border-border bg-surface overflow-hidden">
      <div
        className="flex items-center gap-3 px-4 py-3 cursor-pointer hover:bg-muted/20 transition-colors"
        onClick={() => setExpanded(v => !v)}
      >
        {/* Avatar */}
        <div
          className="w-8 h-8 rounded-full flex items-center justify-center text-xs font-semibold text-white shrink-0"
          style={{ background: avatarColor }}
        >
          {initials(stats.assignee) || '?'}
        </div>

        {/* Name + stats */}
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium text-foreground truncate">{stats.assignee}</p>
          <div className="flex items-center gap-1.5 flex-wrap mt-1">
            <StatChip count={stats.overdue.length} label="overdue" colorClass="bg-danger/15 text-danger" />
            <StatChip count={stats.dueToday.length} label="due today" colorClass="bg-warning/15 text-warning" />
            <StatChip count={stats.dueThisWeek.length} label="this week" colorClass="bg-info/15 text-info" />
            <StatChip count={stats.future.length} label="future" colorClass="bg-muted text-muted-foreground" />
            <StatChip count={stats.done.length} label="done" colorClass="bg-success/15 text-success" />
          </div>
        </div>

        {/* Total + expand */}
        <div className="flex items-center gap-2 shrink-0">
          <span className="text-xs font-semibold text-muted-foreground">{stats.total}</span>
          {expanded
            ? <ChevronDown className="h-4 w-4 text-muted-foreground" />
            : <ChevronRight className="h-4 w-4 text-muted-foreground" />
          }
        </div>
      </div>

      {/* Expanded task list */}
      {expanded && (
        <div className="border-t border-border bg-background/50">
          {allTasks.length === 0 ? (
            <p className="px-4 py-3 text-xs text-muted-foreground">No tasks</p>
          ) : (
            allTasks.map(r => (
              <TaskRow
                key={r.id as string}
                record={r}
                titleField={titleField}
                dueDateField={dueDateField}
                statusField={statusField}
                priorityField={priorityField}
              />
            ))
          )}
        </div>
      )}
    </div>
  )
}

// ── Main workload view ────────────────────────────────────────────────────────

export function WorkloadView({ records, assigneeField, dueDateField, statusField, titleField, priorityField }: Props) {
  if (!assigneeField) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <Users className="h-10 w-10 text-muted-foreground/20 mb-3" />
        <p className="text-sm font-medium text-muted-foreground">No assignee field detected</p>
        <p className="text-xs text-muted-foreground mt-1 max-w-xs">
          Add a field named <code className="bg-muted px-1 rounded">assignee</code> or <code className="bg-muted px-1 rounded">assigned_to</code> to use this view
        </p>
      </div>
    )
  }

  const stats = buildStats(records, assigneeField, dueDateField, statusField)

  // Summary row
  const totals = stats.reduce(
    (acc, s) => ({
      overdue: acc.overdue + s.overdue.length,
      dueToday: acc.dueToday + s.dueToday.length,
      done: acc.done + s.done.length,
    }),
    { overdue: 0, dueToday: 0, done: 0 },
  )

  return (
    <div className="flex flex-col gap-4">
      {/* Summary banner */}
      <div className="flex items-center gap-4 px-4 py-3 rounded-xl border border-border bg-surface/50">
        <span className="text-xs text-muted-foreground">{stats.length} people · {records.length} tasks</span>
        <div className="flex items-center gap-3 ml-auto">
          {totals.overdue > 0 && (
            <span className="text-xs text-danger font-medium">{totals.overdue} overdue</span>
          )}
          {totals.dueToday > 0 && (
            <span className="text-xs text-warning font-medium">{totals.dueToday} due today</span>
          )}
          <span className="text-xs text-success">{totals.done} done</span>
        </div>
      </div>

      {/* Person cards */}
      <div className="space-y-3">
        {stats.map(s => (
          <PersonCard
            key={s.assignee}
            stats={s}
            titleField={titleField}
            dueDateField={dueDateField}
            statusField={statusField}
            priorityField={priorityField}
          />
        ))}
      </div>

      {records.length === 0 && (
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <Users className="h-10 w-10 text-muted-foreground/20 mb-3" />
          <p className="text-sm text-muted-foreground">No records yet</p>
        </div>
      )}
    </div>
  )
}
