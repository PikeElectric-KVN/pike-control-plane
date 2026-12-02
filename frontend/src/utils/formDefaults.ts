/**
 * Create-mode defaults for every record form (FormEntryPage, FormPopupModal,
 * the dashboard inline form) — one implementation so the three renderers
 * can't drift apart again.
 *
 * Source of truth is the server: `GET /forms/{id}/default-rules?detailed=1`
 * returns the rule defaults and field defaults the insert pipeline will apply,
 * in precedence order. This module only *previews* them so the user sees the
 * values before saving; anything it can't resolve is filled server-side.
 */
import type { ConditionTree } from '@/api/rules'
import { evaluateConditionTree } from '@/api/rules'
import type { Field } from '@/types/table'
import { resolveDefaultValue, type CurrentUserLike } from '@/utils/defaults'

export interface FormDefaultEntry {
  field: string
  value: string
  source?: 'rule' | 'field'
  rule_id?: string
  condition_json?: ConditionTree | null
}

export interface MemberLike {
  id: string
  email?: string | null
  full_name?: string | null
}

export type AutoFillEntry = NonNullable<Field['auto_populate']>[number]

/** What a user column can copy into other columns. */
export const USER_SOURCE_COLUMNS: ReadonlySet<string> = new Set(['full_name', 'email', 'id'])

function isUserEntry(field: Pick<Field, 'field_type'>, entry: AutoFillEntry): boolean {
  return entry.source === 'user' || (field.field_type === 'user' && !entry.source)
}

/** True when this column stores a user that drives auto-fill. */
export function isUserReference(field: Pick<Field, 'field_type' | 'auto_populate'> | null | undefined): boolean {
  if (!field) return false
  if (field.field_type === 'user') return true
  return (field.auto_populate ?? []).some((e) => e.source === 'user')
}

/**
 * Column-name → value patch for a picked user, from the field's
 * `auto_populate` user entries (e.g. full_name → user_name, email →
 * user_email). Picking "nobody" clears the targets. Mirrors the server's
 * `_apply_reference_auto_fill`, which remains the source of truth.
 */
export function userAutoFillPatch(
  field: Pick<Field, 'field_type' | 'auto_populate'> | null | undefined,
  member: MemberLike | null | undefined,
): Record<string, string> {
  const out: Record<string, string> = {}
  if (!field?.auto_populate?.length) return out
  for (const entry of field.auto_populate) {
    if (!isUserEntry(field, entry) || !entry.target_field_name) continue
    const src = entry.source_column
    let value = ''
    if (member) {
      if (src === 'full_name' || src === 'name') value = (member.full_name || '').trim() || member.email || ''
      else if (src === 'email') value = member.email || ''
      else if (src === 'id') value = member.id
      else continue
    }
    out[entry.target_field_name] = value
  }
  return out
}

/**
 * Values to pre-fill into a create-mode form. Returns a patch keyed like the
 * form's own state (form-field id, or column name — whatever `keyFor`
 * returns), containing only keys that are currently empty.
 *
 * - `entries` come from the default-rules endpoint (rules first, then field
 *   defaults); the first entry that resolves for a column wins.
 * - rule `condition_json` is evaluated against the current values.
 * - when a user column ends up holding the logged-in user, its name/email
 *   targets are filled from the user too.
 */
export function computeCreateDefaults(args: {
  entries: FormDefaultEntry[]
  fields: Field[]
  keyFor: (field: Field) => string | null | undefined
  values: Record<string, string>
  currentUser: CurrentUserLike | null | undefined
}): Record<string, string> {
  const { entries, fields, keyFor, values, currentUser } = args
  const byName = new Map(fields.map((f) => [f.name.toLowerCase(), f]))
  const byId = new Map(fields.map((f) => [f.id, f]))
  const patch: Record<string, string> = {}
  const decided = new Set<string>()

  const current = (f: Field): string => {
    const key = keyFor(f)
    if (!key) return ''
    return patch[key] ?? values[key] ?? ''
  }
  // Condition trees reference fields by id or column name; offer both.
  const conditionValues = (): Record<string, string> => {
    const out: Record<string, string> = {}
    for (const f of fields) {
      const v = current(f)
      out[f.id] = v
      out[f.name] = v
    }
    return out
  }
  const record = (): Record<string, string> => {
    const out: Record<string, string> = {}
    for (const f of fields) out[f.name] = current(f)
    return out
  }

  for (const entry of entries) {
    const field = byName.get(String(entry.field).toLowerCase()) ?? byId.get(entry.field)
    if (!field) continue
    const key = keyFor(field)
    if (!key || decided.has(key)) continue
    if ((values[key] ?? '') !== '') { decided.add(key); continue }
    if (entry.condition_json && !evaluateConditionTree(entry.condition_json, conditionValues())) continue
    const resolved = resolveDefaultValue(entry.value, { currentUser, record: record() })
    if (resolved == null || resolved === '') continue
    patch[key] = resolved
    decided.add(key)
  }

  // Dependent fields of a defaulted user column (user_id → user_name/email).
  if (currentUser?.id) {
    for (const field of fields) {
      if (!isUserReference(field)) continue
      if (current(field) !== currentUser.id) continue
      const fill = userAutoFillPatch(field, { id: currentUser.id, email: currentUser.email, full_name: currentUser.full_name })
      for (const [colName, v] of Object.entries(fill)) {
        const target = byName.get(colName.toLowerCase())
        const key = target ? keyFor(target) : null
        if (!key || !v || (values[key] ?? '') !== '' || patch[key]) continue
        patch[key] = v
      }
    }
  }
  return patch
}
