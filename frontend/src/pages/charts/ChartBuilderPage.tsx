import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useMemo } from 'react'
import {
  ArrowLeft, Save, BarChart2, TrendingUp, Activity, Circle,
  AlignLeft, PieChart as PieChartIcon, Filter, Gauge as GaugeIcon,
} from 'lucide-react'
import {
  BarChart, Bar, XAxis, YAxis, Tooltip, ResponsiveContainer, CartesianGrid, LabelList,
  LineChart, Line,
  AreaChart, Area,
  PieChart, Pie, Cell,
  RadarChart, Radar, PolarGrid, PolarAngleAxis, PolarRadiusAxis,
  RadialBarChart, RadialBar,
} from 'recharts'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { viewsApi } from '@/api/views'
import { GlobalFilterPanel, useScopeChain, useGlobalFilteredRows } from '@/components/ui/GlobalFilterPanel'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'
import { WidgetEmpty } from '@/components/dashboards/WidgetEmpty'
import type { ChartConfig } from '@/types'

export type { ChartConfig }

// ── Palettes ──────────────────────────────────────────────────────────────────

const PALETTES: Record<string, string[]> = {
  default: ['#6C63FF', '#34D399', '#FBBF24', '#F87171', '#60A5FA', '#A78BFA', '#FB923C'],
  cool:    ['#60A5FA', '#34D399', '#A78BFA', '#0EA5E9', '#14B8A6', '#6C63FF', '#8B5CF6'],
  warm:    ['#F87171', '#FBBF24', '#FB923C', '#F472B6', '#EF4444', '#F59E0B', '#EC4899'],
  mono:    ['#94A3B8', '#64748B', '#475569', '#334155', '#CBD5E1', '#E2E8F0', '#1E293B'],
}

// Recharts writes `fill` straight onto the <text>, so it can't take a Tailwind
// class. `currentColor` lets it inherit instead — the chart wrapper below sets
// `text-muted-foreground`, so ticks and data labels follow the active theme
// rather than the dark-only grey they used to be pinned to.
const TICK_STYLE = { fontSize: 10, fill: 'currentColor' }
const LABEL_STYLE = { fontSize: 9, fill: 'currentColor' }
/** Wrapper class for every chart: supplies the `currentColor` the axis ticks,
 *  data labels and grid lines inherit. */
const CHART_TEXT = 'text-muted-foreground'
/** Grid lines are a hairline in the theme's border colour — never the dashed
 *  dark-navy that used to be hardcoded, which read as graph paper on a light
 *  theme. `className` is the only themable route: `stroke` is an SVG attribute
 *  and does not resolve `var()` reliably. */
const GRID_CLASS = 'stroke-border'
/** Tooltip chrome from the popover tokens. Inline `style` properties DO resolve
 *  `var()`, so this tracks all 12 themes instead of the two hardcoded palettes
 *  (one dark, one light) it used to pick between. */
const TOOLTIP_STYLE = {
  background: 'hsl(var(--popover))',
  color: 'hsl(var(--popover-foreground))',
  border: '1px solid hsl(var(--border))',
  borderRadius: 6,
  fontSize: 11,
  boxShadow: 'var(--shadow-md)',
}
/** The hover band behind the focused category. */
const TOOLTIP_CURSOR = { fill: 'hsl(var(--muted) / 0.45)' }

// ── Value formatting ──────────────────────────────────────────────────────────

/** Axis ticks and value labels read as money / percentages / short magnitudes
 *  rather than raw digits. Same vocabulary as a `count` widget's `stat_format`,
 *  so "pipeline value" reads `$1.3M` on the KPI tile and on the chart. */
export type ChartValueFormat = 'number' | 'compact' | 'currency' | 'percent'

function valueFormatter(format: ChartValueFormat | undefined, currency?: string) {
  const fmt = format ?? 'compact'
  return (raw: unknown): string => {
    const n = typeof raw === 'number' ? raw : Number(raw)
    if (!Number.isFinite(n)) return String(raw ?? '')
    switch (fmt) {
      case 'currency':
        return new Intl.NumberFormat(undefined, {
          style: 'currency', currency: currency || 'USD',
          notation: Math.abs(n) >= 10_000 ? 'compact' : 'standard',
          maximumFractionDigits: Math.abs(n) >= 10_000 ? 1 : 0,
        }).format(n)
      case 'percent':
        return `${new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }).format(n)}%`
      case 'number':
        return new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(n)
      case 'compact':
      default:
        // Only abbreviate once it buys something — 1240 stays 1,240, 1.2M wins.
        return Math.abs(n) >= 10_000
          ? new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
          : new Intl.NumberFormat(undefined, { maximumFractionDigits: 2 }).format(n)
    }
  }
}

// ── Data processing ───────────────────────────────────────────────────────────

function aggregate(rows: Record<string, unknown>[], field: string, agg: string): number {
  if (agg === 'count') return rows.length
  const vals = rows.map((r) => Number(r[field])).filter((v) => !isNaN(v))
  if (vals.length === 0) return 0
  switch (agg) {
    case 'sum': return vals.reduce((a, b) => a + b, 0)
    case 'avg': return Math.round((vals.reduce((a, b) => a + b, 0) / vals.length) * 100) / 100
    case 'min': return Math.min(...vals)
    case 'max': return Math.max(...vals)
    default: return rows.length
  }
}

/** Roll a chart's already-aggregated categories up into the one number a gauge
 *  shows, using the same aggregation the categories were built with.
 *
 *  Exact for count / sum / min / max. For `avg` it is the unweighted mean of
 *  the per-category means, which differs from the mean over all rows when the
 *  categories are different sizes — a gauge is normally pointed at a single
 *  category anyway, where the two agree. */
function rollUp(values: number[], agg: string): number {
  if (values.length === 0) return 0
  switch (agg) {
    case 'avg': return values.reduce((a, b) => a + b, 0) / values.length
    case 'min': return Math.min(...values)
    case 'max': return Math.max(...values)
    default: return values.reduce((a, b) => a + b, 0)
  }
}

