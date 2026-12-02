import { useState } from 'react'
import {
  DndContext, closestCenter, PointerSensor, KeyboardSensor,
  useSensor, useSensors, type DragEndEvent, DragOverlay,
} from '@dnd-kit/core'
import {
  SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy,
  useSortable,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { Plus, Calendar, User, GripVertical } from 'lucide-react'
import type { Field } from '@/types'
import { stringToBadgeStyle, isOverdue, fmtDate, priorityColor, isDoneStatus } from './viewUtils'
import { cn } from '@/utils/cn'

type Rec = Record<string, unknown>

interface Props {
  records: Rec[]
  titleField?: Field
  statusField?: Field
  assigneeField?: Field
  priorityField?: Field
  dueDateField?: Field
  onUpdate: (id: string, data: Rec) => void
  onCreate: (data: Rec) => void
}

// ── Sortable card ─────────────────────────────────────────────────────────────

function KanbanCard({
  record, titleField, assigneeField, priorityField, dueDateField,
}: {
  record: Rec
  titleField?: Field
  assigneeField?: Field
  priorityField?: Field
  dueDateField?: Field
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({
    id: record.id as string,
  })

  const title = titleField ? String(record[titleField.name] ?? '') : String(record.id ?? '')
  const assignee = assigneeField ? String(record[assigneeField.name] ?? '') : ''
  // Coerce to string-or-empty for JSX guards (`{x && <JSX/>}` rejects
  // unknown values because they can't render as ReactNode).
  const priorityRaw = priorityField ? record[priorityField.name] : null
  const dueDateRaw = dueDateField ? record[dueDateField.name] : null
  const priority = priorityRaw != null && priorityRaw !== '' ? String(priorityRaw) : ''
  const dueDate = dueDateRaw != null && dueDateRaw !== '' ? String(dueDateRaw) : ''
  const overdue = dueDateField ? isOverdue(dueDateRaw) : false
  const done = false // cards in done column still show, just greyed

  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.4 : 1 }}
      className={cn(
        'rounded-lg border border-border bg-surface p-3 space-y-2 cursor-default group/card',
        done && 'opacity-60',
      )}
    >
      <div className="flex items-start gap-2">
        <button
          {...attributes}
          {...listeners}
          className="mt-0.5 cursor-grab active:cursor-grabbing text-muted-foreground/20 hover:text-muted-foreground/60 touch-none shrink-0"
        >
          <GripVertical className="h-3.5 w-3.5" />
        </button>
        <p className="text-sm text-foreground leading-snug flex-1 min-w-0">{title || <span className="text-muted-foreground/40 italic">Untitled</span>}</p>
      </div>

      <div className="flex items-center gap-2 flex-wrap pl-5">
        {priority && (
          <span className={cn('text-[10px] px-1.5 py-0.5 rounded font-medium', priorityColor(priority))}>
            {String(priority)}
          </span>
        )}
        {dueDate && (
          <span className={cn('flex items-center gap-0.5 text-[10px]', overdue ? 'text-danger' : 'text-muted-foreground')}>
            <Calendar className="h-2.5 w-2.5" />
            {fmtDate(dueDate)}
          </span>
        )}
        {assignee && (
          <span className="flex items-center gap-0.5 text-[10px] text-muted-foreground">
            <User className="h-2.5 w-2.5" />
            {assignee}
          </span>
        )}
      </div>
    </div>
  )
}

// ── Column ────────────────────────────────────────────────────────────────────

