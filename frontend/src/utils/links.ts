/**
 * Links — a column that points at a user, a record in another table, or an
 * option of a lookup list. Frontend mirror of backend/app/services/link_service.py.
 *
 * Everything about a link lives on the FIELD (tables are shared by every app
 * in the org, so a link behaves the same everywhere):
 *   - what it links to: field_type 'user' / 'lookup' (+ formula = lookup id) /
 *     related_table_id, or `link_config.kind` on a text/uuid column
 *   - how it shows:     link_config.display_field (table links)
 *   - what it fills:    auto_populate [{source_column, target_field_name}]
 *
 * The server applies fills on every write; `linkFillPatch` only previews them
 * so the user sees the copied values the moment they pick.
 */
import type { Field } from '@/types/table'

export type LinkKind = 'user' | 'table' | 'lookup'

export interface LinkInfo {
  kind: LinkKind
  /** table id (table links) or lookup id (lookup links) */
  targetId: string | null
  displayField: string | null
}

type FieldLike = Pick<Field, 'field_type' | 'formula' | 'related_table_id' | 'link_config' | 'auto_populate'>

export function linkOf(field: Partial<FieldLike> | null | undefined): LinkInfo | null {
  if (!field) return null
  const cfg = field.link_config ?? {}
  const display = cfg.display_field || null
  if (field.field_type === 'user') return { kind: 'user', targetId: null, displayField: display }
  if (field.field_type === 'lookup' && field.formula) return { kind: 'lookup', targetId: field.formula, displayField: display }
  if (field.related_table_id) return { kind: 'table', targetId: field.related_table_id, displayField: display }
  if (cfg.kind === 'user') return { kind: 'user', targetId: null, displayField: display }
  if (cfg.kind === 'lookup' && cfg.lookup_id) return { kind: 'lookup', targetId: cfg.lookup_id, displayField: display }
  if (cfg.kind === 'table' && cfg.table_id) return { kind: 'table', targetId: cfg.table_id, displayField: display }
  // Phase-1 config: a text column whose fills say source 'user'.
  if ((field.auto_populate ?? []).some((e) => e.source === 'user')) return { kind: 'user', targetId: null, displayField: display }
  return null
}

/**
 * The field as renderers should see it: a text/uuid column linked via
 * `link_config` is presented exactly like a native user / lookup / relation
 * column, so every grid, form and table view shows the right picker without
 * per-grid overrides. Only for rendering — never send it back to the API.
 */
export function asRenderedField<F extends FieldLike>(field: F): F {
  if (field.field_type === 'user' || field.field_type === 'lookup' || field.related_table_id) return field
  const link = linkOf(field)
  if (!link) return field
  if (link.kind === 'user') return { ...field, field_type: 'user' as F['field_type'] }
  if (link.kind === 'lookup') return { ...field, field_type: 'lookup' as F['field_type'], formula: link.targetId }
  return { ...field, related_table_id: link.targetId }
}

/** Entries of the field's fill map that apply to its link. */
export function fillEntriesOf(field: Partial<FieldLike> | null | undefined) {
  const link = linkOf(field)
  if (!link) return []
  return (field?.auto_populate ?? []).filter(
    (e) => e.source_column && e.target_field_name && (!e.source || e.source === link.kind),
  )
}

export interface PickedLookupOption {
  value: string
  label?: string | null
  extras?: Record<string, unknown> | null
}

/**
 * Column-name → value patch previewing the server's fill for a pick.
 * `picked` is the user (id/email/full_name), the lookup option, or the linked
 * record, matching the field's link kind. Picking nothing clears the targets.
 */
export function linkFillPatch(
  field: Partial<FieldLike> | null | undefined,
  picked: Record<string, unknown> | PickedLookupOption | null | undefined,
): Record<string, string> {
  const link = linkOf(field)
  const out: Record<string, string> = {}
  if (!link) return out
  for (const entry of fillEntriesOf(field)) {
    const src = entry.source_column
    let v: unknown = ''
    if (picked) {
      if (link.kind === 'user') {
        const u = picked as Record<string, unknown>
        v = src === 'full_name' || src === 'name'
          ? (String(u.full_name ?? '').trim() || u.email)
          : u[src]
      } else if (link.kind === 'lookup') {
        const o = picked as PickedLookupOption
        v = src === 'value' ? o.value : src === 'label' ? o.label : o.extras?.[src]
      } else {
        const r = picked as Record<string, unknown>
        v = r[src] ?? r[src.toLowerCase()]
      }
    }
    out[entry.target_field_name] = v == null ? '' : String(v)
  }
  return out
}

export const LINK_KIND_LABEL: Record<LinkKind, string> = {
  user: 'User',
  table: 'Record in a table',
  lookup: 'Lookup list',
}

/** `asRenderedField` over a table's fields — use as a react-query `select`
 *  on render surfaces (forms, widgets). */
export function renderedTable<T extends { fields: Field[] }>(table: T): T {
  return { ...table, fields: table.fields.map(asRenderedField) }
}

/** `field_type_override` values that mean "lock it", not a render type. Older
 *  builders (and the AI builder before it could set `is_readonly`) wrote these;
 *  the server now normalises them to the flag. */
const READONLY_OVERRIDES = new Set(['readonly', 'read_only', 'read-only', 'locked'])

/**
 * How a form shows one field — shared by every form renderer so they agree:
 *   type     — the override when it's a real render type, else the column's
 *   readonly — form-field / column read-only, the caller's ROLE lock
 *              (restricted_readonly), system and auto-number columns
 *   overridden — true when a real type override is in effect (then link
 *              columns don't auto-render as pickers)
 */
export function formFieldView(
  ff: { field_type_override?: string | null; is_readonly?: boolean | null },
  tableField: Field | undefined,
): { type: string; readonly: boolean; overridden: boolean } {
  const ov = (ff.field_type_override ?? '').trim()
  const lockOverride = !!ov && READONLY_OVERRIDES.has(ov.toLowerCase())
  const overridden = !!ov && !lockOverride
  const type = overridden ? ov : (tableField?.field_type ?? 'text')
  const readonly = !!ff.is_readonly || lockOverride || !!tableField?.is_readonly
    || !!tableField?.restricted_readonly || !!tableField?.is_system
    || tableField?.field_type === 'sequence' || type === 'sequence'
  return { type, readonly, overridden }
}