function processChartData(
  records: Record<string, unknown>[],
  config: ChartConfig,
): { data: Record<string, unknown>[]; series: string[] } {
  if (!config.x_field) return { data: [], series: [] }

  const maxItems = config.max_items ?? 20

  // Group by x_field
  const xGroups = new Map<string, Record<string, unknown>[]>()
  for (const r of records) {
    const key = r[config.x_field] != null && r[config.x_field] !== '' ? String(r[config.x_field]) : '(blank)'
    if (!xGroups.has(key)) xGroups.set(key, [])
    xGroups.get(key)!.push(r)
  }

  // For pie/donut/radar/funnel/gauge, ignore group_field (single series only)
  const useGroupField = config.group_field &&
    !['pie', 'donut', 'radar', 'funnel', 'gauge'].includes(config.chart_type)

  let data: Record<string, unknown>[]
  let series: string[]

  if (useGroupField) {
    // Multi-series: each entry has keys per group_field value
    const seriesSet = new Set<string>()
    const result: Record<string, unknown>[] = []

    for (const [xKey, xRows] of xGroups) {
      const item: Record<string, unknown> = { name: xKey }
      const byGroup = new Map<string, Record<string, unknown>[]>()
      for (const r of xRows) {
        const gKey = r[config.group_field!] != null ? String(r[config.group_field!]) : '(blank)'
        if (!byGroup.has(gKey)) byGroup.set(gKey, [])
        byGroup.get(gKey)!.push(r)
        seriesSet.add(gKey)
      }
      for (const [gKey, gRows] of byGroup) {
        item[gKey] = aggregate(gRows, config.y_field, config.y_aggregation)
      }
      result.push(item)
    }
    data = result
    series = [...seriesSet]
  } else {
    data = [...xGroups.entries()].map(([name, rows]) => ({
      name,
      value: aggregate(rows, config.y_field, config.y_aggregation),
    }))
    series = ['value']
  }

  // Sort
  const sort = config.sort ?? 'value_desc'
  const primarySeries = series[0] ?? 'value'
  data.sort((a, b) => {
    if (sort === 'label_asc') return String(a.name).localeCompare(String(b.name))
    if (sort === 'label_desc') return String(b.name).localeCompare(String(a.name))
    const av = Number(a[primarySeries] ?? 0)
    const bv = Number(b[primarySeries] ?? 0)
    return sort === 'value_asc' ? av - bv : bv - av
  })

  return { data: data.slice(0, maxItems), series }
}

// ── External legend (renders below chart so it never clips the plot area) ─────

function ChartLegend({ labels, colors, onSelect, activeLabels }: {
  labels: string[]
  colors: string[]
  /** When supplied, entries become buttons that select that label. The event is
   *  forwarded so ctrl/cmd/shift-click can add to the selection. */
  onSelect?: (label: string, index: number, e: React.MouseEvent) => void
  /** Labels currently selected; the rest dim. Empty means nothing is selected. */
  activeLabels?: string[]
}) {
  if (labels.length === 0) return null
  return (
    <div className="flex flex-wrap justify-center gap-x-4 gap-y-1 mt-2 px-2">
      {labels.map((label, i) => {
        const dimmed = !!activeLabels?.length && !activeLabels.includes(label)
        const content = (
          <>
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ background: colors[i % colors.length] }} />
            {label}
          </>
        )
        return onSelect ? (
          <button
            key={label}
            type="button"
            onClick={(e) => onSelect(label, i, e)}
            className={cn(
              'flex items-center gap-1.5 text-[11px] text-muted-foreground hover:text-foreground transition-colors',
              dimmed && 'opacity-40',
            )}
          >
            {content}
          </button>
        ) : (
          <span key={label} className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
            {content}
          </span>
        )
      })}
    </div>
  )
}

/** Pull the category name out of whatever recharts hands a click handler —
 *  a Bar/Pie entry carries it either directly or under `payload`. */
function sliceNameFrom(entry: unknown): string | null {
  if (!entry || typeof entry !== 'object') return null
  const rec = entry as Record<string, unknown>
  const payload = rec.payload as Record<string, unknown> | undefined
  const name = payload?.name ?? rec.name
  return name == null || name === '' ? null : String(name)
}

/** Ctrl/cmd/shift-click means "add this slice to the selection" rather than
 *  replace it — the same modifier convention as multi-select in a file list. */
function isAdditive(e: unknown): boolean {
  if (!e || typeof e !== 'object') return false
  const m = e as { ctrlKey?: boolean; metaKey?: boolean; shiftKey?: boolean }
  return !!(m.ctrlKey || m.metaKey || m.shiftKey)
}

/** Category name for a click anywhere in a cartesian/polar plot area. */
function activeLabelFrom(state: unknown): string | null {
  if (!state || typeof state !== 'object') return null
  const s = state as {
    activeLabel?: unknown
    activePayload?: Array<{ payload?: Record<string, unknown> }>
  }
  const label = s.activeLabel ?? s.activePayload?.[0]?.payload?.name
  return label == null || label === '' ? null : String(label)
}

// ── ChartRenderer ─────────────────────────────────────────────────────────────

/** Module-scope so the default prop value keeps a stable identity. */
const EMPTY_SLICES: string[] = []

