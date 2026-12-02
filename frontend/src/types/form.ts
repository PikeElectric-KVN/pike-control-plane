/** @deprecated Use {@link ValidationRule} from `@/api/validationRules` (table-level, backend-enforced). Kept for migration shape only. */
export interface ValidationRule {
  type: 'min_length' | 'max_length' | 'min' | 'max' | 'regex'
  value: string
  message: string
}

export interface VisibilityCondition {
  field_id: string
  operator: 'eq' | 'neq' | 'not_empty' | 'empty'
  value: string
}

/**
 * A logical tab in a form. Persisted to the backend in `Form.steps_config`
 * (the column predates the tabs feature — it was originally for multi-step
 * forms, now repurposed as tabs storage with no schema change).
 */
export interface FormTab {
  id: string
  label: string
}

/** @deprecated Use {@link FormTab}. Alias kept only for transient migration code. */
export type FormStep = FormTab

export interface SuccessConfig {
  /** What happens after a successful submission:
   *   - 'message'  : show the success message screen (default).
   *   - 'redirect' : window.location → redirect_url.
   *   - 'stay'     : keep the user on the form with their values intact,
   *                  switch into edit mode for the new record so further
   *                  submits update it instead of creating duplicates. */
  type: 'message' | 'redirect' | 'stay'
  message: string
  redirect_url: string
  /** Optional custom label for the submit button. Falls back to
   *  "Submit" in create mode and "Update" in edit mode when blank. */
  submit_label?: string
}

export interface FormField {
  id: string
  form_id: string
  field_id: string
  label: string | null
  is_required: boolean
  /** Per-form read-only toggle (PITAI-304) — when true the rendered form
   *  shows this field as display-only, regardless of the table column's flag. */
  is_readonly: boolean
  display_order: number
  col_span: number
  /** Tab index this field belongs to. Column is named `step_number` for legacy reasons. */
  step_number: number
  field_type_override: string | null
  visibility_condition: VisibilityCondition | null
  validation_rules: ValidationRule[] | null
  /** When `field_type_override === 'lookup'`, the Lookup definition that
   *  drives the cell dropdown. Null otherwise. Mirrors the DataGrid
   *  column-override pattern. */
  lookup_id: string | null
  /** For a relation/Table-Link field: which parent column the picker/label
   *  shows. Null = the first non-system parent field (auto default). */
  relation_display_field: string | null
  /** When this field is a lookup, maps a picked lookup row's columns onto
   *  other form fields. `source` = lookup column (value/label/extra key);
   *  `target` = the destination form field's table `field_id`. On pick, each
   *  source value is written into the target field. Mirrors the DataGrid
   *  column-override `lookup_field_map`. */
  lookup_field_map: Array<{ source: string; target: string; hidden?: boolean }> | null
  /** When this field is a relation/Table-Link, maps a column FROM the linked
   *  table onto another form field. On picking a related record, each source
   *  column of that record is written into the target field (by table
   *  `field_id`). The "join" pull-through; mirrors `lookup_field_map`. */
  relation_field_map: Array<{ source: string; target: string; hidden?: boolean }> | null
  /** When rendered as a Table-Link on a column that is NOT a real FK, the table
   *  this field links to. The runtime record-picker uses this (falling back to
   *  the table field's own `related_table_id` for true FK columns). */
  relation_table_id: string | null
  created_at: string
  updated_at: string
}

/** The subset of a form field the runtime renderer reads. Both the live
 *  {@link FormField} and the published `SnapshotFormField` satisfy this, so
 *  render code can accept either without casting. Omits server-only metadata
 *  (form_id/created_at/updated_at) and validation_rules (renderer never reads
 *  it; its type differs between live and snapshot). */
export type RenderableFormField = Omit<
  FormField,
  'form_id' | 'created_at' | 'updated_at' | 'validation_rules'
>

/** Embedded DataGrid attachment on a form. The form renderer shows the
 *  picked grid scoped to the parent record (filtered by relationship's
 *  FK column = current record id). Replaces the old inline child-rows
 *  feature (`child_sections`). */
export interface DataGridAttachment {
  /** Stable id for drag/drop and React keys. Generated client-side. */
  id: string
  /** TableRelationship.id — identifies which child table this grid is for. */
  relationship_id: string
  /** DataGrid.id to embed. */
  data_grid_id: string
  /** Optional override label; falls back to the child table's name. */
  label?: string | null
  /** Tab assignment in the form (null = unassigned, shows on every tab). */
  tab_index?: number | null
  /** Record page a row opens on (a page whose form widget reads `?record=`).
   *  Unset: the standard record page in the builder, nothing in the portal. */
  record_page_id?: string | null
}

export interface Form {
  id: string
  app_id: string
  table_id: string
  name: string
  description: string | null
  is_public: boolean
  steps_config: FormStep[] | null
  success_config: SuccessConfig | null
  /** @deprecated Use {@link data_grid_attachments}. Legacy inline child-rows
   *  feature — always null in active data, kept on the type for back-compat. */
  child_sections: Record<string, unknown>[] | null
  data_grid_attachments: DataGridAttachment[] | null
  /** Where related grids show: 'below' the fields (null = automatic, below)
   *  or each on its own 'tabs'. */
  layout_config?: { related?: 'below' | 'tabs'; picker?: RecordPickerConfig | null } | null
  form_fields?: FormField[]
  field_count?: number
  created_at: string
  updated_at: string
}

/** A form's "Switch record" list (Form Builder › Settings › Record picker), by
 *  column name. Unset keys fall back to the table's title column, its column
 *  order, and every text column. */
export interface RecordPickerConfig {
  title_field?: string | null
  /** Up to three values shown under each record's title. */
  detail_fields?: string[]
  /** Columns the search box matches (case-insensitive). */
  search_fields?: string[]
}
