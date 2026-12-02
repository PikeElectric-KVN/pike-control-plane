import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import * as PopoverPrimitive from '@radix-ui/react-popover'
import { Check, ChevronDown, Search, X } from 'lucide-react'
import { lookupsApi, type LookupOption } from '@/api/lookups'
import { ColorDot } from '@/components/ui/status-chip'
import { useDebounced } from '@/hooks/useDebounced'
import type { ColumnFilter } from '@/types/savedView'
import { cn } from '@/utils/cn'

/**
 * One column's filter control, shaped by what the column actually holds.
 *
 * The old filter row was a bare text box for every column, which meant a
 * five-option status column made you spell one of the five. Here a closed set
 * is a checklist, a date is a range, a number is min/max, and only genuinely
 * free text still asks you to type.
 *
 * `value` is the current condition for this column (or null), and `onChange`
 * receives the next one (or null to clear). The parent owns the condition
 * list; this component owns only its own popover/draft state.
 */

const INPUT_CLS =
  'h-6 w-full text-[11px] bg-background border border-border rounded px-1.5 text-foreground ' +
  'placeholder:text-muted-foreground/50 focus:outline-none focus:ring-1 focus:ring-primary'

const TRIGGER_CLS =
  'flex h-6 w-full items-center justify-between gap-1 rounded border px-1.5 text-[11px] transition-colors'

export interface ColumnFilterControlProps {
  /** Physical column name — goes straight into the condition. */
  column: string
  /** Resolved field type after any grid override (`effectiveTypeFor`). */
  fieldType: string
  /** Human label, used in placeholders and the popover header. */
  label: string
  /** Bound lookup id, if this column has one. Drives the colored checklist. */
  lookupId?: string | null
  /** Distinct values seen on the loaded page — the checklist source for a
   *  `select` column with no lookup bound (there is no other option source). */
  distinctValues?: string[]
  /** Display names for `distinctValues` — e.g. a link column's record ids
   *  shown as the linked records' names. Missing entries show the value. */
  optionLabels?: Record<string, string>
  value: ColumnFilter | null
  onChange: (next: ColumnFilter | null) => void
}

const NUMERIC_TYPES = new Set(['number', 'integer', 'int', 'float', 'decimal', 'currency', 'percent', 'rating'])
const DATE_TYPES = new Set(['date', 'datetime', 'timestamp'])
const CHECKLIST_TYPES = new Set(['lookup', 'select', 'multi_select'])

export function ColumnFilterControl(props: ColumnFilterControlProps) {
  const { fieldType, lookupId, distinctValues } = props
  if (CHECKLIST_TYPES.has(fieldType) && (lookupId || (distinctValues && distinctValues.length > 0))) {
    return <ChecklistFilter {...props} />
  }
  if (fieldType === 'boolean') return <BooleanFilter {...props} />
  if (DATE_TYPES.has(fieldType)) return <RangeFilter {...props} inputType={fieldType === 'date' ? 'date' : 'datetime-local'} />
  if (NUMERIC_TYPES.has(fieldType)) return <RangeFilter {...props} inputType="number" />
  return <TextFilter {...props} />
}

// ── Free text ────────────────────────────────────────────────────────────────

/** Debounced so typing costs one request, not one per keystroke. */
function TextFilter({ column, label, value, onChange }: ColumnFilterControlProps) {
  const [draft, setDraft] = useState(value?.value ?? '')
  const debounced = useDebounced(draft, 350)
  // Track what we last emitted so an external clear (e.g. "Clear all filters")
  // resets the box, without the debounce echoing it straight back.
  const emitted = useRef(value?.value ?? '')

  useEffect(() => {
    const external = value?.value ?? ''
    if (external !== emitted.current) {
      emitted.current = external
      setDraft(external)
    }
  }, [value])

  useEffect(() => {
    if (debounced === emitted.current) return
    emitted.current = debounced
    onChange(debounced.trim() ? { col: column, op: 'contains', value: debounced.trim() } : null)
  }, [debounced]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <input
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      placeholder={`Filter ${label}…`}
      className={INPUT_CLS}
    />
  )
}

