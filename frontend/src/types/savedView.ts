/** Operators accepted by the records endpoint's `filters` param. Mirrors the
 *  report builder's FILTER_OPS, plus `in` (multi-select checklists) and
 *  `between` (date and numeric ranges). */
export type ColumnFilterOp =
  | 'eq' | 'neq' | 'contains' | 'gt' | 'lt' | 'gte' | 'lte'
  | 'is_empty' | 'is_not_empty' | 'in' | 'between'

/** One column condition. Conditions are ANDed together server-side.
 *  `values` is for `in`; `value` + `value2` are the two ends of a `between`
 *  (either end may be omitted for a one-sided range); everything else uses
 *  `value` alone. */
export interface ColumnFilter {
  col: string
  op: ColumnFilterOp
  value?: string
  value2?: string
  values?: string[]
}

export interface SavedViewConfig {
  view_type: string
  /** New views store the condition array. Older ones stored a
   *  `{ column: text }` dict, or a `[{field, value}]` list — both still read. */
  filters: ColumnFilter[] | Record<string, string>
  sort_col: string | null
  sort_dir: 'asc' | 'desc'
  hidden_cols: string[]
  col_order?: string[]  // field IDs in display order
  // Column widths keyed by field name. Persisted as part of the saved view
  // so widths survive page reloads and apply for every user who opens this
  // view (instead of living only in one user's local state).
  col_widths?: Record<string, number>
  // Per-column footer aggregate, keyed by field name. Only numeric columns
  // carry one; a column absent from the map shows no total. Computed over
  // the current page, never the whole dataset — see the grid's <tfoot>.
  col_aggs?: Record<string, ColumnAggregate>
}

/** Footer aggregate a numeric column can display. */
export type ColumnAggregate = 'sum' | 'avg' | 'count'

export interface TableSavedView {
  id: string
  table_id: string
  app_id: string
  name: string
  config: SavedViewConfig
  is_default: boolean
  created_by: string | null
  created_at: string
  updated_at: string
}

export interface RecordComment {
  id: string
  table_id: string
  record_id: string
  user_id: string | null
  user_name: string | null
  /** May contain `@[Display Name](user-id)` mention tokens — render with
   *  `renderCommentBody`, never raw. */
  content: string
  /** Set on replies. One level only: replying to a reply is folded onto its
   *  parent server-side, so this always points at a top-level comment. */
  parent_id: string | null
  /** User ids parsed out of `content` server-side. */
  mentions: string[]
  edited_at: string | null
  created_at: string
  updated_at: string
}
