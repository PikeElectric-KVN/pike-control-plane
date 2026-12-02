/**
 * One vocabulary for "carry something across a page navigation".
 *
 * Three conventions grew up independently and could not see each other:
 *   `?record=<id>`                  a single record (recordTarget.ts → a form
 *                                   widget with `record_source: 'url'`)
 *   `?filters=…&filter_table=…`     a selection (WidgetDrillButton)
 *   `?pp=<json>`                    Pike.navigate's params bag (AI pages)
 *
 * So an AI page could hand a record to another AI page and a standard page
 * could hand one to a standard page, but neither direction crossed. These two
 * helpers are the bridge: reserved keys travel as their own native params (so
 * standard widgets read them) AND come back out in `Pike.params()` (so custom
 * pages read them), with everything else still riding in `pp`.
 *
 * Reserved keys also stay out of the `PIKE_PARAMS_MAX_CHARS` budget, which is
 * the other reason not to bury a filter set inside the JSON.
 */
import { FILTER_PARAM, FILTER_TABLE_PARAM, decodeFilterParam } from '@/utils/crossFilter'
import { PIKE_PARAMS_MAX_CHARS, parsePikeParams } from '@/components/custom-page/pikeParams'
import type { ColumnFilter } from '@/types/savedView'

/** Search-param name carrying a single record id. */
export const RECORD_PARAM = 'record'

/** Param keys with a native URL form; everything else goes into `pp`. */
export const RESERVED_NAV_KEYS = ['record', 'filters', 'table'] as const

/**
 * Shell → page. Everything the destination page should see in `Pike.params()`,
 * whether it arrived as `pp` or as a native param.
 */
export function pageParamsFromUrl(search: URLSearchParams): Record<string, unknown> | null {
  const out: Record<string, unknown> = { ...(parsePikeParams(search.get('pp')) ?? {}) }

  const record = search.get(RECORD_PARAM)
  if (record) out.record = record

  const filters = decodeFilterParam(search.get(FILTER_PARAM))
  if (filters.length) out.filters = filters

  const table = search.get(FILTER_TABLE_PARAM)
  if (table) out.table = table

  return Object.keys(out).length ? out : null
}

/**
 * Page → URL. Builds the query for a `Pike.navigate`, splitting the reserved
 * keys out into native params.
 *
 * `tableId` is the resolved id for `params.table` (the caller may have named a
 * table rather than identified it), and is only used to tag the filter set.
 */
export function encodeNavQuery(
  params: Record<string, unknown> | null | undefined,
  tableId?: string | null,
): string {
  if (!params) return ''
  const q = new URLSearchParams()
  const rest: Record<string, unknown> = {}

  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue
    if (key === 'record') { q.set(RECORD_PARAM, String(value)); continue }
    if (key === 'filters') {
      const filters = value as ColumnFilter[]
      if (Array.isArray(filters) && filters.length) q.set(FILTER_PARAM, JSON.stringify(filters))
      continue
    }
    // `table` alone says nothing — it exists to tag a filter set, so it only
    // travels when there is one.
    if (key === 'table') continue
    rest[key] = value
  }

  const table = tableId ?? (typeof params.table === 'string' ? params.table : null)
  if (table && q.has(FILTER_PARAM)) q.set(FILTER_TABLE_PARAM, table)

  if (Object.keys(rest).length) q.set('pp', JSON.stringify(rest))

  const qs = q.toString()
  return qs ? `?${qs}` : ''
}

/** Serialized size of the part that would ride in `pp`, for the size check. */
export function ppPayloadSize(params: Record<string, unknown>): number {
  const rest = Object.fromEntries(
    Object.entries(params).filter(([k]) => !(RESERVED_NAV_KEYS as readonly string[]).includes(k)),
  )
  return Object.keys(rest).length ? JSON.stringify(rest).length : 0
}

export { PIKE_PARAMS_MAX_CHARS }