// ── Boolean ──────────────────────────────────────────────────────────────────

function BooleanFilter({ column, value, onChange }: ColumnFilterControlProps) {
  const current = value?.value ?? ''
  return (
    <select
      value={current}
      onChange={(e) => {
        const v = e.target.value
        onChange(v ? { col: column, op: 'eq', value: v } : null)
      }}
      className={cn(INPUT_CLS, 'cursor-pointer')}
    >
      <option value="">Any</option>
      <option value="true">Yes</option>
      <option value="false">No</option>
    </select>
  )
}

// ── Ranges (date / number) ───────────────────────────────────────────────────

/** From/To or Min/Max. Either end may be left blank — the backend degrades a
 *  one-sided `between` to `>=` or `<=`. */
function RangeFilter({
  column, label, value, onChange, inputType,
}: ColumnFilterControlProps & { inputType: 'date' | 'datetime-local' | 'number' }) {
  const [open, setOpen] = useState(false)
  const lo = value?.value ?? ''
  const hi = value?.value2 ?? ''
  const isNum = inputType === 'number'

  const emit = (nextLo: string, nextHi: string) => {
    if (!nextLo && !nextHi) return onChange(null)
    onChange({ col: column, op: 'between', value: nextLo || undefined, value2: nextHi || undefined })
  }

  const summary = lo && hi ? `${lo} → ${hi}` : lo ? `≥ ${lo}` : hi ? `≤ ${hi}` : ''

  return (
    <FilterPopover
      open={open}
      onOpenChange={setOpen}
      active={!!summary}
      summary={summary}
      placeholder={isNum ? 'Any value' : 'Any date'}
      onClear={() => onChange(null)}
    >
      <div className="space-y-2 p-2">
        <p className="text-[11px] font-medium text-foreground">{label}</p>
        <label className="flex items-center gap-2">
          <span className="w-8 shrink-0 text-[10px] text-muted-foreground">{isNum ? 'Min' : 'From'}</span>
          <input type={inputType} value={lo} onChange={(e) => emit(e.target.value, hi)} className={INPUT_CLS} />
        </label>
        <label className="flex items-center gap-2">
          <span className="w-8 shrink-0 text-[10px] text-muted-foreground">{isNum ? 'Max' : 'To'}</span>
          <input type={inputType} value={hi} onChange={(e) => emit(lo, e.target.value)} className={INPUT_CLS} />
        </label>
      </div>
    </FilterPopover>
  )
}

// ── Checklist (lookup / select / multi_select) ───────────────────────────────

