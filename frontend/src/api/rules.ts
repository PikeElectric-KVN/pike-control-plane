import type { FormDefaultEntry } from '@/utils/formDefaults'
import { apiClient } from './client'

export type RuleSeverity = 'error' | 'warning' | 'info'
export type RuleKind = 'validation' | 'default' | 'visibility' | 'formula'
export type RuleScope = 'form_field' | 'grid_column' | 'workflow_step' | 'table'

/** Structured visibility predicate — same shape as the legacy inline
 *  `FormField.visibility_condition`. Evaluated in the browser by
 *  `evaluateVisibilityPredicate` against the current form values. */
export interface VisibilityPredicate {
  field_id: string
  operator: 'eq' | 'neq' | 'not_empty' | 'empty'
  value: string
}

/** Leaf condition clause — used inside ConditionTree.all/any arrays
 *  and as the (legacy) single-clause `predicate_json` shape. */
export interface ConditionClause {
  field_id: string
  /** Column name — accepted as an alternative to field_id (the AI builder and
   *  the backend evaluator both use it). */
  field?: string
  operator: 'eq' | 'neq' | 'not_empty' | 'empty'
    | 'gt' | 'gte' | 'lt' | 'lte'
    | 'contains' | 'not_contains' | 'starts_with' | 'ends_with' | 'regex'
  value?: string
}

/** Recursive condition tree — `{all: [...]} | {any: [...]} | {not: tree}`.
 *  Used by visibility (the "when" predicate) and as the optional `when`
 *  gate on default rules. */
export type ConditionTree =
  | { all: Array<ConditionTree | ConditionClause> }
  | { any: Array<ConditionTree | ConditionClause> }
  | { not: ConditionTree | ConditionClause }
  | ConditionClause

/** Default rules' multi-field assignment: write several columns per rule
 *  firing instead of just the bound one. */
export interface DefaultSetEntry {
  field: string
  value: string
}

// One target column + its formula expression. Multiple entries on a single
// formula-kind rule let one rule compute several derived columns at once
// (e.g. full_name + initials + display_id from first/last name).
export interface FormulaSetEntry {
  field: string
  expression: string
}

export interface Rule {
  id: string
  app_id: string
  name: string
  description: string | null
  kind: RuleKind
  severity: RuleSeverity
  predicate_sql: string
  default_value_template: string | null
  predicate_json: VisibilityPredicate | null
  formula_expression: string | null
  /** Shared "when" gate. All kinds may use it: defaults skip themselves
   *  when it's false; visibility writes its predicate tree here. */
  condition_json: ConditionTree | null
  /** Multi-field default writes — preferred over default_value_template. */
  default_set_json: DefaultSetEntry[] | null
  /** Visibility-rule extra targets — extra fields (besides the bound one)
   *  to apply the show/hide action to. Empty = bound field only. */
  targets_json: string[] | null
  /** Formula escape hatch — server-evaluated SELECT returning one scalar.
   *  Editor exposes this; the per-row evaluator is a follow-up. */
  formula_sql: string | null
  formula_set_json: FormulaSetEntry[] | null
  /** Validation-kind no-SQL alternative: structured condition tree
   *  evaluated server-side. true → rule FAILS (matches the SQL contract). */
  structured_predicate_json: ConditionTree | null
  /** Optional grouping key for the Rules list. */
  folder: string | null
  error_message_template: string | null
  params_schema: Record<string, unknown> | null
  table_id: string | null
  /** Optional link to a reusable SQL View (`views` table). When set, the rule
   *  sources its SQL from the view instead of inline predicate_sql/formula_sql. */
  view_id: string | null
  /** Record column whose value fills the linked view's `{}` placeholder. */
  view_param_column: string | null
  binding_count: number
  created_at: string
  updated_at: string
}

export interface RuleBinding {
  id: string
  rule_id: string
  rule_name: string
  rule_severity: RuleSeverity
  scope: RuleScope
  scope_id: string
  scope_label: string | null
  resource_id: string | null
  params: Record<string, unknown> | null
  sort_order: number
  fire_on: 'create' | 'update' | 'delete' | 'always'
  only_on_change: boolean
  disabled: boolean
  created_at: string
}

export interface RuleCreateInput {
  name: string
  description?: string | null
  kind?: RuleKind
  severity?: RuleSeverity
  predicate_sql?: string
  default_value_template?: string | null
  predicate_json?: VisibilityPredicate | null
  formula_expression?: string | null
  condition_json?: ConditionTree | null
  default_set_json?: DefaultSetEntry[] | null
  targets_json?: string[] | null
  formula_sql?: string | null
  formula_set_json?: FormulaSetEntry[] | null
  structured_predicate_json?: ConditionTree | null
  folder?: string | null
  error_message_template?: string | null
  params_schema?: Record<string, unknown> | null
  table_id?: string | null
  view_id?: string | null
  view_param_column?: string | null
}

