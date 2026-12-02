export type FieldType =
  | 'text'
  | 'number'
  | 'currency'
  | 'sequence'
  | 'date'
  | 'datetime'
  | 'boolean'
  | 'select'
  | 'multi_select'
  | 'file'
  | 'svg'
  | 'url'
  | 'email'
  | 'phone'
  | 'rich_text'
  | 'lookup'
  | 'relation'
  | 'formula'
  | 'user'
  | 'uuid'

export interface Field {
  id: string
  table_id: string
  name: string
  label: string | null
  field_type: FieldType
  is_required: boolean
  is_unique: boolean
  is_indexed: boolean
  /** User-defined read-only flag. Blocks edits from interactive surfaces
   *  (table grid, form, child cell). Workflows and imports still write. */
  is_readonly?: boolean
  is_system: boolean
  is_primary_key: boolean
  formula: string | null
  related_table_id: string | null
  linked_form_id: string | null
  display_order: number
  /** Default value applied at record-create. Literal or token: {{today}}, {{now}}, {{current_user}}, {{uuid}}. */
  default_value?: string | null
  /** "Also fill" rules. Lookup fields copy a column of the picked option
   *  (value / label / extra); user fields — `field_type: 'user'`, or entries
   *  with `source: 'user'` on a text column — copy the picked user's
   *  `id` / `full_name` / `email`. Applied server-side on create/update
   *  (snapshot: never overwrites a value the caller sent). */
  auto_populate?: Array<{ source_column: string; target_field_name: string; source?: 'lookup' | 'user' | 'table' | null }> | null
  /** What a text/uuid column links to, plus link display settings — see
   *  utils/links.ts. A user/lookup field_type or related_table_id takes
   *  precedence for kind and target. */
  link_config?: {
    kind?: 'user' | 'table' | 'lookup' | null
    table_id?: string | null
    lookup_id?: string | null
    display_field?: string | null
  } | null
  /** Display format hint for formula fields. One of 'currency' | 'percent' |
   *  'number' | 'date' | 'datetime'. NULL = plain text. Ignored for other
   *  field types (their `field_type` already controls display). */
  result_format?: string | null
  /** Init config for `sequence` (auto-number) fields. Backing PG sequence
   *  starts from `start` and steps by `increment`; values stored on records
   *  are formatted as `{prefix}{counter}` (e.g. "INV-1000"). */
  sequence_config?: { prefix?: string; start?: number; increment?: number } | null
  /** Per-column attachment storage for `file`/`svg` fields: "blob" uploads to
   *  Azure Blob and stores a `pikeblob:` ref; null/undefined = embedded. */
  attachment_storage?: 'blob' | 'embedded' | null
  /** Role field-security (server-computed for the caller's role). When true the
   *  field is hidden for this role: data surfaces render its value as ***** and
   *  lock the cell. Authoring surfaces (data-grid builder) ignore this. */
  restricted_hidden?: boolean
  /** Role field-security: field is read-only for this role. Data surfaces show
   *  the real value but block edits. Authoring surfaces ignore this. */
  restricted_readonly?: boolean
  created_at: string
  updated_at: string
}

export interface Table {
  id: string
  /** The only scope a table has. No app owns a table — every app in the org
   *  can reference, alter and export every table in it. */
  org_id: string
  name: string
  display_name: string | null
  description: string | null
  /** Title column — names records on record pages, breadcrumbs and link
   *  labels. null = automatic (a name/title column, else the first text one). */
  display_field?: string | null
  physical_table_name: string
  /** Always false — kept so the designer canvas keeps compiling against an
   *  unchanged shape. Nothing is "linked" any more: tables have no owning app,
   *  so every table on the canvas is equally this app's. */
  is_linked?: boolean
  /** Set when this is a READ-ONLY copy of a table another org shares
   *  (see docs/shared-tables.md). Nothing in this org writes to it. */
  share_subscription_id?: string | null
  replica?: ReplicaInfo | null
  fields: Field[]
  created_at: string
  updated_at: string
}

export interface ReplicaInfo {
  subscription_id: string
  share_name: string
  provider_org_name: string | null
  status: 'active' | 'revoked' | 'ended' | 'pending' | 'rejected'
  last_synced_at: string | null
  last_error: string | null
}

export interface OrgTable {
  id: string
  name: string
}

export interface TableRelationship {
  id: string
  app_id: string
  from_table_id: string
  to_table_id: string
  from_field_id: string | null
  to_field_id: string | null
  relationship_type: 'one_to_one' | 'one_to_many' | 'many_to_one' | 'many_to_many'
  fk_column_name: string | null
  junction_table_name: string | null
  canvas_x: number
  canvas_y: number
  created_at: string
  updated_at: string
}

export interface TableRecord {
  id: string
  [key: string]: unknown
}
