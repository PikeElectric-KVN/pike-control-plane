import { useQueries } from '@tanstack/react-query'
import React, { useState, useMemo, useRef } from 'react'
import { Search, X, Filter, BarChart2 } from 'lucide-react'
import { lookupsApi } from '@/api/lookups'
import { formatDisplay, safeUrlHref } from '@/utils/formatters'
import { LookupDisplay } from '@/components/ui/LookupCell'
import { RelationDisplay } from '@/components/ui/RelationPickerCell'
import { useIsDarkMode, tintStyle } from '@/utils/statusColor'
import { ColumnFilterControl, matchesFilter } from '@/components/tables/ColumnFilterControl'
import type { ColumnFilter } from '@/types/savedView'
import { WidgetEmpty } from '@/components/dashboards/WidgetEmpty'
import type { ReportData } from '@/types'
import type { ReportColumnOverride, RowColorCoding } from '@/pages/reports/reportEditShared'
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, LabelList,
  LineChart, Line, PieChart, Pie, Cell, Legend,
} from 'recharts'

export const CHART_COLORS = ['#6C63FF', '#34D399', '#FBBF24', '#F87171', '#60A5FA', '#A78BFA', '#FB923C']

function resolveRowColor(row: Record<string, unknown>, coding?: RowColorCoding): string | null {
  if (!coding?.field) return null
  const v = String(row[coding.field] ?? '').trim()
  if (!v) return null
  return coding.colors[v] ?? null
}

/** Table cell/header density. `compact` is used by the dashboard report widget. */
export type TableDensity = 'normal' | 'compact'

// ── Search bar ────────────────────────────────────────────────────────────────

/**
 * Debounced full-text search input, shared by the standalone report page and the
 * dashboard report widget. Owns its own input text + debounce timer; commits the
 * trimmed term to the parent via `onSearch` (parents feed it to the data query).
 *
 * When `onToggleFilters` is provided, a column-filter toggle button is rendered to
 * the right of the input (matching ReportViewPage's toolbar). `density` sizes the
 * control so the compact widget variant stays tight.
 */
export function ReportSearchBar({ onSearch, showFilters, onToggleFilters, density = 'normal', placeholder, debounceMs = 350 }: {
  onSearch: (term: string) => void
  showFilters?: boolean
  onToggleFilters?: () => void
  density?: TableDensity
  placeholder?: string
  debounceMs?: number
}) {
  const [value, setValue] = useState('')
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const compact = density === 'compact'

  const commit = (val: string) => {
    setValue(val)
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => onSearch(val.trim()), debounceMs)
  }

  const clear = () => {
    if (debounceRef.current) clearTimeout(debounceRef.current)
    setValue('')
    onSearch('')
  }

  const inputH = compact ? 'h-7 text-xs' : 'h-8 text-xs'

  return (
    <div className="flex items-center gap-2">
      <div className="relative flex-1">
        <Search className={`absolute ${compact ? 'left-2.5 h-3 w-3' : 'left-3 h-3.5 w-3.5'} top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none`} />
        <input
          type="text"
          value={value}
          onChange={(e) => commit(e.target.value)}
          placeholder={placeholder ?? (compact ? 'Search…' : 'Search all columns…')}
          className={`w-full ${compact ? 'pl-7 pr-7' : 'pl-9 pr-8'} ${inputH} rounded-md border border-input bg-surface text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary`}
        />
        {value && (
          <button
            onClick={clear}
            className={`absolute ${compact ? 'right-2' : 'right-2.5'} top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground transition-colors`}
          >
            <X className={compact ? 'h-3 w-3' : 'h-3.5 w-3.5'} />
          </button>
        )}
      </div>
      {onToggleFilters && (
        <button
          type="button"
          onClick={onToggleFilters}
          title="Toggle column filters"
          className={`flex items-center gap-1.5 ${inputH} px-2.5 rounded-md border transition-colors ${
            showFilters
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border bg-surface text-muted-foreground hover:text-foreground'
          }`}
        >
          <Filter className="h-3.5 w-3.5" />
          Filter
        </button>
      )}
    </div>
  )
}

