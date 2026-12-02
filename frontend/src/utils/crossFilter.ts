/** Chart cross-filtering: turning a clicked chart slice into the same
 *  `ColumnFilter[]` vocabulary the records endpoint already speaks, evaluating
 *  those conditions client-side for widgets that hold their rows in memory, and
 *  carrying them across a navigation in the URL.
 *
 *  Row matching and chip text are delegated to ColumnFilterControl's
 *  `matchesFilter` / `describeFilter`, which the grid filter row and report
 *  tables already use — one set of semantics, mirroring the backend's
 *  `_build_filter_conditions`.
 */
import type { ColumnFilter } from '@/types/savedView'
import type { ChartConfig } from '@/types/report'
import type { Table } from '@/types/table'
import { humanizeColumnName, resolveColumnLabel } from '@/utils/cellDisplay'
import { describeFilter, matchesFilter } from '@/components/tables/ColumnFilterControl'

/** The label `processChartData` (ChartBuilderPage) gives a null/empty x value. */
export const BLANK_SLICE = '(blank)'

/** One condition for a clicked category/series value. `(blank)` is the chart's
 *  stand-in for null-or-empty, so it maps to `is_empty` rather than an `eq`
 *  against the literal text. */
function conditionFor(col: string, value: string): ColumnFilter {
  return value === BLANK_SLICE
    ? { col, op: 'is_empty' }
    : { col, op: 'eq', value }
}

/** What a click on the chart identified: an x category, a grouped series, or
 *  both (a segment of a stacked/grouped bar). */
export interface ChartSlice {
  name?: string | null
  series?: string | null
}

/** Conditions describing the clicked slice: the x category when one was hit,
 *  plus the series when a grouped chart reports which segment it was. A legend
 *  click carries only the series, so it filters on `group_field` alone. */
export function sliceToFilters(
  cfg: Pick<ChartConfig, 'x_field' | 'group_field'>,
  slice: ChartSlice,
): ColumnFilter[] {
  const out: ColumnFilter[] = []
  if (cfg.x_field && slice.name != null && slice.name !== '') {
    out.push(conditionFor(cfg.x_field, slice.name))
  }
  if (cfg.group_field && slice.series != null && slice.series !== '') {
    out.push(conditionFor(cfg.group_field, slice.series))
  }
  return out
}

// ── Combining slices within one chart ────────────────────────────────────────

/** The values a condition selects, as a list. `in` carries several, everything
 *  else carries one. `is_empty` has none — it's handled separately below. */
function valuesOf(f: ColumnFilter): string[] {
  if (f.op === 'in') return f.values ?? []
  return f.value != null ? [f.value] : []
}

/** Rebuild a condition from a value list: one value is an `eq`, several are an
 *  `in`, none means the column is no longer filtered. */
function fromValues(col: string, values: string[]): ColumnFilter | null {
  if (values.length === 0) return null
  if (values.length === 1) return { col, op: 'eq', value: values[0] }
  return { col, op: 'in', values }
}

/** Fold one column condition into another, as a second click on the same chart.
 *
 *  Selecting a value that's already selected removes it, so ctrl-clicking is a
 *  true toggle. `(blank)` is exclusive: it means "no value at all", which can't
 *  be ORed with an `in` list in the operator vocabulary the API accepts, so
 *  picking it replaces the column's other values and vice versa. */
function mergeCondition(prev: ColumnFilter, next: ColumnFilter): ColumnFilter | null {
  if (next.op === 'is_empty') return prev.op === 'is_empty' ? null : next
  if (prev.op === 'is_empty') return next
  const have = valuesOf(prev)
  const add = valuesOf(next)
  const merged = add.reduce(
    (acc, v) => (acc.includes(v) ? acc.filter((x) => x !== v) : [...acc, v]),
    have,
  )
  return fromValues(prev.col, merged)
}

/** The conditions a chart publishes after a click.
 *
 *  A plain click replaces whatever that chart had selected. An additive click
 *  (ctrl/cmd/shift) folds the new slice into the existing selection per column,
 *  so several slices of one chart read as `Status in (Blocked, On hold)`.
 *  Returns `[]` when the additive click emptied the selection. */
export function mergeSelectionFilters(
  prev: ColumnFilter[] | undefined,
  next: ColumnFilter[],
  additive: boolean,
): ColumnFilter[] {
  if (!additive || !prev?.length) return next
  const out = prev.map((p) => {
    const hit = next.find((n) => n.col === p.col)
    return hit ? mergeCondition(p, hit) : p
  }).filter((f): f is ColumnFilter => f !== null)
  // Columns the chart hadn't filtered yet (clicking a series on a grouped chart
  // after picking a category) join the selection as they are.
  for (const n of next) {
    if (!prev.some((p) => p.col === n.col)) out.push(n)
  }
  return out
}

// ── Client-side evaluation ───────────────────────────────────────────────────

/** AND every condition, using the SAME row matcher the grid's filter row and
 *  the report table already use — so a client-filtered chart and a
 *  server-filtered count agree. An empty list returns the rows untouched
 *  (same array reference), leaving unfiltered widgets exactly as they were. */
export function applyColumnFilters<T extends Record<string, unknown>>(
  rows: T[],
  filters: ColumnFilter[] | undefined,
): T[] {
  if (!filters || filters.length === 0) return rows
  return rows.filter((r) => filters.every((f) => matchesFilter(r, f)))
}

// ── URL transport ────────────────────────────────────────────────────────────

/** Search-param name carrying the conditions across a drill-down navigation.
 *  Same JSON shape the API's `filters` param takes. */
export const FILTER_PARAM = 'filters'
/** Which table the conditions belong to — a page target needs it to decide
 *  which of its widgets the incoming filter applies to. */
export const FILTER_TABLE_PARAM = 'filter_table'

export function encodeFilterParam(filters: ColumnFilter[]): string {
  return encodeURIComponent(JSON.stringify(filters))
}

/** Total by design: a hand-edited or truncated URL yields no filter rather
 *  than a thrown render. */
export function decodeFilterParam(raw: string | null | undefined): ColumnFilter[] {
  if (!raw) return []
  try {
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (f): f is ColumnFilter =>
        !!f && typeof f === 'object' && typeof f.col === 'string' && typeof f.op === 'string',
    )
  } catch {
    return []
  }
}

// ── Labels ───────────────────────────────────────────────────────────────────

function fieldLabel(col: string, table?: Table | null): string {
  const f = table?.fields?.find((x) => x.name === col)
  return f ? resolveColumnLabel(f) : humanizeColumnName(col)
}

/** Chip text for a selection, e.g. `Status = Blocked · Crew = North`. Reuses the
 *  toolbar's own condition formatter so chips read identically everywhere. */
export function describeFilters(filters: ColumnFilter[], table?: Table | null): string {
  return filters.map((f) => describeFilter(f, fieldLabel(f.col, table))).join(' · ')
}

/** Which slice labels of `col` a selection currently highlights — the inverse of
 *  `conditionFor`, so an `is_empty` condition lights up the `(blank)` slice. */
export function selectedSliceNames(filters: ColumnFilter[], col: string | undefined): string[] {
  if (!col) return []
  const f = filters.find((x) => x.col === col)
  if (!f) return []
  if (f.op === 'is_empty') return [BLANK_SLICE]
  return valuesOf(f)
}

/** Stable identity for "is this the same selection?" — powers click-again-to-clear. */
export function filtersKey(filters: ColumnFilter[]): string {
  return JSON.stringify(filters)
}