function ChecklistFilter({
  column, label, lookupId, distinctValues = [], optionLabels, value, onChange,
}: ColumnFilterControlProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')

  // Reads the SAME cache key every lookup component uses, so opening the
  // filter costs no extra request on a grid that already renders the column.
  const { data: lookupOptions = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId!),
    enabled: !!lookupId,
    staleTime: 60_000,
  })

  const options: LookupOption[] = useMemo(() => {
    if (lookupId) return lookupOptions
    // No lookup bound: the only option source is what's on the loaded page.
    return distinctValues
      .map((v) => ({ value: v, label: optionLabels?.[v] ?? v }))
      .sort((a, b) => a.label.localeCompare(b.label))
  }, [lookupId, lookupOptions, distinctValues, optionLabels])

  const selected = useMemo(() => new Set(value?.values ?? []), [value])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return options
    return options.filter((o) => `${o.label} ${o.value}`.toLowerCase().includes(q))
  }, [options, query])

  const toggle = (v: string) => {
    const next = new Set(selected)
    if (next.has(v)) next.delete(v)
    else next.add(v)
    const list = options.map((o) => o.value).filter((x) => next.has(x))
    for (const x of next) if (!list.includes(x)) list.push(x)
    onChange(list.length ? { col: column, op: 'in', values: list } : null)
  }

  const summary = selected.size === 0
    ? ''
    : selected.size === 1
      ? (options.find((o) => o.value === [...selected][0])?.label ?? [...selected][0])
      : `${selected.size} selected`

  return (
    <FilterPopover
      open={open}
      onOpenChange={(o) => { setOpen(o); if (!o) setQuery('') }}
      active={selected.size > 0}
      summary={summary}
      placeholder={`Any ${label.toLowerCase()}`}
      onClear={() => onChange(null)}
    >
      {options.length > 8 && (
        <div className="flex items-center gap-1.5 border-b border-border px-2 py-1.5">
          <Search className="h-3 w-3 shrink-0 text-muted-foreground" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search options…"
            className="flex-1 bg-transparent text-[11px] text-foreground placeholder:text-muted-foreground outline-none"
          />
        </div>
      )}
      <div role="listbox" aria-multiselectable className="overflow-y-auto p-1" style={{ maxHeight: 280 }}>
        {filtered.length === 0 ? (
          <p className="px-2 py-3 text-center text-[11px] italic text-muted-foreground">
            {query ? 'No matches.' : 'No options.'}
          </p>
        ) : (
          filtered.map((o) => {
            const isSel = selected.has(o.value)
            return (
              <button
                key={o.value}
                type="button"
                role="option"
                aria-selected={isSel}
                onClick={() => toggle(o.value)}
                className={cn(
                  'flex w-full items-center gap-2 rounded px-2 py-1 text-left text-[11px] transition-colors',
                  'hover:bg-accent hover:text-accent-foreground',
                  isSel && 'bg-primary/5',
                )}
              >
                <span className={cn(
                  'flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-sm border',
                  isSel ? 'border-primary bg-primary text-primary-foreground' : 'border-input',
                )}>
                  {isSel && <Check className="h-2.5 w-2.5" />}
                </span>
                <ColorDot color={o.color} />
                <span className="truncate">{o.label || o.value}</span>
              </button>
            )
          })
        )}
      </div>
      {selected.size > 0 && (
        <button
          type="button"
          onClick={() => onChange(null)}
          className="w-full border-t border-border px-2 py-1.5 text-left text-[11px] text-muted-foreground transition-colors hover:bg-muted"
        >
          Clear
        </button>
      )}
    </FilterPopover>
  )
}

// ── Shared popover shell ─────────────────────────────────────────────────────

/** The trigger + popover chrome shared by the checklist and range controls, so
 *  they line up in the filter row exactly like the plain text box does. */
function FilterPopover({
  open, onOpenChange, active, summary, placeholder, onClear, children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  active: boolean
  summary: string
  placeholder: string
  onClear: () => void
  children: React.ReactNode
}) {
  return (
    <PopoverPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <PopoverPrimitive.Trigger asChild>
        <button
          type="button"
          className={cn(
            TRIGGER_CLS,
            active
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border bg-background text-muted-foreground/70 hover:text-foreground',
          )}
        >
          <span className="truncate">{summary || placeholder}</span>
          {active ? (
            <X
              className="h-3 w-3 shrink-0 hover:text-destructive"
              onClick={(e) => { e.stopPropagation(); onClear() }}
            />
          ) : (
            <ChevronDown className="h-3 w-3 shrink-0" />
          )}
        </button>
      </PopoverPrimitive.Trigger>
      <PopoverPrimitive.Portal>
        <PopoverPrimitive.Content
          align="start"
          sideOffset={4}
          collisionPadding={8}
          className="z-50 min-w-[200px] overflow-hidden rounded-md border border-border bg-popover text-popover-foreground shadow-md"
        >
          {children}
        </PopoverPrimitive.Content>
      </PopoverPrimitive.Portal>
    </PopoverPrimitive.Root>
  )
}