export function ChartRenderer({
  config,
  records,
  isPreview = false,
  fill = false,
  onSliceClick,
  activeSlices = EMPTY_SLICES,
}: {
  config: ChartConfig
  records: Record<string, unknown>[]
  isPreview?: boolean
  /** Grow to the height of the container instead of drawing at a fixed 240px.
   *  Set by the dashboard widget, whose card stretches to the tallest widget in
   *  its row — without this the card grows and the chart stays put, leaving a
   *  band of dead space under it. Every other host (the builder preview, a
   *  report) leaves it false and renders exactly as it always has. */
  fill?: boolean
  /** When supplied, slices/bars/legend entries become clickable and report what
   *  was hit: an x category, a grouped series, or both. Omitted (builder
   *  preview, any other host) → the chart renders exactly as it always has. */
  onSliceClick?: (slice: { name?: string | null; series?: string | null; additive?: boolean }) => void
  /** Categories currently selected on this chart — everything else dims. */
  activeSlices?: string[]
}) {
  const { data, series } = useMemo(
    () => processChartData(records, config),
    [records, config],
  )

  const colors = PALETTES[config.color_palette ?? 'default']
  const height = fill ? '100%' : isPreview ? 300 : 240
  /* In fill mode every branch becomes a flex column so the plot area can take
     the leftover height and the legend keeps its own. `flex-auto` rather than
     `flex-1`: the basis stays the content, so a card that is NOT being
     stretched still sizes to the chart exactly as before — a basis of 0 would
     collapse it to the title bar. */
  const shell = cn(CHART_TEXT, fill && 'flex flex-col flex-auto min-h-0')
  /* The plot area itself keeps a 240px floor, so `fill` can only ever make a
     chart taller than it is today, never shorter. */
  const plot = fill ? 'flex-1 min-h-[240px]' : undefined
  const showLegend = config.show_legend !== false
  // One series = one measure broken down by category, so the categories carry
  // the colour. Filling every bar with the first palette entry was what made
  // these charts read as flat. A grouped chart still colours BY SERIES, which
  // is the only thing its legend could mean.
  const singleSeries = series.length === 1
  const fmt = valueFormatter(
    config.value_format as ChartValueFormat | undefined,
    typeof config.value_currency === 'string' ? config.value_currency : undefined,
  )
  const tickFormatter = (v: unknown) => fmt(v)
  // Value labels pay for themselves on a short categorical chart and turn into
  // confetti on a long one, so they default on only while the bars are few.
  const showLabels = config.show_data_labels ?? (singleSeries && data.length <= 8)
  const xLabel = typeof config.x_label === 'string' ? config.x_label : undefined
  const yLabel = typeof config.y_label === 'string' ? config.y_label : undefined
  /** Axis title, when the author named one. Offset/angle keep it clear of the
   *  ticks; `currentColor` so it themes with the rest of the chart text. */
  const axisLabel = (text: string, axis: 'x' | 'y') => ({
    value: text,
    position: axis === 'x' ? ('insideBottom' as const) : ('insideLeft' as const),
    angle: axis === 'y' ? -90 : 0,
    offset: axis === 'x' ? -4 : 8,
    style: { fontSize: 10, fill: 'currentColor' },
  })
  // Opt-IN, not opt-out. These are mostly small dashboard widgets where a grid
  // is noise, and the old `!== false` default meant every chart the AI builder
  // created came out gridded. Charts that explicitly asked for one keep it.
  const showGrid = config.show_grid === true
  const smooth = config.smooth ? 'monotone' : 'linear'
  const stacked = config.stacked ? 'a' : undefined

  if (!config.x_field) {
    return (
      <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">
        Configure X-axis field to see a preview
      </div>
    )
  }

  if (data.length === 0) {
    // Sized to its content, not to a chart-shaped hole: an empty chart used to
    // reserve the same box a full one would, which is most of what made a
    // freshly generated page look like it had a bug.
    return <WidgetEmpty icon={BarChart2} message="Nothing to chart yet" hint="Records in the source table appear here as soon as there are some." />
  }

  // legend labels for series-based charts
  const seriesLabels = series.map((s) => s === 'value' ? (config.y_field === 'count' ? 'Count' : (config.y_field ?? s)) : s)

  // ── Click plumbing ───────────────────────────────────────────────────────
  // `value` is the synthetic single-series key, not a real group value, so it
  // never travels as a series. Cartesian charts read the category from the
  // chart-level click (works over lines/areas where there's no shape to hit);
  // bars carry their own handler so a grouped segment can also report its
  // series — the two never both fire, since only one is attached per type.
  const clickable = !!onSliceClick
  const seriesValue = (s: string) => (s === 'value' ? undefined : s)
  const clickCategory = (state: unknown, e?: unknown) => {
    const name = activeLabelFrom(state)
    if (name) onSliceClick?.({ name, additive: isAdditive(e) })
  }
  const clickBar = (s: string) => (entry: unknown, _i?: number, e?: unknown) => {
    const name = sliceNameFrom(entry)
    if (name) onSliceClick?.({ name, series: seriesValue(s), additive: isAdditive(e) })
  }
  const selected = activeSlices.length > 0
  const dimFor = (name: unknown) => (selected && !activeSlices.includes(String(name)) ? 0.25 : 1)
  const clickableCls = clickable ? 'cursor-pointer' : undefined
  /** One category as a single number. Funnel and gauge are single-measure
   *  shapes, so a grouped chart's series are added together rather than
   *  dropped — `value` is the synthetic key when there is only one. */
  const rowTotal = (d: Record<string, unknown>) =>
    series.reduce((sum, s) => {
      const n = Number(d[s])
      return sum + (Number.isFinite(n) ? n : 0)
    }, 0)

  // ── Pie / Donut ──────────────────────────────────────────────────────────
  if (config.chart_type === 'pie' || config.chart_type === 'donut') {
    const innerR = config.chart_type === 'donut' ? 60 : 0
    return (
      <div className={shell}>
        <ResponsiveContainer width="100%" height={height} className={plot}>
          <PieChart>
            <Pie
              data={data}
              dataKey="value"
              nameKey="name"
              cx="50%"
              cy="50%"
              outerRadius={100}
              innerRadius={innerR}
              label={config.show_data_labels ? (props: { name?: string; percent?: number }) => `${props.name ?? ''} ${((props.percent ?? 0) * 100).toFixed(0)}%` : undefined}
              labelLine={config.show_data_labels}
              onClick={clickable ? clickBar('value') : undefined}
              className={clickableCls}
            >
              {data.map((d, i) => (
                <Cell key={i} fill={colors[i % colors.length]} fillOpacity={dimFor(d.name)} />
              ))}
            </Pie>
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
          </PieChart>
        </ResponsiveContainer>
        {showLegend && (
          <ChartLegend
            labels={data.map((d) => String(d.name))}
            colors={colors}
            activeLabels={activeSlices}
            onSelect={clickable ? (label, _i, e) => onSliceClick?.({ name: label, additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Radar ──────────────────────────────────────────────────────────────
  if (config.chart_type === 'radar') {
    return (
      <div className={shell}>
        <ResponsiveContainer width="100%" height={height} className={plot}>
          <RadarChart data={data} onClick={clickable ? clickCategory : undefined} className={clickableCls}>
            <PolarGrid className={GRID_CLASS} />
            <PolarAngleAxis dataKey="name" tick={TICK_STYLE} />
            <PolarRadiusAxis tick={TICK_STYLE} />
            {series.map((s, i) => (
              <Radar
                key={s}
                name={seriesLabels[i]}
                dataKey={s}
                stroke={colors[i % colors.length]}
                fill={colors[i % colors.length]}
                fillOpacity={0.3}
              />
            ))}
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
          </RadarChart>
        </ResponsiveContainer>
        {showLegend && series.length > 1 && (
          <ChartLegend
            labels={seriesLabels}
            colors={colors}
            onSelect={clickable ? (_label, i, e) => onSliceClick?.({ series: seriesValue(series[i]), additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Horizontal Bar ─────────────────────────────────────────────────────
  if (config.chart_type === 'bar_horizontal') {
    return (
      <div className={shell}>
        <ResponsiveContainer width="100%" height={height} className={plot}>
          <BarChart layout="vertical" data={data} margin={{ top: 8, right: 32, left: 8, bottom: xLabel ? 20 : 8 }}>
            {showGrid && <CartesianGrid className={GRID_CLASS} horizontal={false} />}
            <XAxis type="number" tick={TICK_STYLE} tickLine={false} axisLine={false} tickFormatter={tickFormatter} label={xLabel ? axisLabel(xLabel, 'x') : undefined} />
            <YAxis type="category" dataKey="name" width={90} tick={TICK_STYLE} tickLine={false} axisLine={false} label={yLabel ? axisLabel(yLabel, 'y') : undefined} />
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
            {series.map((s, i) => (
              <Bar
                key={s}
                dataKey={s}
                fill={colors[i % colors.length]}
                stackId={stacked}
                radius={[0, 3, 3, 0]}
                onClick={clickable ? clickBar(s) : undefined}
                className={clickableCls}
              >
                {(singleSeries || selected) && data.map((d, j) => (
                  <Cell key={j} fill={colors[(singleSeries ? j : i) % colors.length]} fillOpacity={dimFor(d.name)} />
                ))}
                {showLabels && <LabelList dataKey={s} position="right" style={LABEL_STYLE} formatter={tickFormatter} />}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
        {showLegend && series.length > 1 && (
          <ChartLegend
            labels={seriesLabels}
            colors={colors}
            onSelect={clickable ? (_label, i, e) => onSliceClick?.({ series: seriesValue(series[i]), additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Line ───────────────────────────────────────────────────────────────
  if (config.chart_type === 'line') {
    return (
      <div className={shell}>
        <ResponsiveContainer width="100%" height={height} className={plot}>
          <LineChart data={data} margin={{ top: 12, right: 16, left: 0, bottom: xLabel ? 20 : 8 }} onClick={clickable ? clickCategory : undefined} className={clickableCls}>
            {showGrid && <CartesianGrid className={GRID_CLASS} vertical={false} />}
            <XAxis dataKey="name" tick={TICK_STYLE} tickLine={false} axisLine={false} label={xLabel ? axisLabel(xLabel, 'x') : undefined} />
            <YAxis tick={TICK_STYLE} tickLine={false} axisLine={false} tickFormatter={tickFormatter} label={yLabel ? axisLabel(yLabel, 'y') : undefined} />
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
            {series.map((s, i) => (
              <Line
                key={s}
                type={smooth}
                dataKey={s}
                stroke={colors[i % colors.length]}
                strokeWidth={2}
                dot={{ fill: colors[i % colors.length], r: 3 }}
              >
                {showLabels && <LabelList dataKey={s} position="top" style={LABEL_STYLE} formatter={tickFormatter} />}
              </Line>
            ))}
          </LineChart>
        </ResponsiveContainer>
        {showLegend && series.length > 1 && (
          <ChartLegend
            labels={seriesLabels}
            colors={colors}
            onSelect={clickable ? (_label, i, e) => onSliceClick?.({ series: seriesValue(series[i]), additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Area ───────────────────────────────────────────────────────────────
  if (config.chart_type === 'area') {
    return (
      <div className={shell}>
        <ResponsiveContainer width="100%" height={height} className={plot}>
          <AreaChart data={data} margin={{ top: 12, right: 16, left: 0, bottom: xLabel ? 20 : 8 }} onClick={clickable ? clickCategory : undefined} className={clickableCls}>
            {showGrid && <CartesianGrid className={GRID_CLASS} vertical={false} />}
            <XAxis dataKey="name" tick={TICK_STYLE} tickLine={false} axisLine={false} label={xLabel ? axisLabel(xLabel, 'x') : undefined} />
            <YAxis tick={TICK_STYLE} tickLine={false} axisLine={false} tickFormatter={tickFormatter} label={yLabel ? axisLabel(yLabel, 'y') : undefined} />
            <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
            {series.map((s, i) => (
              <Area
                key={s}
                type={smooth}
                dataKey={s}
                stroke={colors[i % colors.length]}
                fill={colors[i % colors.length]}
                fillOpacity={0.2}
                stackId={stacked}
              >
                {showLabels && <LabelList dataKey={s} position="top" style={LABEL_STYLE} formatter={tickFormatter} />}
              </Area>
            ))}
          </AreaChart>
        </ResponsiveContainer>
        {showLegend && series.length > 1 && (
          <ChartLegend
            labels={seriesLabels}
            colors={colors}
            onSelect={clickable ? (_label, i, e) => onSliceClick?.({ series: seriesValue(series[i]), additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Funnel ─────────────────────────────────────────────────────────────
  // Hand-drawn rather than recharts' <Funnel>: the whole point of this chart is
  // the drop-off between adjacent stages, and that number has to sit beside the
  // band it describes. Divs also keep every band a real <button> for the
  // cross-filter and every colour on the palette or a theme token.
  if (config.chart_type === 'funnel') {
    const bands = data
      .map((d) => ({ name: String(d.name), value: rowTotal(d) }))
      .sort((a, b) => b.value - a.value)
    const top = bands[0]?.value ?? 0
    return (
      <div className={shell}>
        {/* Hand-drawn bands are content-height, so filling means growing into
            the space rather than handing a height to a plot area: `flex-auto`
            keeps the natural size as the basis and takes the slack, and the
            bands below share it out instead of leaving it under them. */}
        <div
          className={cn(
            'space-y-1 overflow-y-auto pr-1',
            fill && 'flex-auto min-h-0 flex flex-col',
          )}
          style={fill ? undefined : { maxHeight: height }}
        >
          {bands.map((band, i) => {
            // Min width so a tiny stage is still a visible band rather than a
            // sliver that reads as "no data"; a genuine zero stays at zero.
            const width = top > 0 && band.value > 0
              ? Math.max(4, (band.value / top) * 100)
              : 0
            const prev = bands[i - 1]?.value ?? 0
            const drop = i > 0 && prev > 0
              ? `−${Math.round(((prev - band.value) / prev) * 100)}%`
              : ''
            return (
              <button
                key={band.name}
                type="button"
                disabled={!clickable}
                onClick={clickable ? (e) => onSliceClick?.({ name: band.name, additive: isAdditive(e) }) : undefined}
                className={cn(
                  'w-full flex items-center gap-2 text-left rounded-sm',
                  clickable && 'cursor-pointer hover:bg-muted/40',
                  // Filling spreads the bands down the card rather than
                  // stacking them at the top; the floor keeps a long funnel
                  // scrollable instead of squeezing every band to a line.
                  fill && 'flex-1 min-h-6',
                )}
              >
                <span className="w-20 shrink-0 truncate text-[11px]">{band.name}</span>
                <span className="flex-1 min-w-0">
                  <span
                    className="block h-6 rounded-sm mx-auto transition-all"
                    style={{
                      width: `${width}%`,
                      background: colors[i % colors.length],
                      opacity: dimFor(band.name),
                    }}
                  />
                </span>
                <span className="w-16 shrink-0 text-right text-[11px] tabular-nums text-foreground">
                  {fmt(band.value)}
                </span>
                <span className="w-10 shrink-0 text-right text-[10px] tabular-nums">{drop}</span>
              </button>
            )
          })}
        </div>
      </div>
    )
  }

  // ── Gauge ──────────────────────────────────────────────────────────────
  if (config.chart_type === 'gauge') {
    const values = data.map(rowTotal)
    const value = rollUp(values, config.y_aggregation ?? 'count')
    // No target is a misconfiguration, not an error: fall back to the largest
    // category so the arc still says something instead of drawing an empty
    // ring, and label it so the author can see the target is missing.
    const target = typeof config.target === 'number' && config.target > 0
      ? config.target
      : Math.max(0, ...values)
    const pct = target > 0 ? Math.min(100, Math.max(0, (value / target) * 100)) : 0
    return (
      <div className={shell}>
        {/* The arc's readout is absolutely positioned over it, so the height
            lives on this box rather than on the container inside it. */}
        <div className={cn('relative', plot)} style={fill ? undefined : { height }}>
          <ResponsiveContainer width="100%" height="100%">
            <RadialBarChart
              data={[{ name: 'gauge', value: pct }]}
              startAngle={210}
              endAngle={-30}
              innerRadius="66%"
              outerRadius="100%"
            >
              {/* The axis is what makes the arc read as a proportion: without a
                  fixed 0–100 domain recharts scales the single bar to fill the
                  whole sweep, so every gauge would show 100%. */}
              <PolarAngleAxis type="number" domain={[0, 100]} angleAxisId={0} tick={false} />
              <RadialBar
                dataKey="value"
                angleAxisId={0}
                cornerRadius={10}
                fill={colors[0]}
                background={{ fill: 'hsl(var(--muted))' }}
              />
            </RadialBarChart>
          </ResponsiveContainer>
          <div className="absolute inset-0 flex flex-col items-center justify-center pointer-events-none">
            <span className="text-2xl font-semibold text-foreground tabular-nums">{fmt(value)}</span>
            <span className="text-[11px]">
              {typeof config.target === 'number' && config.target > 0
                ? `${Math.round(pct)}% of ${fmt(target)}`
                : 'No target set'}
            </span>
          </div>
        </div>
        {/* A gauge shows one number, so the categories behind it only become
            selectable through the legend — there is no band to click. */}
        {showLegend && data.length > 1 && (
          <ChartLegend
            labels={data.map((d) => String(d.name))}
            colors={colors}
            activeLabels={activeSlices}
            onSelect={clickable ? (label, _i, e) => onSliceClick?.({ name: label, additive: isAdditive(e) }) : undefined}
          />
        )}
      </div>
    )
  }

  // ── Vertical Bar (default) ─────────────────────────────────────────────
  return (
    <div className={shell}>
      <ResponsiveContainer width="100%" height={height} className={plot}>
        <BarChart data={data} margin={{ top: 12, right: 16, left: 0, bottom: xLabel ? 20 : 8 }}>
          {showGrid && <CartesianGrid className={GRID_CLASS} vertical={false} />}
          <XAxis dataKey="name" tick={TICK_STYLE} tickLine={false} axisLine={false} label={xLabel ? axisLabel(xLabel, 'x') : undefined} />
          <YAxis tick={TICK_STYLE} tickLine={false} axisLine={false} tickFormatter={tickFormatter} label={yLabel ? axisLabel(yLabel, 'y') : undefined} />
          <Tooltip contentStyle={TOOLTIP_STYLE} cursor={TOOLTIP_CURSOR} formatter={tickFormatter} />
          {series.map((s, i) => (
            <Bar
              key={s}
              dataKey={s}
              fill={colors[i % colors.length]}
              stackId={stacked}
              radius={[3, 3, 0, 0]}
              onClick={clickable ? clickBar(s) : undefined}
              className={clickableCls}
            >
              {(singleSeries || selected) && data.map((d, j) => (
                <Cell key={j} fill={colors[(singleSeries ? j : i) % colors.length]} fillOpacity={dimFor(d.name)} />
              ))}
              {showLabels && <LabelList dataKey={s} position="top" style={LABEL_STYLE} formatter={tickFormatter} />}
            </Bar>
          ))}
        </BarChart>
      </ResponsiveContainer>
      {showLegend && series.length > 1 && (
          <ChartLegend
            labels={seriesLabels}
            colors={colors}
            onSelect={clickable ? (_label, i, e) => onSliceClick?.({ series: seriesValue(series[i]), additive: isAdditive(e) }) : undefined}
          />
        )}
    </div>
  )
}

// ── Chart type selector ────────────────────────────────────────────────────────

const CHART_TYPES: { type: ChartConfig['chart_type']; label: string; Icon: React.ElementType }[] = [
  { type: 'bar', label: 'Bar', Icon: BarChart2 },
  { type: 'bar_horizontal', label: 'Horiz. Bar', Icon: AlignLeft },
  { type: 'line', label: 'Line', Icon: TrendingUp },
  { type: 'area', label: 'Area', Icon: Activity },
  { type: 'pie', label: 'Pie', Icon: PieChartIcon },
  { type: 'donut', label: 'Donut', Icon: Circle },
  { type: 'radar', label: 'Radar', Icon: Activity },
  { type: 'funnel', label: 'Funnel', Icon: Filter },
  { type: 'gauge', label: 'Gauge', Icon: GaugeIcon },
]

const PALETTE_PREVIEWS: { key: ChartConfig['color_palette']; dots: string[] }[] = [
  { key: 'default', dots: ['#6C63FF', '#34D399', '#FBBF24'] },
  { key: 'cool',    dots: ['#60A5FA', '#34D399', '#A78BFA'] },
  { key: 'warm',    dots: ['#F87171', '#FBBF24', '#FB923C'] },
  { key: 'mono',    dots: ['#94A3B8', '#64748B', '#475569'] },
]

const AGGREGATIONS = [
  { value: 'count', label: 'Count' },
  { value: 'sum', label: 'Sum' },
  { value: 'avg', label: 'Average' },
  { value: 'min', label: 'Min' },
  { value: 'max', label: 'Max' },
]

const SORT_OPTIONS = [
  { value: 'value_desc', label: 'Value ↓ (highest first)' },
  { value: 'value_asc', label: 'Value ↑ (lowest first)' },
  { value: 'label_asc', label: 'Label A→Z' },
  { value: 'label_desc', label: 'Label Z→A' },
]

const SYSTEM_FIELDS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])

const selClass = 'w-full h-8 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

// ── Builder Page ──────────────────────────────────────────────────────────────

export function ChartBuilderPage() {
  const { orgId, appId, chartId } = useParams<{ orgId: string; appId: string; chartId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const { data: chart } = useQuery({
    queryKey: ['report', chartId],
    queryFn: () => reportsApi.get(orgId!, appId!, chartId!),
    enabled: !!chartId,
  })

  const remoteConfig = chart?.config as ChartConfig | undefined

  const [cfg, setCfg] = useState<ChartConfig>({
    table_id: '',
    chart_type: 'bar',
    x_field: '',
    y_field: 'count',
    y_aggregation: 'count',
    max_items: 20,
    sort: 'value_desc',
    show_legend: true,
    // Off by default — these are mostly small dashboard widgets where the grid
    // is noise. Charts saved with it explicitly on keep it.
    show_grid: false,
    color_palette: 'default',
  })
  const [initialized, setInitialized] = useState(false)
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saved' | 'error'>('idle')

  const isViewMode = !!cfg.view_id

  // Tables + views for source picker
  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!appId,
    staleTime: 60_000,
  })
  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
    staleTime: 60_000,
  })

  // Table-based: schema + records
  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg.table_id],
    queryFn: () => tablesApi.get(orgId!, cfg.table_id),
    enabled: !isViewMode && !!cfg.table_id,
  })

  const scopeChain = useScopeChain(tableInfo, orgId!)

  const { data: tableRecordsResult } = useQuery({
    queryKey: ['all-records', cfg.table_id, scopeChain],
    queryFn: () => tablesApi.listRecords(orgId!, cfg.table_id, {
      page_size: 500,
      scope_chain: scopeChain ?? undefined,
    }),
    enabled: !isViewMode && !!cfg.table_id,
    staleTime: 30_000,
  })

  // View-based: run the view to get rows + columns
  const { data: viewResult } = useQuery({
    queryKey: ['view-run', cfg.view_id],
    queryFn: () => viewsApi.runSaved(cfg.view_id!),
    enabled: isViewMode && !!cfg.view_id,
    staleTime: 30_000,
  })

  const viewRows = viewResult?.rows ?? []
  const viewColumns = viewResult?.columns ?? []
  const filteredViewRows = useGlobalFilteredRows(viewRows, viewColumns)

  const allRecords: Record<string, unknown>[] = isViewMode
    ? filteredViewRows
    : (tableRecordsResult?.items ?? [])

  const fieldNames: string[] = isViewMode
    ? (viewResult?.columns ?? [])
    : (tableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name)).map((f) => f.name)

  useEffect(() => {
    if (remoteConfig && !initialized) {
      setCfg({
        table_id: remoteConfig.table_id ?? '',
        view_id: chart?.view_id ?? undefined,
        chart_type: remoteConfig.chart_type ?? 'bar',
        x_field: remoteConfig.x_field ?? '',
        y_field: remoteConfig.y_field ?? 'count',
        y_aggregation: remoteConfig.y_aggregation ?? 'count',
        group_field: remoteConfig.group_field,
        stacked: remoteConfig.stacked,
        smooth: remoteConfig.smooth,
        show_legend: remoteConfig.show_legend !== false,
        show_grid: remoteConfig.show_grid === true,
        // Left undefined on purpose — that is the 'auto' state, and coercing
        // it to false here would pin every existing chart to "never label".
        show_data_labels: remoteConfig.show_data_labels,
        color_palette: remoteConfig.color_palette ?? 'default',
        value_format: remoteConfig.value_format,
        value_currency: remoteConfig.value_currency,
        x_label: remoteConfig.x_label,
        y_label: remoteConfig.y_label,
        max_items: remoteConfig.max_items ?? 20,
        sort: remoteConfig.sort ?? 'value_desc',
      })
      setInitialized(true)
    }
  }, [remoteConfig, chart, initialized])

  const saveMutation = useMutation({
    mutationFn: () => reportsApi.update(orgId!, appId!, chartId!, {
      config: cfg,
      table_id: isViewMode ? null : (cfg.table_id || null),
      view_id: isViewMode ? (cfg.view_id || null) : null,
    }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['report', chartId] })
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setSaveStatus('saved')
      setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('error'),
  })

  const isStackable = ['bar', 'bar_horizontal', 'area'].includes(cfg.chart_type)
  const isSmoothable = ['line', 'area'].includes(cfg.chart_type)
  const hasGrid = !['pie', 'donut', 'radar', 'funnel', 'gauge'].includes(cfg.chart_type)

  const set = <K extends keyof ChartConfig>(k: K, v: ChartConfig[K]) =>
    setCfg((p) => ({ ...p, [k]: v }))

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-5 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/charts`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="flex items-center gap-2 flex-1">
          <BarChart2 className="h-5 w-5 text-accent" />
          <h1 className="text-xl font-semibold text-foreground">{chart?.name ?? 'Chart Builder'}</h1>
        </div>
        <Button
          size="sm"
          onClick={() => saveMutation.mutate()}
          isLoading={saveMutation.isPending}
          variant={saveStatus === 'error' ? 'destructive' : saveStatus === 'saved' ? 'outline' : 'default'}
        >
          <Save className="h-3.5 w-3.5" />
          {saveStatus === 'saved' ? 'Saved!' : saveStatus === 'error' ? 'Failed' : 'Save'}
        </Button>
      </div>

      <div className="flex gap-5 flex-1 min-h-0 overflow-hidden">
        {/* ── Left: config panel ──────────────────────────────────────────── */}
        <div className="w-72 shrink-0 flex flex-col gap-5 overflow-y-auto">

          {/* Section: Data */}
          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Data</p>
            <div className="space-y-3">

              {/* Source type toggle */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Source</label>
                <div className="flex rounded-md border border-border overflow-hidden text-xs">
                  {(['table', 'view'] as const).map((t) => (
                    <button
                      key={t}
                      onClick={() => setCfg((p) => ({
                        ...p,
                        table_id: t === 'table' ? (p.table_id || '') : '',
                        view_id: t === 'view' ? (p.view_id || '') : undefined,
                        x_field: '',
                        y_field: 'count',
                        group_field: undefined,
                      }))}
                      className={cn(
                        'flex-1 py-1.5 capitalize transition-colors',
                        (t === 'view' ? isViewMode : !isViewMode)
                          ? 'bg-primary text-primary-foreground'
                          : 'text-muted-foreground hover:bg-muted/50',
                      )}
                    >
                      {t}
                    </button>
                  ))}
                </div>
                {!isViewMode ? (
                  <select
                    value={cfg.table_id}
                    onChange={(e) => setCfg((p) => ({ ...p, table_id: e.target.value, x_field: '', y_field: 'count', group_field: undefined }))}
                    className={selClass}
                  >
                    <option value="">— select a table —</option>
                    {tables.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                  </select>
                ) : (
                  <select
                    value={cfg.view_id ?? ''}
                    onChange={(e) => setCfg((p) => ({ ...p, view_id: e.target.value || undefined, x_field: '', y_field: 'count', group_field: undefined }))}
                    className={selClass}
                  >
                    <option value="">— select a view —</option>
                    {views.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}
                  </select>
                )}
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">X-axis <span className="text-muted-foreground">(category)</span></label>
                <select value={cfg.x_field} onChange={(e) => set('x_field', e.target.value)} className={selClass}>
                  <option value="">— select a field —</option>
                  {fieldNames.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Y-axis <span className="text-muted-foreground">(value)</span></label>
                <div className="flex gap-1.5">
                  <select
                    value={cfg.y_field}
                    onChange={(e) => {
                      const v = e.target.value
                      set('y_field', v)
                      if (v === 'count') set('y_aggregation', 'count')
                    }}
                    className={cn(selClass, 'flex-1')}
                  >
                    <option value="count">— count records —</option>
                    {fieldNames.map((f) => <option key={f} value={f}>{f}</option>)}
                  </select>
                  <select
                    value={cfg.y_aggregation}
                    onChange={(e) => set('y_aggregation', e.target.value as ChartConfig['y_aggregation'])}
                    disabled={cfg.y_field === 'count'}
                    className={cn('h-8 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40', 'w-[72px]')}
                  >
                    {AGGREGATIONS.map((a) => <option key={a.value} value={a.value}>{a.label}</option>)}
                  </select>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Group by <span className="text-muted-foreground">(multi-series, optional)</span></label>
                <select
                  value={cfg.group_field ?? ''}
                  onChange={(e) => set('group_field', e.target.value || undefined)}
                  className={selClass}
                >
                  <option value="">— none —</option>
                  {fieldNames.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Max items</label>
                  <input
                    type="number"
                    min={1}
                    max={500}
                    value={cfg.max_items ?? 20}
                    onChange={(e) => set('max_items', Math.max(1, Math.min(500, Number(e.target.value))))}
                    className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Sort</label>
                  <select value={cfg.sort ?? 'value_desc'} onChange={(e) => set('sort', e.target.value as ChartConfig['sort'])} className={selClass}>
                    {SORT_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                </div>
              </div>

              {/* A gauge is the one type that measures against something other
                  than the data, so its target lives with the data settings. */}
              {cfg.chart_type === 'gauge' && (
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Target</label>
                  <input
                    type="number"
                    value={cfg.target ?? ''}
                    onChange={(e) => set('target', e.target.value === '' ? undefined : Number(e.target.value))}
                    placeholder="The number the arc fills towards"
                    className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                </div>
              )}

            </div>
          </section>

          {/* Section: Chart Type */}
          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Chart Type</p>
            <div className="grid grid-cols-3 gap-1.5">
              {CHART_TYPES.map(({ type, label, Icon }) => (
                <button
                  key={type}
                  onClick={() => set('chart_type', type)}
                  className={cn(
                    'flex flex-col items-center gap-1.5 p-2.5 rounded-lg border text-xs font-medium transition-colors',
                    cfg.chart_type === type
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-border text-muted-foreground hover:text-foreground hover:border-border/80',
                  )}
                >
                  <Icon className="h-4 w-4" />
                  {label}
                </button>
              ))}
            </div>
          </section>

          {/* Section: Style */}
          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Style</p>
            <div className="space-y-3">

              {/* Color palette */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Color palette</label>
                <div className="flex gap-2">
                  {PALETTE_PREVIEWS.map(({ key, dots }) => (
                    <button
                      key={key}
                      onClick={() => set('color_palette', key)}
                      className={cn(
                        'flex flex-col items-center gap-1 p-1.5 rounded-md border transition-colors',
                        cfg.color_palette === key ? 'border-primary ring-1 ring-primary/30' : 'border-border hover:border-border/80',
                      )}
                    >
                      <div className="flex gap-0.5">
                        {dots.map((c) => <div key={c} className="h-3 w-3 rounded-full" style={{ background: c }} />)}
                      </div>
                      <span className="text-[9px] text-muted-foreground capitalize">{key}</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* Toggles */}
              <div className="space-y-2">
                {isStackable && (
                  <label className="flex items-center gap-2 cursor-pointer select-none">
                    <input type="checkbox" checked={!!cfg.stacked} onChange={(e) => set('stacked', e.target.checked)} className="h-3.5 w-3.5 rounded accent-primary" />
                    <span className="text-xs text-foreground">Stacked</span>
                  </label>
                )}
                {isSmoothable && (
                  <label className="flex items-center gap-2 cursor-pointer select-none">
                    <input type="checkbox" checked={!!cfg.smooth} onChange={(e) => set('smooth', e.target.checked)} className="h-3.5 w-3.5 rounded accent-primary" />
                    <span className="text-xs text-foreground">Smooth curves</span>
                  </label>
                )}
                <label className="flex items-center gap-2 cursor-pointer select-none">
                  <input type="checkbox" checked={cfg.show_legend !== false} onChange={(e) => set('show_legend', e.target.checked)} className="h-3.5 w-3.5 rounded accent-primary" />
                  <span className="text-xs text-foreground">Show legend</span>
                </label>
                {hasGrid && (
                  <label className="flex items-center gap-2 cursor-pointer select-none">
                    <input type="checkbox" checked={cfg.show_grid === true} onChange={(e) => set('show_grid', e.target.checked)} className="h-3.5 w-3.5 rounded accent-primary" />
                    <span className="text-xs text-foreground">Show grid</span>
                  </label>
                )}
              </div>

              {/* Value labels are three-state: 'auto' (the key absent) prints
                  them on a short single-series chart and leaves a busy one
                  clean, which is the right answer often enough to be the
                  default. On / Off pin it. */}
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">Value labels</label>
                <select
                  value={cfg.show_data_labels === undefined ? 'auto' : cfg.show_data_labels ? 'on' : 'off'}
                  onChange={(e) => set('show_data_labels', e.target.value === 'auto' ? undefined : e.target.value === 'on')}
                  className={selClass}
                >
                  <option value="auto">Auto (on when few bars)</option>
                  <option value="on">Always show</option>
                  <option value="off">Never show</option>
                </select>
              </div>

              {/* Number format for ticks, labels and tooltips. */}
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Value format</label>
                  <select
                    value={cfg.value_format ?? 'compact'}
                    onChange={(e) => set('value_format', e.target.value as ChartConfig['value_format'])}
                    className={selClass}
                  >
                    <option value="compact">Compact (1.2M)</option>
                    <option value="number">Plain (1,240,000)</option>
                    <option value="currency">Currency</option>
                    <option value="percent">Percent</option>
                  </select>
                </div>
                {cfg.value_format === 'currency' && (
                  <div className="space-y-1.5">
                    <label className="text-xs font-medium text-foreground">Currency</label>
                    <input
                      value={cfg.value_currency ?? 'USD'}
                      onChange={(e) => set('value_currency', e.target.value.toUpperCase().slice(0, 3) || undefined)}
                      placeholder="USD"
                      className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                    />
                  </div>
                )}
              </div>

              {/* Axis titles — blank by default; the widget's own title
                  usually names the measure already. */}
              <div className="grid grid-cols-2 gap-2">
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">X-axis label</label>
                  <input
                    value={cfg.x_label ?? ''}
                    onChange={(e) => set('x_label', e.target.value || undefined)}
                    placeholder="(none)"
                    className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                </div>
                <div className="space-y-1.5">
                  <label className="text-xs font-medium text-foreground">Y-axis label</label>
                  <input
                    value={cfg.y_label ?? ''}
                    onChange={(e) => set('y_label', e.target.value || undefined)}
                    placeholder="(none)"
                    className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                </div>
              </div>

            </div>
          </section>

          <GlobalFilterPanel orgId={orgId!} />
        </div>

        {/* ── Right: live preview ──────────────────────────────────────────── */}
        <div className="flex-1 min-w-0 overflow-auto">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">
            Live Preview
            <span className="ml-2 normal-case font-normal text-muted-foreground/60">
              ({allRecords.length} rows · {isViewMode ? 'view' : 'table'})
            </span>
          </p>
          <div className="rounded-lg border border-border bg-card p-4">
            <ChartRenderer
              config={cfg}
              records={allRecords as Record<string, unknown>[]}
              isPreview
            />
          </div>
        </div>
      </div>
    </div>
  )
}
