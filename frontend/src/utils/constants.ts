export interface FieldTypeOption {
  value: string
  label: string
  /** When true the option renders dimmed and can't be picked (used to "gate"
   *  types that can't be applied in a given context — e.g. converting an
   *  existing column into an Auto-Number). */
  disabled?: boolean
}

export interface FieldTypeGroup {
  label: string
  options: FieldTypeOption[]
}

/** SINGLE SOURCE OF TRUTH for field types, used identically across the Table
 *  schema editor, the DataGrid builder, and the Form builder.
 *
 *  These are *logical* types: `field.field_type` already stores the logical
 *  type, and the backend (`provisioning_service.FIELD_TYPE_MAP`) derives the
 *  physical Postgres column from it (Number → FLOAT, Currency → NUMERIC(18,2),
 *  Email/URL/Phone/Select → VARCHAR, File/SVG → TEXT, …). So the *same* list
 *  works everywhere:
 *    • In the **table**, picking a type sets the stored column's logical type
 *      (storage derived automatically).
 *    • In a **grid/form**, picking a type is a display override — it re-skins a
 *      compatible column without changing storage.
 *
 *  The friendly primaries come first; the raw Postgres precision/network types
 *  live under **Advanced** so a no-code user isn't forced to choose between
 *  bigint/smallint/real/double_precision or json/jsonb. Those still work and
 *  are still selectable — just out of the way. Existing columns on any legacy
 *  type keep rendering (see `getFieldTypeLabel` / `*WithLegacy` helpers). */
export const FIELD_TYPE_GROUPS: FieldTypeGroup[] = [
  {
    label: 'Text',
    options: [
      { value: 'text', label: 'Text' },
      { value: 'textarea', label: 'Long Text' },
      { value: 'rich_text', label: 'Rich Text' },
      { value: 'email', label: 'Email' },
      { value: 'url', label: 'URL' },
      { value: 'phone', label: 'Phone' },
    ],
  },
  {
    label: 'Number',
    options: [
      { value: 'number', label: 'Number' },
      { value: 'decimal', label: 'Decimal' },
      { value: 'currency', label: 'Currency ($)' },
      { value: 'sequence', label: 'Auto-Number' },
    ],
  },
  {
    label: 'Date & Time',
    options: [
      { value: 'date', label: 'Date' },
      { value: 'datetime', label: 'Date & Time' },
      { value: 'time', label: 'Time' },
    ],
  },
  {
    label: 'Choice',
    options: [
      { value: 'boolean', label: 'Checkbox' },
      { value: 'select', label: 'Single Select' },
      { value: 'multi_select', label: 'Multi Select' },
    ],
  },
  {
    // One family: a column that points at something. Pick what it links to
    // here; what it shows and what it fills are set in the field's Link panel.
    label: 'Link',
    options: [
      { value: 'user', label: 'Link → User' },
      { value: 'relation', label: 'Link → Record in a table' },
      { value: 'lookup', label: 'Link → Lookup list' },
    ],
  },
  {
    label: 'Computed',
    options: [
      { value: 'formula', label: 'Formula' },
    ],
  },
  {
    label: 'Media',
    options: [
      { value: 'file', label: 'File Attachment' },
      { value: 'svg', label: 'SVG Image (editable markings)' },
    ],
  },
  {
    label: 'Structured',
    options: [
      { value: 'jsonb', label: 'JSON' },
    ],
  },
  {
    label: 'Advanced',
    options: [
      { value: 'uuid', label: 'UUID' },
      { value: 'bigint', label: 'BigInt (64-bit integer)' },
      { value: 'smallint', label: 'SmallInt (16-bit integer)' },
      { value: 'real', label: 'Real (float32)' },
      { value: 'double_precision', label: 'Double Precision (float64)' },
      { value: 'timestamptz', label: 'Timestamp with Timezone' },
      { value: 'interval', label: 'Interval (duration)' },
      { value: 'json', label: 'JSON (unindexed)' },
      { value: 'inet', label: 'IP Address (inet)' },
      { value: 'cidr', label: 'Network Range (cidr)' },
      { value: 'macaddr', label: 'MAC Address' },
    ],
  },
]

/** Flat list of every type across all groups — used for label lookup and any
 *  surface that wants a plain (ungrouped) option array. */
export const FIELD_TYPES: FieldTypeOption[] = FIELD_TYPE_GROUPS.flatMap((g) => g.options)

/** The table schema editor, DataGrid builder, and Form builder all render the
 *  same unified set. Kept as named exports so call sites read intentionally;
 *  they are the same taxonomy by design (full unification). */
