export type ReportType = 'table' | 'summary' | 'chart' | 'kanban' | 'schedule' | 'map' | 'timesheet'
export type ChartType =
  | 'bar' | 'bar_horizontal' | 'line' | 'area' | 'pie' | 'donut' | 'radar'
  /** Categories sorted descending as tapering bands, with the drop-off between
   *  each one. A stage-by-stage pipeline: the shape IS the message, which a bar
   *  chart of the same numbers doesn't carry. */
  | 'funnel'
  /** A single aggregate read against `target`, as a radial arc. Use when the
   *  question is "how far along are we", not "how do these compare". */
  | 'gauge'

export interface ChartConfig {
  table_id: string
  view_id?: string
  chart_type: ChartType
  x_field: string
  y_field: string
  y_aggregation: 'count' | 'sum' | 'avg' | 'min' | 'max'
  group_field?: string
  stacked?: boolean
  smooth?: boolean
  show_legend?: boolean
  show_grid?: boolean
  show_data_labels?: boolean
  color_palette?: 'default' | 'cool' | 'warm' | 'mono'
  /** How axis ticks, value labels and tooltips read. Same vocabulary as a
   *  `count` widget's `stat_format`. Defaults to 'compact'. */
  value_format?: 'number' | 'compact' | 'currency' | 'percent'
  /** ISO code used when `value_format` is 'currency'. Defaults to USD. */
  value_currency?: string
  /** Axis titles. Omitted = no title (the widget's own title usually names the
   *  measure already), so these are for charts that need the units spelled out. */
  x_label?: string
  y_label?: string
  max_items?: number
  sort?: 'value_desc' | 'value_asc' | 'label_asc' | 'label_desc'
  /** `gauge` only: the number the arc fills towards. Omitted, the gauge falls
   *  back to the largest category so it still draws something rather than an
   *  empty ring — but a gauge without a target is really a KPI tile. */
  target?: number
  // Allow assignment to Report.config (`Record<string, unknown>`) without
  // a structural index-signature mismatch — same workaround used by the
  // sibling config interfaces below.
  [key: string]: unknown
}

export interface Report {
  id: string
  app_id: string
  table_id: string | null
  view_id: string | null
  name: string
  /** Optional, human-friendly description. Some report subtypes (kanban,
   *  map, schedule) surface this in their list pages. Null when unset. */
  description?: string | null
  report_type: ReportType
  config: Record<string, unknown>
  published_config: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

export interface ReportData {
  columns: string[]
  rows: Record<string, unknown>[]
  total: number
}

/** An image shown inline in the Custom Page chat history. `thumb` is a small
 *  downscaled data URL (not the full-res attachment) so persisted history stays
 *  small. */
export interface CustomPageChatImage {
  name: string
  thumb: string
}

/** One turn in the Custom Page AI chat transcript. User turns carry the prompt
 *  + any attached image thumbnails; assistant turns carry a short summary.
 *
 *  This transcript lives on the page/section row itself, so it is app-level:
 *  everyone who opens the builder sees the whole conversation. `author_id` /
 *  `author_name` say whose turn each one is. Both are optional — turns written
 *  before attribution existed have neither. */
export interface CustomPageChatMessage {
  role: 'user' | 'assistant'
  text: string
  images?: CustomPageChatImage[]
  kind?: 'generate' | 'refine'
  ts: string
  author_id?: string
  author_name?: string
}

export interface CustomPageContent {
  html: string
  css: string
  js: string
  ai_prompt?: string | null
  chat_history?: CustomPageChatMessage[]
  /** Set on pages the App Builder rebuilt from an attached HTML app; keeps
   *  later AI refinements in that app's own style. */
  source?: { kind: 'html_import'; import_id: string; file: string }
}

export interface Dashboard {
  id: string
  app_id: string
  name: string
  description: string | null
  layout: Record<string, unknown>
  published_layout: Record<string, unknown> | null
  display_order: number
  page_kind: 'standard' | 'custom'
  custom_content: CustomPageContent | null
  published_custom_content: CustomPageContent | null
  created_at: string
  updated_at: string
}

/** A reusable AI-built UI block. Same content shape as a custom page; embedded
 *  into Pages via the `section` widget (config.section_id). */
export interface Section {
  id: string
  app_id: string
  name: string
  description: string | null
  content: CustomPageContent | null
  published_content: CustomPageContent | null
  display_order: number
  created_at: string
  updated_at: string
}

export interface TimesheetConfig {
  table_id: string
  date_field: string
  hours_field: string
  row_field: string
  row_table_id?: string        // explicit override when relation field lacks related_table_id
  description_field?: string
  owner_field?: string
  [key: string]: unknown
}

export interface MapConfig {
  table_id: string
  lat_field: string
  lng_field: string
  title_field: string
  color_field?: string
  zoom?: number
  center_lat?: number
  center_lng?: number
  // Span / polyline overlay
  spans_table_id?: string   // table holding span records (e.g. midspans)
  span_from_field?: string  // field in spans table with the "from" pole key value
  span_to_field?: string    // field in spans table with the "to" pole key value
  span_key_field?: string   // field in the main pins table whose value matches from/to
  span_color?: string       // CSS color for the polylines (default blue)
  [key: string]: unknown
}