function KanbanColumn({
  columnValue, records, statusField, titleField, assigneeField, priorityField, dueDateField, onCreate,
}: {
  columnValue: string
  records: Rec[]
  statusField?: Field
  titleField?: Field
  assigneeField?: Field
  priorityField?: Field
  dueDateField?: Field
  onCreate: (data: Rec) => void
}) {
  const [adding, setAdding] = useState(false)
  const [newTitle, setNewTitle] = useState('')
  const badgeStyle = stringToBadgeStyle(columnValue)
  const doneCol = isDoneStatus(columnValue)

  const handleAdd = () => {
    if (!newTitle.trim()) { setAdding(false); return }
    const data: Rec = {}
    if (titleField) data[titleField.name] = newTitle.trim()
    if (statusField) data[statusField.name] = columnValue
    onCreate(data)
    setNewTitle('')
    setAdding(false)
  }

  return (
    <div className="flex flex-col w-64 shrink-0 rounded-xl border border-border bg-surface/50">
      {/* Column header */}
      <div className="flex items-center gap-2 px-3 py-2.5 border-b border-border">
        <span
          className="text-xs font-semibold px-2 py-0.5 rounded-full"
          style={badgeStyle}
        >
          {columnValue || 'No Status'}
        </span>
        <span className="ml-auto text-xs text-muted-foreground">{records.length}</span>
      </div>

      {/* Cards */}
      <div className={cn('flex-1 overflow-y-auto p-2 space-y-2 min-h-[40px]', doneCol && 'opacity-80')}>
        <SortableContext items={records.map(r => r.id as string)} strategy={verticalListSortingStrategy}>
          {records.map((record) => (
            <KanbanCard
              key={record.id as string}
              record={record}
              titleField={titleField}
              assigneeField={assigneeField}
              priorityField={priorityField}
              dueDateField={dueDateField}
            />
          ))}
        </SortableContext>

        {records.length === 0 && !adding && (
          <p className="text-xs text-muted-foreground/40 text-center py-4">Drop tasks here</p>
        )}
      </div>

      {/* Add card */}
      <div className="p-2 border-t border-border/50">
        {adding ? (
          <div className="space-y-1.5">
            <input
              autoFocus
              value={newTitle}
              onChange={(e) => setNewTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') handleAdd()
                if (e.key === 'Escape') { setAdding(false); setNewTitle('') }
              }}
              placeholder="Task title…"
              className="w-full h-7 px-2 text-xs bg-background border border-input rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
            />
            <div className="flex gap-1">
              <button
                onClick={handleAdd}
                className="flex-1 h-6 text-[11px] rounded bg-primary text-primary-foreground hover:bg-primary/90 transition-colors"
              >
                Add
              </button>
              <button
                onClick={() => { setAdding(false); setNewTitle('') }}
                className="flex-1 h-6 text-[11px] rounded border border-border text-muted-foreground hover:text-foreground transition-colors"
              >
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <button
            onClick={() => setAdding(true)}
            className="w-full flex items-center gap-1 px-1 py-1 text-xs text-muted-foreground/50 hover:text-muted-foreground transition-colors rounded hover:bg-muted/30"
          >
            <Plus className="h-3.5 w-3.5" />
            Add task
          </button>
        )}
      </div>
    </div>
  )
}

// ── Main Kanban view ──────────────────────────────────────────────────────────

export function KanbanView({ records, titleField, statusField, assigneeField, priorityField, dueDateField, onUpdate, onCreate }: Props) {
  const [activeId, setActiveId] = useState<string | null>(null)

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  // Derive columns from unique status values; preserve insertion order
  const columns: string[] = []
  if (statusField) {
    const seen = new Set<string>()
    // Fixed order preference
    const preferred = ['To Do', 'In Progress', 'In Review', 'Done']
    for (const p of preferred) {
      if (records.some(r => String(r[statusField.name] ?? '') === p)) {
        seen.add(p); columns.push(p)
      }
    }
    for (const r of records) {
      const v = String(r[statusField.name] ?? '')
      if (!seen.has(v)) { seen.add(v); columns.push(v) }
    }
    if (columns.length === 0) columns.push('No Status')
  } else {
    columns.push('All Tasks')
  }

  const recordsByColumn = (col: string) =>
    records.filter(r =>
      statusField
        ? String(r[statusField.name] ?? '') === col || (col === 'No Status' && !r[statusField.name])
        : true,
    )

  // Find which column a record belongs to
  const colForRecord = (id: string): string => {
    const r = records.find(r => r.id === id)
    if (!r || !statusField) return columns[0]
    return String(r[statusField.name] ?? '') || 'No Status'
  }

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event
    setActiveId(null)
    if (!over || !statusField) return
    const overId = String(over.id)

    // over.id could be a record id or a column value
    const targetCol = columns.includes(overId)
      ? overId
      : colForRecord(overId)

    const sourceCol = colForRecord(String(active.id))
    if (targetCol === sourceCol) return

    onUpdate(String(active.id), { [statusField.name]: targetCol === 'No Status' ? '' : targetCol })
  }

  const activeRecord = activeId ? records.find(r => r.id === activeId) : null

  if (!statusField) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <p className="text-sm font-medium text-muted-foreground">No status field detected</p>
        <p className="text-xs text-muted-foreground mt-1">Add a field named <code className="bg-muted px-1 rounded">status</code> to enable column grouping</p>
      </div>
    )
  }

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCenter}
      onDragStart={(e) => setActiveId(String(e.active.id))}
      onDragEnd={handleDragEnd}
    >
      <div className="flex gap-3 overflow-x-auto pb-2 h-full">
        {columns.map((col) => (
          <KanbanColumn
            key={col}
            columnValue={col}
            records={recordsByColumn(col)}
            statusField={statusField}
            titleField={titleField}
            assigneeField={assigneeField}
            priorityField={priorityField}
            dueDateField={dueDateField}
            onCreate={onCreate}
          />
        ))}
      </div>

      <DragOverlay>
        {activeRecord && (
          <div className="rounded-lg border border-border bg-surface p-3 shadow-xl w-64 opacity-90">
            <p className="text-sm text-foreground">
              {titleField ? String(activeRecord[titleField.name] ?? 'Untitled') : 'Task'}
            </p>
          </div>
        )}
      </DragOverlay>
    </DndContext>
  )
}