export const TABLE_FIELD_TYPES = FIELD_TYPES
export const OVERRIDE_FIELD_TYPES = FIELD_TYPES

/** Where a field-type picker is being shown. The full taxonomy is offered in
 *  every mode; what differs is which types are *gated* (shown but disabled with
 *  a hint) because they can't be applied in that context:
 *    • `create` — Add column. Nothing gated; everything can be provisioned.
 *    • `edit`   — Edit Field modal (has formula + lookup config panels). Only
 *                 Auto-Number (needs a PG SEQUENCE) and Relation (needs FK
 *                 provisioning the in-place change doesn't do) are gated.
 *    • `inline` — schema-table quick dropdown (no config UI). Everything that
 *                 needs configuration (auto-number, relation, formula, lookup)
 *                 is gated; use Edit Field for those.
 *  The column's CURRENT type is never gated (you can keep it / convert away). */
export type FieldTypeMode = 'create' | 'edit' | 'inline'

const _GATED_BY_MODE: Record<FieldTypeMode, Set<string>> = {
  create: new Set(),
  edit: new Set(['sequence', 'relation']),
  inline: new Set(['sequence', 'relation', 'formula', 'lookup']),
}
const _GATE_HINT: Record<FieldTypeMode, string> = {
  create: '',
  edit: ' — add as a new column',
  inline: ' — use Edit Field',
}

/** Return the field-type groups for a picker in a given `mode`, gating the
 *  types that can't be applied there (disabled + hint) rather than hiding them,
 *  so nothing silently disappears. The column's current type stays enabled, and
 *  a legacy/removed current type is appended in a "Current" group. */
export function fieldTypeGroupsForMode(
  currentValue: string | null | undefined,
  mode: FieldTypeMode,
): FieldTypeGroup[] {
  const gated = _GATED_BY_MODE[mode]
  const hint = _GATE_HINT[mode]
  const groups = FIELD_TYPE_GROUPS.map((g) => ({
    ...g,
    options: g.options.map((t) =>
      gated.has(t.value) && t.value !== currentValue
        ? { value: t.value, label: `${t.label}${hint}`, disabled: true }
        : t,
    ),
  }))
  if (currentValue && !FIELD_TYPES.some((t) => t.value === currentValue)) {
    return [
      ...groups,
      { label: 'Current', options: [{ value: currentValue, label: `${getFieldTypeLabel(currentValue)} — legacy` }] },
    ]
  }
  return groups
}

/** Opaque binary field types we don't surface in the Table Schema view.
 *  Pulled tight to only true binary storage — json/jsonb are now first-
 *  class table types and stay visible. */
export const HIDDEN_FIELD_TYPES = new Set([
  'blob', 'bytea', 'binary',
])

/** For a value pulled from a Field's stored field_type, return the display
 *  label. Falls back to the raw value for legacy types not in TABLE_FIELD_TYPES
 *  (e.g. an old `currency` column kept after the picker was narrowed). */
export function getFieldTypeLabel(value: string): string {
  return FIELD_TYPES.find((t) => t.value === value)?.label ?? value
}

/** Build a table-level field-type dropdown that always includes the current
 *  value, even if it was removed from TABLE_FIELD_TYPES (e.g. a legacy
 *  `currency` column). Without this, the dropdown would show a blank or
 *  the first option, and the user couldn't see/change the field's actual
 *  type. The legacy option is appended with " — legacy" so it's obvious
 *  it's no longer recommended for new fields. */
export function tableFieldTypeOptionsFor(currentValue: string | null | undefined): typeof TABLE_FIELD_TYPES {
  if (!currentValue) return TABLE_FIELD_TYPES
  const inList = TABLE_FIELD_TYPES.some((t) => t.value === currentValue)
  if (inList) return TABLE_FIELD_TYPES
  return [
    ...TABLE_FIELD_TYPES,
    { value: currentValue, label: `${getFieldTypeLabel(currentValue)} — legacy` },
  ]
}

/** System audit columns that store an org-member user id in a plain `text`
 *  column. Their stored type is Postgres `text`, but every surface (table
 *  grid, DataGrid, form) renders them as a User (member name/avatar). Used to
 *  apply that rendering without the column being a `user`-typed field. */
export const USER_ID_SYSTEM_COLUMNS = ['created_by', 'updated_by']

export const RELATIONSHIP_TYPES = [
  { value: 'one_to_one', label: 'One-to-One' },
  { value: 'one_to_many', label: 'One-to-Many' },
  { value: 'many_to_many', label: 'Many-to-Many' },
]

export const BUILTIN_ROLES = ['Viewer', 'Contributor', 'Admin']

export const PAGE_SIZES = [10, 25, 50, 100]
