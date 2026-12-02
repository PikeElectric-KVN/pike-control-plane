import { apiClient } from './client'
import type { DisplayStyle } from '@/utils/cellDisplay'

export interface ColumnOverride {
  display_label?: string
  field_type_override?: string
  /** When `field_type_override === 'lookup'`, this is the Lookup id whose
   *  options drive the cell's dropdown. Ignored for any other type. */
  lookup_id?: string
  /** For a relation/Table-Link column: which parent column to show in the
   *  picker/label. Unset = the first non-system parent field (auto default). */
  relation_display_field?: string
  width?: number
  hidden?: boolean
  /** Lock this column in the grid view: cells display but can't be edited
   *  inline (no editor opens, checkboxes are disabled). Independent of the
   *  grid-level `is_editable` flag and of role-based field permissions. */
  read_only?: boolean
  linked_form_id?: string
  sort_order?: number
  /** Lookup→grid column mapping (PITAI-306). When an option is picked in this
   *  lookup cell, each `source` lookup column (value / label / an extra column
   *  name) is written into its `target` grid column. Applied client-side.
   *  `hidden` rows are treated as unmapped (skipped at runtime). */
  lookup_field_map?: Array<{ source: string; target: string; hidden?: boolean }>
  /** Form→grid column mapping (PITAI-306). When this column's linked form is
   *  saved, each `source` form-field column value is copied into its `target`
   *  grid column. */
  form_field_map?: Array<{ source: string; target: string; hidden?: boolean }>
  /** Relation/Table-Link → grid column mapping. When a related record is
   *  picked in this column, each `source` column (from the LINKED table, or
   *  this grid's own table) is written into its `target` grid column — the
   *  "join" pull-through. `hidden` rows are treated as unmapped. */
  relation_field_map?: Array<{ source: string; target: string; hidden?: boolean }>
  /** When rendered as a Table-Link on a column that is NOT a real FK, the table
   *  this column links to. The record-picker uses this (falling back to the
   *  field's own `related_table_id` for true FK columns). */
  relation_table_id?: string
  /** How the cell is DRAWN (never what it stores). Unset/`auto` infers the
   *  richest sensible rendering — mail/dial/open affordances on values that
   *  look like addresses, chips on a small repeating vocabulary. `plain`
   *  opts a column back out to bare text; `chip`/`avatar`/`link` force one on
   *  regardless of what inference decided. Stored in `column_overrides`, which
   *  is a free-form JSON dict server-side, so this needs no migration. */
  display_style?: DisplayStyle
}

/** How cell edits propagate to the server:
 *   - `cell`  — every cell edit commits immediately (one PATCH per change).
 *   - `row`   — edits stage per-row; commit when user moves out of the row
 *               (or clicks Save row explicitly).
 *   - `batch` — never auto-commit; user clicks Save all in the toolbar to
 *               commit every pending change in one shot.
 *
 *  NEW records are staged client-side in every mode (nothing POSTs until the
 *  row passes required-field validation). A staged row commits on row exit
 *  in cell/row modes, or via the unsaved-changes bar's "Save all" (shown in
 *  every mode while rows are staged); the bar's Discard drops staged rows,
 *  confirming first when they hold typed data. */
export type SaveMode = 'cell' | 'row' | 'batch'

export interface DataGrid {
  id: string
  app_id: string
  table_id: string
  default_view_id: string | null
  name: string
  description: string | null
  column_overrides: Record<string, ColumnOverride>
  is_editable: boolean
  save_mode: SaveMode
  /** Pin the leading column (and the gutters ahead of it) so a row keeps its
   *  identity while the grid scrolls sideways. Off unless the author asks. */
  freeze_first_column: boolean
  /** Show the totals band under the rows, where each numeric column can carry
   *  a sum / average / count. The figures cover the page on screen, not the
   *  whole table. Off unless the author asks. Which columns carry which
   *  aggregate is still a per-user choice stored in the saved view's
   *  `col_aggs`, so turning this off hides the band without forgetting them. */
  show_totals_row: boolean
  created_at: string
  updated_at: string
}

export interface DataGridCreateInput {
  table_id: string
  name: string
  description?: string | null
  default_view_id?: string | null
  column_overrides?: Record<string, ColumnOverride>
  is_editable?: boolean
  save_mode?: SaveMode
  freeze_first_column?: boolean
  show_totals_row?: boolean
}

export interface DataGridUpdateInput {
  name?: string
  description?: string | null
  default_view_id?: string | null
  column_overrides?: Record<string, ColumnOverride>
  is_editable?: boolean
  save_mode?: SaveMode
  freeze_first_column?: boolean
  show_totals_row?: boolean
}

export const dataGridsApi = {
  list: (appId: string, tableId?: string): Promise<DataGrid[]> =>
    apiClient
      .get(`/apps/${appId}/data-grids`, { params: tableId ? { table_id: tableId } : undefined })
      .then((r) => r.data),

  get: (gridId: string): Promise<DataGrid> =>
    apiClient.get(`/data-grids/${gridId}`).then((r) => r.data),

  create: (appId: string, data: DataGridCreateInput): Promise<DataGrid> =>
    apiClient.post(`/apps/${appId}/data-grids`, data).then((r) => r.data),

  update: (gridId: string, data: DataGridUpdateInput): Promise<DataGrid> =>
    apiClient.put(`/data-grids/${gridId}`, data).then((r) => r.data),

  delete: (gridId: string): Promise<void> =>
    apiClient.delete(`/data-grids/${gridId}`).then(() => {}),
}
