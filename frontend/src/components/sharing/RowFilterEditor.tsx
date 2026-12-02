/**
 * Which rows of a shared table another org receives — conditions on this
 * table's own columns. Same stored shape as role row security, without the
 * "current user" values (there is no user on the other side).
 */
import { Plus, Trash2 } from 'lucide-react'
import type { RowFilter, RowFilterCondition, ShareField } from '@/api/shares'

const OPS: Array<{ value: string; label: string; noValue?: boolean }> = [
  { value: 'eq', label: 'is' },
  { value: 'neq', label: 'is not' },
  { value: 'in', label: 'is one of' },
  { value: 'contains', label: 'contains' },
  { value: 'starts_with', label: 'starts with' },
  { value: 'gt', label: '>' },
  { value: 'gte', label: '≥' },
  { value: 'lt', label: '<' },
  { value: 'lte', label: '≤' },
  { value: 'is_null', label: 'is empty', noValue: true },
  { value: 'is_not_null', label: 'is not empty', noValue: true },
]

const cls = 'h-8 px-2 text-xs bg-surface border border-border rounded-md text-foreground'

export function RowFilterEditor({
  columns, value, onChange,
}: {
  columns: ShareField[]
  value: RowFilter | null
  onChange: (next: RowFilter | null) => void
}) {
  const conditions = value?.conditions ?? []
  const logic = value?.logic ?? 'AND'
  const set = (next: RowFilterCondition[], nextLogic = logic) =>
    onChange(next.length ? { conditions: next, logic: nextLogic } : null)
  const patch = (i: number, p: Partial<RowFilterCondition>) =>
    set(conditions.map((c, j) => (j === i ? { ...c, ...p } : c)))

  return (
    <div className="space-y-1.5">
      {conditions.length === 0 && (
        <p className="text-[11px] text-muted-foreground">Every row. Add a condition to send only some rows.</p>
      )}
      {conditions.length > 1 && (
        <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
          Rows matching
          <select value={logic} onChange={(e) => set(conditions, e.target.value as 'AND' | 'OR')} className={cls}>
            <option value="AND">all</option>
            <option value="OR">any</option>
          </select>
          of these:
        </div>
      )}
      {conditions.map((c, i) => {
        const op = OPS.find((o) => o.value === c.op) ?? OPS[0]
        const shown = Array.isArray(c.value) ? (c.value as unknown[]).join(', ') : String(c.value ?? '')
        return (
          <div key={i} className="flex items-center gap-1.5">
            <select value={c.field} onChange={(e) => patch(i, { field: e.target.value })} className={`flex-1 ${cls}`}>
              <option value="">— column —</option>
              {columns.map((f) => <option key={f.id} value={f.name}>{f.label || f.name}</option>)}
            </select>
            <select value={c.op} onChange={(e) => patch(i, { op: e.target.value })} className={cls}>
              {OPS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
            {!op.noValue && (
              <input
                value={shown}
                onChange={(e) => patch(i, {
                  value: c.op === 'in' ? e.target.value.split(',').map((s) => s.trim()).filter(Boolean) : e.target.value,
                })}
                placeholder={c.op === 'in' ? 'a, b, c' : 'value'}
                className={`flex-1 ${cls}`}
              />
            )}
            <button type="button" onClick={() => set(conditions.filter((_, j) => j !== i))}
              className="p-1 text-muted-foreground/60 hover:text-destructive" title="Remove">
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        )
      })}
      <button type="button" onClick={() => set([...conditions, { field: columns[0]?.name ?? '', op: 'eq', value: '' }])}
        className="h-7 px-2 rounded border border-border text-[11px] hover:bg-muted/50 flex items-center gap-1">
        <Plus className="h-3 w-3" /> Condition
      </button>
    </div>
  )
}
