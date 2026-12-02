import { useState, useRef } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Search, UserCheck } from 'lucide-react'
import type { Field, Table } from '@/types'
import { useAuthStore } from '@/store/authStore'
import { tablesApi } from '@/api/tables'
import { cn } from '@/utils/cn'

type Rec = Record<string, unknown>

interface Props {
  orgId: string
  tableId: string
  fields: Field[]
  assigneeField?: Field
  table: Table
}

const SYSTEM = new Set(['created_at', 'updated_at', 'created_by', 'updated_by'])

function inputTypeFor(ft: string): string {
  if (['number', 'integer', 'decimal'].includes(ft)) return 'number'
  if (ft === 'date') return 'date'
  if (['datetime', 'timestamp'].includes(ft)) return 'datetime-local'
  if (ft === 'email') return 'email'
  return 'text'
}

export function MyTasksView({ orgId, tableId, fields, assigneeField, table }: Props) {
  const qc = useQueryClient()
  const user = useAuthStore((s) => s.user)

  const [page, setPage] = useState(1)
  const pageSize = 50
  const [editingCell, setEditingCell] = useState<{ rowId: string; col: string } | null>(null)
  const [editValue, setEditValue] = useState('')
  const inputRef = useRef<HTMLInputElement>(null)

  const visibleFields = fields.filter(f => !f.is_primary_key && !SYSTEM.has(f.name))

  const queryKey = ['my-tasks', tableId, user?.full_name, page]
  const { data, isLoading } = useQuery({
    queryKey,
    queryFn: () => tablesApi.listRecords(orgId, tableId, {
      page,
      page_size: pageSize,
      filter_col: assigneeField?.name,
      filter_val: user?.full_name ?? '',
    }),
    enabled: !!assigneeField && !!user,
  })

  const updateMutation = useMutation({
    mutationFn: ({ id, data }: { id: string; data: Rec }) =>
      tablesApi.updateRecord(orgId, tableId, id, data),
    onSuccess: () => qc.invalidateQueries({ queryKey }),
  })

  const createMutation = useMutation({
    mutationFn: (data: Rec) => tablesApi.createRecord(orgId, tableId, data),
    onSuccess: () => qc.invalidateQueries({ queryKey }),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => tablesApi.deleteRecord(orgId, tableId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey }),
  })

  const startEdit = (rowId: string, col: string, val: unknown) => {
    setEditingCell({ rowId, col })
    setEditValue(val != null ? String(val) : '')
    setTimeout(() => inputRef.current?.focus(), 0)
  }

  const commitEdit = () => {
    if (!editingCell) return
    updateMutation.mutate({ id: editingCell.rowId, data: { [editingCell.col]: editValue } })
    setEditingCell(null)
  }

  if (!assigneeField) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <UserCheck className="h-10 w-10 text-muted-foreground/20 mb-3" />
        <p className="text-sm font-medium text-muted-foreground">No assignee field detected</p>
        <p className="text-xs text-muted-foreground mt-1 max-w-xs">
          Add a field named <code className="bg-muted px-1 rounded">assignee</code> or <code className="bg-muted px-1 rounded">assigned_to</code> to use this view
        </p>
      </div>
    )
  }

  const rows = data?.items ?? []
  const total = data?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  return (
    <div className="flex flex-col h-full gap-3">
      {/* Header */}
      <div className="flex items-center gap-2 shrink-0">
        <div className="flex items-center gap-2 px-3 py-1.5 rounded-md bg-primary/10 border border-primary/20">
          <Search className="h-3.5 w-3.5 text-primary" />
          <span className="text-sm text-primary font-medium">
            Tasks assigned to {user?.full_name ?? 'you'}
          </span>
        </div>
        <span className="text-xs text-muted-foreground ml-auto">{total} task{total !== 1 ? 's' : ''}</span>
      </div>

      {/* Grid */}
      <div className="flex-1 min-h-0 rounded-lg border border-border overflow-auto bg-card">
        {isLoading ? (
          <div className="flex items-center justify-center py-12">
            <p className="text-sm text-muted-foreground">Loading your tasks…</p>
          </div>
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-20 text-center">
            <UserCheck className="h-10 w-10 text-muted-foreground/20 mb-3" />
            <p className="text-sm font-medium text-muted-foreground">No tasks assigned to you</p>
            <p className="text-xs text-muted-foreground mt-1">Tasks where assignee = "{user?.full_name}" will appear here</p>
          </div>
        ) : (
          <table className="text-sm w-full" style={{ tableLayout: 'fixed', minWidth: '100%' }}>
            <thead className="sticky top-0 z-10">
              <tr className="border-b border-border bg-muted/90">
                {visibleFields.map(f => (
                  <th key={f.id} className="text-left px-3 py-2 text-xs font-medium text-muted-foreground whitespace-nowrap">
                    {f.name}
                  </th>
                ))}
                <th className="w-10" />
              </tr>
            </thead>
            <tbody>
              {rows.map((record, i) => (
                <tr key={record.id as string} className={cn('border-b border-border/50 hover:bg-muted/30 group/row', i % 2 === 0 ? 'bg-surface' : 'bg-background')}>
                  {visibleFields.map(f => {
                    const rowId = record.id as string
                    const isEditing = editingCell?.rowId === rowId && editingCell?.col === f.name
                    const val = record[f.name]
                    const editable = !f.is_system && !f.is_primary_key
                    const isBool = ['boolean', 'checkbox'].includes(f.field_type)

                    return (
                      <td
                        key={f.id}
                        className={cn(
                          'px-3 py-1.5 overflow-hidden',
                          editable && !isEditing && !isBool && 'cursor-pointer hover:bg-primary/5',
                          isEditing && 'p-0',
                        )}
                        onClick={() => editable && !isEditing && !isBool && startEdit(rowId, f.name, val)}
                      >
                        {isBool ? (
                          <button
                            onClick={() => editable && updateMutation.mutate({ id: rowId, data: { [f.name]: !val } })}
                            className={cn('h-4 w-4 rounded border transition-colors', val ? 'bg-primary border-primary' : 'border-input')}
                          />
                        ) : isEditing ? (
                          <input
                            ref={inputRef}
                            type={inputTypeFor(f.field_type)}
                            value={editValue}
                            onChange={e => setEditValue(e.target.value)}
                            onBlur={commitEdit}
                            onKeyDown={e => {
                              if (e.key === 'Enter') { e.preventDefault(); commitEdit() }
                              if (e.key === 'Escape') setEditingCell(null)
                            }}
                            className="w-full h-full px-3 py-1.5 bg-primary/10 border-0 outline-none ring-1 ring-inset ring-primary text-foreground text-sm"
                          />
                        ) : (
                          <span className={cn('block truncate text-xs', !val && editable && 'text-muted-foreground/40 italic')}>
                            {val != null ? String(val) : (editable ? 'empty' : '')}
                          </span>
                        )}
                      </td>
                    )
                  })}
                  <td className="w-10 opacity-0 group-hover/row:opacity-100 transition-opacity">
                    <button
                      onClick={() => deleteMutation.mutate(record.id as string)}
                      className="p-1 text-muted-foreground/40 hover:text-destructive transition-colors"
                    >
                      ×
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* Add + Pagination footer */}
      <div className="flex items-center justify-between shrink-0">
        <button
          onClick={() => createMutation.mutate({ [assigneeField.name]: user?.full_name ?? '' })}
          disabled={createMutation.isPending}
          className="flex items-center gap-1.5 text-xs text-muted-foreground/50 hover:text-muted-foreground transition-colors disabled:opacity-40"
        >
          <Plus className="h-3.5 w-3.5" />
          Add task (assigned to me)
        </button>

        {total > pageSize && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <button disabled={page <= 1} onClick={() => setPage(p => p - 1)} className="px-2 py-0.5 rounded border border-border disabled:opacity-30">‹</button>
            <span>{page} / {totalPages}</span>
            <button disabled={page >= totalPages} onClick={() => setPage(p => p + 1)} className="px-2 py-0.5 rounded border border-border disabled:opacity-30">›</button>
          </div>
        )}
      </div>
    </div>
  )
}
