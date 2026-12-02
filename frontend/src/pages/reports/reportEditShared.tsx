import React from 'react'
import { Plus, Trash2, ChevronDown } from 'lucide-react'

import type { MapRow } from '@/components/columns/ColumnMapEditor'

// ── Report column override (PITAI report builder) ───────────────────────────
// A presentation-only subset of the data grid's ColumnOverride. Reports are
// read-only, so we keep label/render-as/width/visibility/order and the
// lookup/relation display config.
export interface ReportColumnOverride {
  display_label?: string
  field_type_override?: string
  width?: number
  hidden?: boolean
  sort_order?: number
  lookup_id?: string
  relation_table_id?: string
  relation_display_field?: string
  lookup_field_map?: MapRow[]
  relation_field_map?: MapRow[]
}

export type { MapRow }

// ── Row color-coding ─────────────────────────────────────────────────────────
export interface RowColorCoding {
  field: string
  colors: Record<string, string>
}


// ── Filter builder ────────────────────────────────────────────────────────────
export interface ReportFilter {
  field: string
  op: string
  value: string
}

export const FILTER_OPS = [
  { value: 'eq', label: 'equals' },
  { value: 'neq', label: 'not equals' },
  { value: 'contains', label: 'contains' },
  { value: 'gt', label: '>' },
  { value: 'lt', label: '<' },
  { value: 'gte', label: '>=' },
  { value: 'lte', label: '<=' },
  { value: 'is_empty', label: 'is empty' },
  { value: 'is_not_empty', label: 'is not empty' },
]
export const NO_VALUE_OPS = new Set(['is_empty', 'is_not_empty'])

// Shared themed styles for compact form controls
const fieldCls = 'h-8 w-full text-xs rounded-md border border-input bg-input text-foreground pl-2 pr-6 appearance-none cursor-pointer focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-50'
const valueCls = 'h-8 text-xs rounded-md border border-input bg-transparent text-foreground px-2 placeholder:text-muted-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-ring flex-1 min-w-[80px]'

export function NativeSelect({ className = '', ...props }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className="relative">
      <select className={`${fieldCls} ${className}`} {...props} />
      <ChevronDown className="pointer-events-none absolute right-1.5 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
    </div>
  )
}

export function FilterBuilder({
  filters,
  columns,
  onChange,
}: {
  filters: ReportFilter[]
  columns: string[]
  onChange: (f: ReportFilter[]) => void
}) {
  const addFilter = () =>
    onChange([...filters, { field: columns[0] ?? '', op: 'eq', value: '' }])

  const updateFilter = (i: number, patch: Partial<ReportFilter>) =>
    onChange(filters.map((f, idx) => (idx === i ? { ...f, ...patch } : f)))

  const removeFilter = (i: number) =>
    onChange(filters.filter((_, idx) => idx !== i))

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <p className="text-sm font-medium text-foreground">Filters</p>
        <button
          type="button"
          onClick={addFilter}
          className="flex items-center gap-1 text-xs text-primary hover:text-primary/80 transition-colors"
        >
          <Plus className="h-3 w-3" /> Add filter
        </button>
      </div>
      {filters.length === 0 && (
        <p className="text-xs text-muted-foreground">No filters — showing all records.</p>
      )}
      {filters.map((f, i) => (
        <div key={i} className="grid grid-cols-[1fr_1fr_auto] gap-1.5">
          <NativeSelect value={f.field} onChange={(e) => updateFilter(i, { field: e.target.value })}>
            {columns.map((c) => <option key={c} value={c}>{c}</option>)}
          </NativeSelect>
          <NativeSelect value={f.op} onChange={(e) => updateFilter(i, { op: e.target.value })}>
            {FILTER_OPS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </NativeSelect>
          <button
            type="button"
            onClick={() => removeFilter(i)}
            className="p-1 rounded text-muted-foreground/40 hover:text-destructive hover:bg-destructive/10 transition-colors"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
          {!NO_VALUE_OPS.has(f.op) && (
            <input
              type="text"
              value={f.value}
              onChange={(e) => updateFilter(i, { value: e.target.value })}
              placeholder="value"
              className={`${valueCls} col-span-2`}
            />
          )}
        </div>
      ))}
    </div>
  )
}

export const REPORT_TYPES = [
  { value: 'table', label: 'Table Report' },
  { value: 'summary', label: 'Summary Report' },
]