/**
 * Flatten a saved view's `filters` down to the legacy `{column: text}` dict.
 *
 * `TablePage` and the dashboard's table widget still hold filters in that
 * shape. They can't express a range or a multi-select, so a condition that
 * carries more than one value degrades to its first — better than dropping the
 * filter entirely and showing rows the saved view meant to hide.
 */
export function legacyFilterDict(
  filters: ColumnFilter[] | Record<string, string> | undefined,
): Record<string, string> {
  if (!filters) return {}
  if (!Array.isArray(filters)) return filters
  const out: Record<string, string> = {}
  for (const f of filters) {
    const v = f.values?.[0] ?? f.value ?? ''
    if (v) out[f.col] = String(v)
  }
  return out
}

/**
 * Client-side evaluation of one condition against one row.
 *
 * The data grid filters server-side; report tables already hold the full
 * result set in memory and filter locally. Same conditions, same semantics —
 * `contains` is case-insensitive here too, and comparisons fall back to string
 * order only when both sides aren't numbers or dates.
 */
export function matchesFilter(row: Record<string, unknown>, f: ColumnFilter): boolean {
  const raw = row[f.col]
  const str = raw == null ? '' : String(raw)

  if (f.op === 'is_empty') return str.trim() === ''
  if (f.op === 'is_not_empty') return str.trim() !== ''
  if (f.op === 'in') {
    const wanted = f.values ?? []
    if (!wanted.length) return true
    // A multi_select cell holds several comma-separated values; match if ANY
    // of them was picked, which is what a checklist implies.
    const parts = str.split(',').map((s) => s.trim()).filter(Boolean)
    return parts.some((p) => wanted.includes(p))
  }
  if (f.op === 'contains') {
    return str.toLowerCase().includes((f.value ?? '').toLowerCase())
  }

  const cmp = (a: string, b: string): number => {
    const na = Number(a), nb = Number(b)
    if (a.trim() !== '' && b.trim() !== '' && !isNaN(na) && !isNaN(nb)) return na - nb
    const da = Date.parse(a), db = Date.parse(b)
    if (!isNaN(da) && !isNaN(db)) return da - db
    return a.localeCompare(b)
  }

  if (f.op === 'between') {
    if (str.trim() === '') return false
    if (f.value && cmp(str, f.value) < 0) return false
    if (f.value2 && cmp(str, f.value2) > 0) return false
    return true
  }

  const target = f.value ?? ''
  switch (f.op) {
    case 'eq': return str.toLowerCase() === target.toLowerCase()
    case 'neq': return str.toLowerCase() !== target.toLowerCase()
    case 'gt': return cmp(str, target) > 0
    case 'lt': return cmp(str, target) < 0
    case 'gte': return cmp(str, target) >= 0
    case 'lte': return cmp(str, target) <= 0
    default: return true
  }
}

/** Human-readable one-liner for a condition, used by the toolbar chips. */
export function describeFilter(f: ColumnFilter, label?: string): string {
  const name = label || f.col
  switch (f.op) {
    case 'in': return `${name}: ${(f.values ?? []).join(', ')}`
    case 'between':
      if (f.value && f.value2) return `${name}: ${f.value} → ${f.value2}`
      return f.value ? `${name} ≥ ${f.value}` : `${name} ≤ ${f.value2}`
    case 'is_empty': return `${name} is empty`
    case 'is_not_empty': return `${name} is not empty`
    case 'eq': return `${name} = ${f.value}`
    case 'neq': return `${name} ≠ ${f.value}`
    case 'gt': return `${name} > ${f.value}`
    case 'lt': return `${name} < ${f.value}`
    case 'gte': return `${name} ≥ ${f.value}`
    case 'lte': return `${name} ≤ ${f.value}`
    default: return `${name}: "${f.value ?? ''}"`
  }
}
