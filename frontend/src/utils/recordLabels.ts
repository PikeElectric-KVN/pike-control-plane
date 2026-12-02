/**
 * Record names (link cells, record-page titles, breadcrumbs) — batched.
 *
 * Every link cell asks for one label; asking the server per cell would mean a
 * request per row. `loadRecordLabel` queues ids for a tick and fetches each
 * (table, display column) group in one `GET /tables/{id}/records/labels`.
 * Use it as a react-query `queryFn` keyed by ['record-label', tableId, id, field].
 */
import { tablesApi } from '@/api/tables'
import type { Field, Table } from '@/types/table'

type Waiter = { resolve: (label: string | null) => void; reject: (e: unknown) => void }
const queues = new Map<string, Map<string, Waiter[]>>()
let scheduled = false

function flush() {
  scheduled = false
  const batches = [...queues.entries()]
  queues.clear()
  for (const [key, byId] of batches) {
    const [tableId, field] = key.split('\u0000')
    const ids = [...byId.keys()]
    for (let i = 0; i < ids.length; i += 400) {
      const chunk = ids.slice(i, i + 400)
      tablesApi.recordLabels(tableId, chunk, field || null).then(
        (labels) => chunk.forEach((id) => byId.get(id)!.forEach((w) => w.resolve(labels[id] ?? null))),
        (err) => chunk.forEach((id) => byId.get(id)!.forEach((w) => w.reject(err))),
      )
    }
  }
}

export function loadRecordLabel(tableId: string, recordId: string, field?: string | null): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const key = `${tableId}\u0000${field ?? ''}`
    const byId = queues.get(key) ?? new Map<string, Waiter[]>()
    queues.set(key, byId)
    const waiters = byId.get(recordId) ?? []
    waiters.push({ resolve, reject })
    byId.set(recordId, waiters)
    if (!scheduled) {
      scheduled = true
      setTimeout(flush, 10)
    }
  })
}

/** URL of a record's page. Org-level when there's no app in context. */
export function recordPagePath(orgId: string, appId: string | null | undefined, tableId: string, recordId: string): string {
  return appId
    ? `/orgs/${orgId}/apps/${appId}/tables/${tableId}/records/${recordId}`
    : `/orgs/${orgId}/tables/${tableId}/records/${recordId}`
}

// ── A record's title, as the server names it ─────────────────────────────────
// Mirrors RecordService.title_column so the record switcher, a record page's
// header and the server's link labels name a record by the same column.

const TITLE_TYPES = new Set([
  'text', 'email', 'url', 'phone', 'textarea', 'string', 'varchar',
  'long_text', 'rich_text', 'select', 'sequence', 'lookup',
])
const TITLE_NAMES = ['name', 'title', 'full_name', 'label', 'subject', 'code', 'number']

/** A column that holds another record's id — an FK made by a relationship,
 *  a link, a uuid. Its value is a UUID nobody recognises, so it never names
 *  a record. */
export function isIdColumn(f: Pick<Field, 'field_type' | 'related_table_id' | 'is_primary_key'>): boolean {
  return f.is_primary_key || f.field_type === 'uuid' || f.field_type === 'relation' || !!f.related_table_id
}

/** The column that names a record: the table's title column, else one called
 *  name/title/…, else the first text-like column. Never an id column. */
export function titleColumn(table: Pick<Table, 'fields' | 'display_field'> | null | undefined): Field | null {
  if (!table) return null
  const cols = table.fields
    .filter((f) => !f.is_system && !f.is_primary_key)
    .sort((a, b) => a.display_order - b.display_order)
  const chosen = (table.display_field ?? '').toLowerCase()
  const picked = chosen ? cols.find((f) => f.name.toLowerCase() === chosen) : undefined
  if (picked) return picked
  const texty = cols.filter((f) => TITLE_TYPES.has(f.field_type) && !isIdColumn(f))
  for (const name of TITLE_NAMES) {
    const hit = texty.find((f) => f.name.toLowerCase() === name)
    if (hit) return hit
  }
  return texty[0] ?? null
}