// ── Table report ─────────────────────────────────────────────────────────────

export function TableReport({ data, visibleColumns, columnOverrides, rowColorCoding, fieldByName, orgId, relatedTableByColName, onOpenForm, showFilters, density = 'normal', minRows }: {
  data: ReportData
  visibleColumns?: string[]
  columnOverrides?: Record<string, ReportColumnOverride>
  rowColorCoding?: RowColorCoding
  fieldByName?: Record<string, { linked_form_id: string | null; field_type?: string; related_table_id?: string | null }>
  orgId?: string
  relatedTableByColName?: Record<string, string>
  onOpenForm?: (formId: string, recordId: string) => void
  showFilters: boolean
  density?: TableDensity
  minRows?: number
}) {
  const [colFilters, setColFilters] = useState<ColumnFilter[]>([])
  const [colWidths, setColWidths] = useState<Record<string, number>>({})
  const isDark = useIsDarkMode()

  // Density-driven padding/font classes. `normal` preserves the standalone
  // report page's spacing; `compact` tightens it for the dashboard widget.
  const compact = density === 'compact'
  const headCls = compact ? 'px-3 py-2 text-[11px]' : 'px-4 py-2.5 text-xs'
  const filterCls = compact ? 'px-3 py-1' : 'px-4 py-1.5'
  const cellCls = compact ? 'px-3 py-2' : 'px-4 py-2.5'

  /** Set (or clear, with `null`) the single condition for one column. */
  const setColFilter = (col: string, next: ColumnFilter | null) =>
    setColFilters((prev) => {
      const rest = prev.filter((f) => f.col !== col)
      return next ? [...rest, next] : rest
    })

  // Resolve all lookup IDs referenced in column_overrides so we can enrich mapped columns.
  const lookupIds = useMemo(() => {
    const ids = new Set<string>()
    for (const ov of Object.values(columnOverrides ?? {})) {
      if (ov.field_type_override === 'lookup' && ov.lookup_id) ids.add(ov.lookup_id)
    }
    return Array.from(ids)
  }, [columnOverrides])

  const lookupResults = useQueries({
    queries: lookupIds.map((id) => ({
      queryKey: ['lookup-options', id],
      queryFn: () => lookupsApi.resolve(id),
      staleTime: 60_000,
    })),
  })

  const resolvedLookups = useMemo(() => {
    const m: Record<string, ReturnType<typeof lookupsApi.resolve> extends Promise<infer T> ? T : never> = {} as never
    lookupIds.forEach((id, i) => { (m as Record<string, unknown[]>)[id] = lookupResults[i].data ?? [] })
    return m as Record<string, Array<{ value: unknown; label: string; extras?: Record<string, unknown> }>>
  }, [lookupIds, lookupResults])

  // Build targetCol → { lookupCol, source, lookupId } for map-enriched display.
  const lookupFillTargets = useMemo(() => {
    const m = new Map<string, { lookupCol: string; source: string; lookupId: string }>()
    for (const [colName, ov] of Object.entries(columnOverrides ?? {})) {
      if (ov.field_type_override !== 'lookup' || !ov.lookup_id || !ov.lookup_field_map?.length) continue
      for (const { source, target, hidden } of ov.lookup_field_map) {
        if (!source || !target || hidden || target === colName) continue
        m.set(target, { lookupCol: colName, source, lookupId: ov.lookup_id })
      }
    }
    return m
  }, [columnOverrides])

  const widthFor = (col: string): number | undefined =>
    colWidths[col] ?? (columnOverrides?.[col]?.width as number | undefined)

  const startResize = (e: React.MouseEvent, col: string) => {
    e.preventDefault()
    e.stopPropagation()
    const startX = e.clientX
    const startW = colWidths[col] ?? (columnOverrides?.[col]?.width as number | undefined) ?? (e.currentTarget.parentElement?.getBoundingClientRect().width ?? 180)
    const onMove = (mv: MouseEvent) => {
      const next = Math.min(800, Math.max(60, Math.round(startW + (mv.clientX - startX))))
      setColWidths((prev) => ({ ...prev, [col]: next }))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  // Column overrides (set in the report builder) take precedence: drop hidden
  // columns and order by sort_order. Falls back to the legacy visibleColumns
  // list for reports that have never been opened in the new builder.
  const hasOverrides = !!columnOverrides && Object.keys(columnOverrides).length > 0
  const columns = hasOverrides
    ? data.columns
        .filter((c) => !columnOverrides![c]?.hidden)
        .sort((a, b) => {
          const ao = columnOverrides![a]?.sort_order
          const bo = columnOverrides![b]?.sort_order
          if (ao !== undefined && bo !== undefined) return ao - bo
          if (ao !== undefined) return -1
          if (bo !== undefined) return 1
          return 0
        })
    : visibleColumns?.length
      ? data.columns.filter((c) => visibleColumns.includes(c))
      : data.columns

  /** Distinct values across the whole result set — a report holds every row
   *  in memory, so its checklists can offer the complete set. */
  const distinctValuesFor = (col: string): string[] => {
    const seen = new Set<string>()
    for (const row of data.rows) {
      const raw = row[col]
      if (raw == null || raw === '') continue
      for (const part of String(raw).split(',')) {
        const v = part.trim()
        if (v) seen.add(v)
      }
      if (seen.size > 200) break  // a free-text column is not a checklist
    }
    return Array.from(seen).sort()
  }

  const activeFilters = colFilters

  const filteredRows = data.rows.filter((row) =>
    activeFilters.every((f) => matchesFilter(row, f)),
  )

  if (data.rows.length === 0 && minRows == null) {
    return <p className="text-sm text-muted-foreground text-center py-12">No records found.</p>
  }

  return (
    <div className="flex flex-col h-full gap-0">
      {activeFilters.length > 0 && (
        <div className="flex items-center gap-2 mb-2 shrink-0">
          <span className="text-xs text-muted-foreground">
            {filteredRows.length} of {data.rows.length} rows
          </span>
          <button
            onClick={() => setColFilters([])}
            className="text-xs text-primary hover:text-primary/80 transition-colors"
          >
            Clear column filters
          </button>
        </div>
      )}
      <div className="relative flex-1 min-h-0">
      <div className="overflow-auto rounded-lg border border-border h-full bg-card">
        <table className="w-full text-sm border-collapse min-w-max">
          <thead className="sticky top-0 z-10">
            <tr className="border-b border-border bg-surface">
              {columns.map((col) => {
                const w = widthFor(col)
                const label = columnOverrides?.[col]?.display_label || col
                return (
                  <th
                    key={col}
                    style={w ? { width: w, minWidth: w, maxWidth: w } : undefined}
                    className={`relative text-left font-semibold text-muted-foreground ${headCls} whitespace-nowrap select-none group/col`}
                  >
                    {label}
                    <div
                      onMouseDown={(e) => startResize(e, col)}
                      onDoubleClick={(e) => { e.stopPropagation(); setColWidths((prev) => { const next = { ...prev }; delete next[col]; return next }) }}
                      className="absolute top-0 right-0 h-full w-1.5 cursor-col-resize opacity-0 group-hover/col:opacity-100 hover:!opacity-100 transition-opacity bg-primary/40 hover:bg-primary/80"
                      title="Drag to resize · double-click to reset"
                    />
                  </th>
                )
              })}
            </tr>
            {showFilters && (
              <tr className="border-b border-border bg-surface/80">
                {columns.map((col) => {
                  const w = widthFor(col)
                  const ov = columnOverrides?.[col]
                  const effType = ov?.field_type_override || fieldByName?.[col]?.field_type || ''
                  const lookupId = ov?.lookup_id ?? null
                  return (
                    <th key={col} style={w ? { width: w, minWidth: w, maxWidth: w } : undefined} className={filterCls}>
                      <ColumnFilterControl
                        column={col}
                        fieldType={effType}
                        label={ov?.display_label || col}
                        lookupId={lookupId}
                        distinctValues={lookupId ? undefined : distinctValuesFor(col)}
                        value={colFilters.find((f) => f.col === col) ?? null}
                        onChange={(next) => setColFilter(col, next)}
                      />
                    </th>
                  )
                })}
              </tr>
            )}
          </thead>
          <tbody>
            {filteredRows.length === 0 ? (
              <>
              {Array.from({ length: Math.max(minRows ?? 0, 1) }).map((_, i) => (
                <tr key={`empty-filler-${i}`} className={`border-b border-border/50 ${i % 2 === 0 ? 'bg-surface' : 'bg-background'}`} aria-hidden>
                  {columns.map((col) => (
                    <td key={col} className={`${cellCls} text-xs`}>&nbsp;</td>
                  ))}
                </tr>
              ))}
              </>
            ) : (
              <>
              {filteredRows.map((row, i) => {
                const rawColor = resolveRowColor(row, rowColorCoding)
                return (
                  <tr
                    key={i}
                    className={`border-b border-border/50 ${i % 2 === 0 ? 'bg-surface' : 'bg-background'}`}
                    style={rawColor ? tintStyle(rawColor, isDark) : undefined}
                  >
                    {columns.map((col) => {
                      const ov = columnOverrides?.[col]
                      const linkedFormId = fieldByName?.[col]?.linked_form_id
                      const recordId = String(row['id'] ?? '')
                      const w = widthFor(col)
                      const effType = ov?.field_type_override || fieldByName?.[col]?.field_type || ''
                      const rawVal = row[col]

                      // Map-enrichment: if this col is a lookup map target, derive its display value
                      const fillTarget = lookupFillTargets.get(col)
                      const derivedVal = fillTarget ? (() => {
                        const storedLookupVal = row[fillTarget.lookupCol]
                        const opts = resolvedLookups[fillTarget.lookupId] ?? []
                        const opt = opts.find((o) => String(o.value) === String(storedLookupVal ?? ''))
                        if (!opt) return null
                        if (fillTarget.source === 'value') return String(opt.value)
                        if (fillTarget.source === 'label') return opt.label
                        return opt.extras?.[fillTarget.source] != null ? String(opt.extras[fillTarget.source]) : null
                      })() : null

                      // Lookup primary cell
                      if (effType === 'lookup' && ov?.lookup_id && rawVal != null && rawVal !== '') {
                        return (
                          <td key={col} style={w ? { width: w, minWidth: w, maxWidth: w } : undefined} className={`${cellCls} text-foreground text-xs max-w-[220px] truncate`}>
                            <LookupDisplay value={rawVal} lookupId={ov.lookup_id} />
                          </td>
                        )
                      }

                      // Relation primary cell
                      const relTableId = ov?.relation_table_id
                        ?? fieldByName?.[col]?.related_table_id
                        ?? relatedTableByColName?.[col]
                      if (effType === 'relation' && relTableId && orgId && rawVal != null && rawVal !== '') {
                        return (
                          <td key={col} style={w ? { width: w, minWidth: w, maxWidth: w } : undefined} className={`${cellCls} text-foreground text-xs max-w-[220px] truncate`}>
                            <RelationDisplay orgId={orgId} relatedTableId={relTableId} recordId={String(rawVal)} displayField={ov?.relation_display_field} />
                          </td>
                        )
                      }

                      // Derived map value (lookup fill target)
                      if (derivedVal != null) {
                        return (
                          <td key={col} style={w ? { width: w, minWidth: w, maxWidth: w } : undefined} className={`${cellCls} text-foreground text-xs max-w-[220px] truncate`}>
                            {derivedVal}
                          </td>
                        )
                      }

                      const cellVal = rawVal != null && rawVal !== ''
                        ? (formatDisplay(rawVal, effType) || String(rawVal))
                        : '—'
                      const isLinkType = (effType === 'url' || effType === 'email') && rawVal != null && rawVal !== ''
                      // Only allow safe schemes to prevent javascript:/data: XSS via user-supplied url values.
                      const safeHref = isLinkType
                        ? (effType === 'email' ? `mailto:${String(rawVal)}` : safeUrlHref(rawVal))
                        : null
                      return (
                        <td key={col} style={w ? { width: w, minWidth: w, maxWidth: w } : undefined} className={`${cellCls} text-foreground text-xs max-w-[220px] truncate`}>
                          {linkedFormId && recordId && onOpenForm ? (
                            <button
                              type="button"
                              onClick={(e) => { e.stopPropagation(); onOpenForm(linkedFormId, recordId) }}
                              className="text-accent hover:underline text-left w-full truncate"
                            >
                              {rawVal != null ? cellVal : <span className="italic text-muted-foreground">Open form…</span>}
                            </button>
                          ) : safeHref ? (
                            <a
                              href={safeHref}
                              target="_blank"
                              rel="noreferrer"
                              onClick={(e) => e.stopPropagation()}
                              className="text-accent hover:underline"
                            >
                              {cellVal}
                            </a>
                          ) : cellVal}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
              {/* Filler rows keep the table a stable height when search/filter
                  reduces the result count (dashboard widget passes minRows). */}
              {minRows != null && filteredRows.length < minRows &&
                Array.from({ length: minRows - filteredRows.length }).map((_, i) => (
                  <tr key={`filler-${i}`} className={`border-b border-border/50 ${(filteredRows.length + i) % 2 === 0 ? 'bg-surface' : 'bg-background'}`} aria-hidden>
                    {columns.map((col) => (
                      <td key={col} className={`${cellCls} text-xs`}>&nbsp;</td>
                    ))}
                  </tr>
                ))}
              </>
            )}
          </tbody>
        </table>
      </div>
      {filteredRows.length === 0 && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
          <span className="rounded-md bg-card/90 px-3 py-1.5 text-xs text-muted-foreground shadow-sm border border-border">
            No matching rows.
          </span>
        </div>
      )}
      </div>
    </div>
  )
}

// ── Summary report ────────────────────────────────────────────────────────────

export function SummaryReport({ data, groupByCol }: { data: ReportData; groupByCol: string }) {
  const grouped: Record<string, number> = {}
  for (const row of data.rows) {
    const key = row[groupByCol] != null ? String(row[groupByCol]) : '(blank)'
    grouped[key] = (grouped[key] ?? 0) + 1
  }
  const rows = Object.entries(grouped).sort((a, b) => b[1] - a[1])

  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground text-center py-12">No data to summarize.</p>
  }

  const total = rows.reduce((s, [, v]) => s + v, 0)

  return (
    <div className="overflow-auto rounded-lg border border-border h-full bg-card">
      <table className="w-full text-sm border-collapse">
        <thead className="sticky top-0 z-10">
          <tr className="border-b border-border bg-surface">
            <th className="text-left text-xs font-semibold text-muted-foreground px-4 py-2.5">{groupByCol}</th>
            <th className="text-right text-xs font-semibold text-muted-foreground px-4 py-2.5">Count</th>
            <th className="text-right text-xs font-semibold text-muted-foreground px-4 py-2.5">%</th>
          </tr>
        </thead>
        <tbody>
          {/* Numeric columns use `tabular-nums`, not `font-mono`. Both align
              digits into columns, but monospace swaps in a different typeface
              mid-table; tabular figures keep Inter and just fix the advance
              width. Matches the `.num` rule in customPageBaseCss.ts so these
              tables and AI-built ones read identically. */}
          {rows.map(([key, count], i) => (
            <tr key={key} className={`border-b border-border/50 ${i % 2 === 0 ? 'bg-surface' : 'bg-background'}`}>
              <td className="px-4 py-2.5 text-foreground text-xs">{key}</td>
              <td className="px-4 py-2.5 text-foreground text-xs text-right tabular-nums">{count}</td>
              <td className="px-4 py-2.5 text-muted-foreground text-xs text-right tabular-nums">
                {((count / total) * 100).toFixed(1)}%
              </td>
            </tr>
          ))}
          <tr className="border-t-2 border-border bg-surface font-semibold">
            <td className="px-4 py-2.5 text-xs text-foreground">Total</td>
            <td className="px-4 py-2.5 text-xs text-foreground text-right tabular-nums">{total}</td>
            <td className="px-4 py-2.5 text-xs text-muted-foreground text-right tabular-nums">100%</td>
          </tr>
        </tbody>
      </table>
    </div>
  )
}

// ── Chart report ──────────────────────────────────────────────────────────────

/** Recharts writes `tick.fill` as an SVG attribute, which does not resolve
 *  `var()` — `currentColor` does, so the ResponsiveContainer below carries
 *  `text-muted-foreground` and the ticks inherit it. Replaces a hardcoded grey
 *  that only suited the dark themes. */
const REPORT_TICK_STYLE = { fontSize: 11, fill: 'currentColor' }
/** Inline `style` properties DO resolve `var()`, so the tooltip can use tokens
 *  directly instead of the dark-only palette it had. */
const REPORT_TOOLTIP_STYLE = {
  background: 'hsl(var(--popover))',
  color: 'hsl(var(--popover-foreground))',
  border: '1px solid hsl(var(--border))',
  borderRadius: 6,
  boxShadow: 'var(--shadow-md)',
}

export function ChartReport({ data, groupByCol, chartType, compact = false }: {
  data: ReportData
  groupByCol: string
  chartType: 'bar' | 'line' | 'pie'
  compact?: boolean
}) {
  const grouped: Record<string, number> = {}
  for (const row of data.rows) {
    const key = row[groupByCol] != null ? String(row[groupByCol]) : '(blank)'
    grouped[key] = (grouped[key] ?? 0) + 1
  }
  const chartData = Object.entries(grouped)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 20)
    .map(([name, value]) => ({ name, value }))

  if (chartData.length === 0) {
    return <WidgetEmpty icon={BarChart2} message="Nothing to chart yet" hint="Records in the source report appear here as soon as there are some." />
  }

  // Widget instances render shorter so they fit inside a dashboard card.
  const height = compact ? 200 : 320

  if (chartType === 'pie') {
    return (
      <ResponsiveContainer width="100%" height={height} className="text-muted-foreground">
        <PieChart>
          <Pie data={chartData} dataKey="value" nameKey="name" cx="50%" cy="50%" outerRadius={compact ? 80 : 120} label={(props: { name?: string; percent?: number }) => `${props.name ?? ''} ${((props.percent ?? 0) * 100).toFixed(0)}%`}>
            {chartData.map((_, i) => <Cell key={i} fill={CHART_COLORS[i % CHART_COLORS.length]} />)}
          </Pie>
          <Tooltip contentStyle={REPORT_TOOLTIP_STYLE} />
          <Legend />
        </PieChart>
      </ResponsiveContainer>
    )
  }

  if (chartType === 'line') {
    return (
      <ResponsiveContainer width="100%" height={height} className="text-muted-foreground">
        <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
          <XAxis dataKey="name" tick={REPORT_TICK_STYLE} />
          <YAxis tick={REPORT_TICK_STYLE} />
          <Tooltip contentStyle={REPORT_TOOLTIP_STYLE} />
          <Line type="monotone" dataKey="value" stroke="#6C63FF" strokeWidth={2} dot={{ fill: '#6C63FF' }} />
        </LineChart>
      </ResponsiveContainer>
    )
  }

  return (
    <ResponsiveContainer width="100%" height={height} className="text-muted-foreground">
      <BarChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
        <XAxis dataKey="name" tick={REPORT_TICK_STYLE} />
        <YAxis tick={REPORT_TICK_STYLE} />
        <Tooltip contentStyle={REPORT_TOOLTIP_STYLE} />
        {/* One bar per category, coloured per category — a single-series
            breakdown filled entirely in the brand colour reads as flat. */}
        <Bar dataKey="value" radius={[3, 3, 0, 0]}>
          {chartData.map((_, i) => <Cell key={i} fill={CHART_COLORS[i % CHART_COLORS.length]} />)}
          {chartData.length <= 8 && <LabelList dataKey="value" position="top" style={{ fontSize: 9, fill: 'currentColor' }} />}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  )
}