export interface RuleUpdateInput {
  name?: string
  description?: string | null
  kind?: RuleKind
  severity?: RuleSeverity
  predicate_sql?: string
  default_value_template?: string | null
  predicate_json?: VisibilityPredicate | null
  formula_expression?: string | null
  condition_json?: ConditionTree | null
  default_set_json?: DefaultSetEntry[] | null
  targets_json?: string[] | null
  formula_sql?: string | null
  formula_set_json?: FormulaSetEntry[] | null
  structured_predicate_json?: ConditionTree | null
  folder?: string | null
  error_message_template?: string | null
  params_schema?: Record<string, unknown> | null
  table_id?: string | null
  view_id?: string | null
  view_param_column?: string | null
}

/** Evaluate a visibility predicate (or legacy inline VisibilityCondition)
 *  against the form's current values. Mirrors backend RULE_KIND semantics
 *  for visibility — true means "field should render". Returns true on a
 *  null/malformed predicate so missing rules don't accidentally hide
 *  fields. */
export function evaluateVisibilityPredicate(
  predicate: VisibilityPredicate | null | undefined,
  values: Record<string, string>,
): boolean {
  if (!predicate || !predicate.field_id) return true
  const v = values[predicate.field_id] ?? ''
  switch (predicate.operator) {
    case 'eq': return v === predicate.value
    case 'neq': return v !== predicate.value
    case 'not_empty': return v.trim() !== ''
    case 'empty': return v.trim() === ''
    default: return true
  }
}

/** Evaluate a single condition clause — used by `evaluateConditionTree`
 *  and by direct leaf comparisons. */
function evalConditionClause(clause: ConditionClause, values: Record<string, string>): boolean {
  const key = clause?.field_id || clause?.field
  if (!clause || !key) return true
  const v = String(values[key] ?? '')
  const e = String(clause.value ?? '')
  switch (clause.operator ?? 'eq') {
    case 'eq': return v === e
    case 'neq': return v !== e
    case 'not_empty': return v.trim() !== ''
    case 'empty': return v.trim() === ''
    case 'contains': return v.toLowerCase().includes(e.toLowerCase())
    case 'not_contains': return !v.toLowerCase().includes(e.toLowerCase())
    case 'starts_with': return v.toLowerCase().startsWith(e.toLowerCase())
    case 'ends_with': return v.toLowerCase().endsWith(e.toLowerCase())
    case 'gt': case 'gte': case 'lt': case 'lte': {
      const a = Number(v); const b = Number(e)
      if (v.trim() === '' || Number.isNaN(a) || Number.isNaN(b)) {
        // Fall back to string order (ISO dates compare correctly as strings).
        if (!v || !e) return false
        if (clause.operator === 'gt') return v > e
        if (clause.operator === 'gte') return v >= e
        if (clause.operator === 'lt') return v < e
        return v <= e
      }
      if (clause.operator === 'gt') return a > b
      if (clause.operator === 'gte') return a >= b
      if (clause.operator === 'lt') return a < b
      return a <= b
    }
    case 'regex':
      try { return new RegExp(e).test(v) } catch { return false }
    default: return true
  }
}

/** Evaluate a condition tree (`{all|any|not}` recursive) — mirrors the
 *  backend `_evaluate_condition_tree`. True on a null/empty tree so
 *  missing trees never accidentally hide fields. */
export function evaluateConditionTree(
  tree: ConditionTree | null | undefined,
  values: Record<string, string>,
): boolean {
  if (!tree) return true
  if ('not' in tree) return !evaluateConditionTree(tree.not, values)
  if ('all' in tree) {
    return tree.all.every((c) =>
      'all' in c || 'any' in c || 'not' in c
        ? evaluateConditionTree(c, values)
        : evalConditionClause(c, values),
    )
  }
  if ('any' in tree) {
    return tree.any.some((c) =>
      'all' in c || 'any' in c || 'not' in c
        ? evaluateConditionTree(c, values)
        : evalConditionClause(c, values),
    )
  }
  // Bare leaf at top level
  return evalConditionClause(tree as ConditionClause, values)
}

export interface RulePreviewRequest {
  record_id?: string | null
  record?: Record<string, unknown> | null
  params?: Record<string, unknown> | null
  // Override the saved predicate — lets the editor preview unsaved edits.
  structured_predicate_json?: ConditionTree | null
  predicate_sql?: string | null
}

export interface RulePreviewResponse {
  fails: boolean
  rendered_message: string | null
  returned_rows: Record<string, unknown>[]
  error?: string | null
  debug?: Record<string, unknown> | null
  // Default-kind preview output (null for validation-kind rules).
  would_fire?: boolean | null
  would_write?: Record<string, unknown> | null
}

export const rulesApi = {
  list: (appId: string): Promise<Rule[]> =>
    apiClient.get(`/apps/${appId}/rules`).then((r) => r.data),

  get: (ruleId: string): Promise<Rule> =>
    apiClient.get(`/rules/${ruleId}`).then((r) => r.data),

  create: (appId: string, data: RuleCreateInput): Promise<Rule> =>
    apiClient.post(`/apps/${appId}/rules`, data).then((r) => r.data),

  update: (ruleId: string, data: RuleUpdateInput): Promise<Rule> =>
    apiClient.put(`/rules/${ruleId}`, data).then((r) => r.data),

  delete: (ruleId: string): Promise<void> =>
    apiClient.delete(`/rules/${ruleId}`).then(() => {}),

  preview: (ruleId: string, data: RulePreviewRequest): Promise<RulePreviewResponse> =>
    apiClient.post(`/rules/${ruleId}/preview`, data).then((r) => r.data),

  listBindings: (appId: string, scope: RuleScope, scopeId: string): Promise<RuleBinding[]> =>
    apiClient
      .get(`/apps/${appId}/rule-bindings`, { params: { scope, scope_id: scopeId } })
      .then((r) => r.data),

  listBindingsForRule: (ruleId: string): Promise<RuleBinding[]> =>
    apiClient.get(`/rules/${ruleId}/bindings`).then((r) => r.data),

  createBinding: (
    appId: string,
    data: {
      rule_id: string
      scope: RuleScope
      scope_id: string
      params?: Record<string, unknown> | null
      sort_order?: number
      fire_on?: 'create' | 'update' | 'delete' | 'always'
      only_on_change?: boolean
      disabled?: boolean
    },
  ): Promise<RuleBinding> =>
    apiClient.post(`/apps/${appId}/rule-bindings`, data).then((r) => r.data),

  updateBinding: (
    bindingId: string,
    data: {
      params?: Record<string, unknown> | null
      sort_order?: number
      fire_on?: 'create' | 'update' | 'delete' | 'always'
      only_on_change?: boolean
      disabled?: boolean
    },
  ): Promise<RuleBinding> =>
    apiClient.patch(`/rule-bindings/${bindingId}`, data).then((r) => r.data),

  deleteBinding: (bindingId: string): Promise<void> =>
    apiClient.delete(`/rule-bindings/${bindingId}`).then(() => {}),

  /** Run a validation rule's predicate against every row in its scope
   *  table and return any that currently fail. Use BEFORE binding to a
   *  live form/grid so you can clean up bad data first. */
  listViolators: (
    ruleId: string,
    body?: { table_name?: string; limit?: number },
  ): Promise<{
    table_id: string
    scanned: number
    capped: boolean
    violator_count: number
    sampled: Array<Record<string, unknown>>
  }> =>
    apiClient.post(`/rules/${ruleId}/violators`, body ?? {}).then((r) => r.data),

  /** Returns visibility-kind rule entries bound to each form_field of
   *  the given form, keyed by form_field_id. Each entry carries the
   *  legacy `predicate_json` (single clause), the new `condition_json`
   *  (recursive any/all/not tree), and optional `targets_json` (extra
   *  field ids the show/hide applies to). The form renderer evaluates
   *  these on every keystroke without N+1 fetches. */
  getFormVisibilityRules: (
    formId: string,
  ): Promise<Record<string, Array<{
    predicate_json: VisibilityPredicate | null
    condition_json: ConditionTree | null
    targets_json: string[] | null
  }>>> =>
    apiClient.get(`/forms/${formId}/visibility-rules`).then((r) => r.data),

  /** Returns flat list of {field, value} default-rule entries bound to
   *  this form. The frontend resolves template tokens ({{user_id}}, etc.)
   *  and pre-fills create-mode form fields that are still empty. */
  /** Defaults a new record from this form will receive — rule defaults then
   *  field defaults, in precedence order, as the server applies them. */
  getFormDefaultRules: (
    formId: string,
  ): Promise<FormDefaultEntry[]> =>
    apiClient.get(`/forms/${formId}/default-rules`, { params: { detailed: true } }).then((r) => r.data),
}
