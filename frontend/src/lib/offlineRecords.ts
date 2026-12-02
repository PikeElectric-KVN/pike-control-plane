/**
 * offlineRecords — the shared offline data layer for the published portal's
 * table-backed widgets (table, data-grid, kanban, schedule, map, timesheet,
 * count, form).
 *
 * It has three responsibilities:
 *
 *  1. CORPUS CACHE — one cached array of records per table, keyed by
 *     `corpusQueryKey(tableId)`. The prewarm fills it on the first online visit
 *     (up to CORPUS_LIMIT rows) and persists it to IndexedDB, so the data
 *     survives an offline reload.
 *
 *  2. CLIENT-SIDE RESOLVER — `resolveRecords()` reproduces the server's
 *     `GET /tables/{id}/records` semantics (single-column filter, substring
 *     search, sort, offset/limit pagination) over the cached corpus, returning
 *     the same PaginatedResponse shape callers already expect. This is what lets
 *     a widget paginate/sort/search offline instead of erroring.
 *
 *  3. OFFLINE-AWARE WRITES — `offlineCreate/Update/DeleteRecord()` try the
 *     network first; on a network failure (or when already offline) they queue
 *     the write to the existing IndexedDB outbox (replayed on reconnect by
 *     PublishedPWAController) and optimistically patch the cached corpus so the
 *     UI updates immediately.
 *
 * Server-computed concerns (reports, view-mode SQL, global cross-table search,
 * formula/rollup fields, AI) are intentionally OUT OF SCOPE — they can't be
 * reproduced client-side. Offline writes save raw column values only; any
 * server-side formula recompute happens at sync time, not before.
 */
import { useAppStore } from '@/store/appStore'
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import type { PaginatedResponse } from '@/api/client'
import type { TableRecord } from '@/types'
import { tablesApi } from '@/api/tables'
import { enqueueWrite } from '@/lib/publishedWriteOutbox'
import { useOnlineStatus } from '@/hooks/useOnlineStatus'
import { useAutoRefresh } from '@/lib/widgetRefresh'

// Per-request page size for pulling a table's rows. The backend records
// endpoint caps `limit` at 2000 (records.py: limit le=2000), so this is the
// max a single request may ask for; the offline corpus paginates in chunks of
// this size to fetch ALL rows (no total-row cap). Non-offline callers that pass
// this as a one-shot `limit` still get up to 2000 rows in a single request.
export const CORPUS_LIMIT = 2000

// Safety ceiling for the offline corpus so a pathologically large table can't
// exhaust device storage / memory during prewarm. Set high enough to cover
// realistic offline datasets; raise if a legitimate table exceeds it. Pass
// Infinity to disable. Tables beyond this are flagged `capped` in the sync UI.
export const CORPUS_MAX_ROWS = 50_000

/** Stable query key for a table's offline corpus. Shared by the prewarm
 *  (writer) and every widget (reader) so both agree where the rows live. */
export function corpusQueryKey(tableId: string): unknown[] {
  return ['offline-corpus', tableId]
}

/** Params accepted by the resolver — a subset of tablesApi.listRecords params,
 *  matching what the table-backed widgets actually pass. */
export interface ResolveParams {
  page?: number
  page_size?: number
  filter_col?: string
  filter_val?: string
  search?: string
  sort_col?: string
  sort_dir?: 'asc' | 'desc'
}

/** Compare two cell values for sorting. Numbers sort numerically; everything
 *  else by case-insensitive string. Nullish sorts last. */
function compareCells(a: unknown, b: unknown): number {
  const an = a == null || a === ''
  const bn = b == null || b === ''
  if (an && bn) return 0
  if (an) return 1
  if (bn) return -1
  const na = Number(a)
  const nb = Number(b)
  if (!Number.isNaN(na) && !Number.isNaN(nb)) return na - nb
  return String(a).toLowerCase().localeCompare(String(b).toLowerCase())
}

/**
 * Reproduce `GET /tables/{id}/records` over a cached corpus. Returns the same
 * PaginatedResponse<TableRecord> shape the API returns so widgets can swap it in
 * without changing their render code.
 *
 * Search matches a case-insensitive substring across ALL column values (the
 * server is fuzzier, but this is a faithful-enough offline approximation).
 */
export function resolveRecords(
  corpus: ReadonlyArray<Record<string, unknown>>,
  params: ResolveParams = {},
): PaginatedResponse<TableRecord> {
  const pageSize = params.page_size ?? 25
  const page = params.page ?? 1

  let rows = corpus

  // Single-column exact filter (filter_col/filter_val) — matches the server's
  // one-filter-column contract used by parent-scoped grids and column filters.
  if (params.filter_col && params.filter_val != null && params.filter_val !== '') {
    const col = params.filter_col
    const val = String(params.filter_val).toLowerCase()
    rows = rows.filter((r) => String(r[col] ?? '').toLowerCase() === val)
  }

  // Global substring search across all columns.
  if (params.search && params.search.trim()) {
    const q = params.search.trim().toLowerCase()
    rows = rows.filter((r) =>
      Object.values(r).some((v) => v != null && String(v).toLowerCase().includes(q)),
    )
  }

  // Sort.
  if (params.sort_col) {
    const col = params.sort_col
    const dir = params.sort_dir === 'desc' ? -1 : 1
    rows = [...rows].sort((a, b) => dir * compareCells(a[col], b[col]))
  }

  const total = rows.length
  const offset = (page - 1) * pageSize
  const items = rows.slice(offset, offset + pageSize) as TableRecord[]

  return {
    items,
    total,
    page,
    page_size: pageSize,
    pages: Math.max(1, Math.ceil(total / pageSize)),
  }
}

/** Read the cached corpus for a table from the QueryClient (no fetch). */
export function getCorpus(qc: QueryClient, tableId: string): TableRecord[] {
  return qc.getQueryData<TableRecord[]>(corpusQueryKey(tableId)) ?? []
}

/**
 * Drop every cached table corpus so the next sync does a fresh full pull for
 * each table (rather than an incremental delta). This is the "full reconcile"
 * primitive: it clears the incremental watermark, so rows that silently left
 * the user's scope (e.g. an RLS row-filter change, which emits no tombstone)
 * are dropped instead of lingering. Also removes the legacy ['all-records', …]
 * mirror keys so widgets re-read from the refreshed corpus.
 */
export function clearAllCorpora(qc: QueryClient): void {
  qc.removeQueries({ queryKey: ['offline-corpus'] })
  qc.removeQueries({ queryKey: ['all-records'] })
}

/** The newest `updated_at` across a set of rows, as an ISO string, or null when
 *  none of the rows carry a usable timestamp. This is the incremental-sync
 *  watermark: "the newest row I already have cached". Using the data's own max
 *  timestamp (not the client clock) sidesteps client/server clock skew. */
export function maxUpdatedAt(rows: ReadonlyArray<Record<string, unknown>>): string | null {
  let max: string | null = null
  for (const r of rows) {
    const v = r['updated_at']
    if (typeof v !== 'string' || !v) continue
    if (max === null || v > max) max = v
  }
  return max
}

/**
 * Merge a batch of changed rows and a set of deleted ids into the cached
 * corpus, in place (returns the new array). Changed rows replace any existing
 * row with the same id (by string compare) and are otherwise appended; deleted
 * ids are removed. Order is preserved for untouched rows; new rows go to the
 * front to match the create path's "newest first" convention.
 */
export function mergeCorpus(
  existing: ReadonlyArray<TableRecord>,
  changed: ReadonlyArray<TableRecord>,
  deletedIds: ReadonlyArray<string> = [],
): TableRecord[] {
  const changedById = new Map(changed.map((r) => [String(r.id), r]))
  const deleted = new Set(deletedIds.map(String))

  const merged: TableRecord[] = []
  for (const row of existing) {
    const id = String(row.id)
    if (deleted.has(id)) continue          // dropped server-side
    const updated = changedById.get(id)
    if (updated) {
      merged.push(updated)                 // replace with fresh copy
      changedById.delete(id)               // consumed — don't re-add below
    } else {
      merged.push(row)
    }
  }
  // Any changed rows not matching an existing id are brand-new — prepend them.
  const newRows = [...changedById.values()].filter((r) => !deleted.has(String(r.id)))
  return newRows.length ? [...newRows, ...merged] : merged
}

/**
 * Incrementally refresh a table's offline corpus: pull only rows changed since
 * the newest cached row plus deletions, then merge into the cache. Falls back
 * to a full reload when there's no existing corpus (nothing to delta against).
 *
 * Returns the resulting row count. Best-effort: the caller decides how to react
 * to a throw (the full-reload prewarm remains the safety net).
 */
export async function syncCorpusIncremental(
  qc: QueryClient,
  orgId: string,
  tableId: string,
): Promise<number> {
  const existing = getCorpus(qc, tableId)
  const since = maxUpdatedAt(existing)

  // Cold cache (or rows lack updated_at) → full pull; there's no delta baseline.
  // Paginate through ALL rows (2000/request) up to the safety ceiling.
  if (existing.length === 0 || !since) {
    const rows = (await tablesApi.listEveryRecord(orgId, tableId, {
      pageSize: CORPUS_LIMIT,
      maxRows: CORPUS_MAX_ROWS,
    })) as TableRecord[]
    qc.setQueryData<TableRecord[]>(corpusQueryKey(tableId), rows)
    qc.setQueryData(['all-records', tableId, null], { items: rows, total: rows.length })
    return rows.length
  }

  const [changed, deletedIds] = await Promise.all([
    tablesApi.listEveryRecord(orgId, tableId, {
      pageSize: CORPUS_LIMIT,
      updatedSince: since,
      maxRows: CORPUS_MAX_ROWS,
    }) as Promise<TableRecord[]>,
    tablesApi.listTombstones(orgId, tableId, since),
  ])

  const merged = mergeCorpus(existing, changed, deletedIds)
  qc.setQueryData<TableRecord[]>(corpusQueryKey(tableId), merged)
  qc.setQueryData(['all-records', tableId, null], { items: merged, total: merged.length })
  return merged.length
}

/** Patch the cached corpus after an optimistic write so reads reflect it. */
function patchCorpus(
  qc: QueryClient,
  tableId: string,
  mutate: (rows: TableRecord[]) => TableRecord[],
): void {
  qc.setQueryData<TableRecord[]>(corpusQueryKey(tableId), (old) => mutate(old ?? []))
}

/** True for an Axios/network error meaning "couldn't reach the server". */
function isNetworkError(err: unknown): boolean {
  const e = err as { code?: string; response?: unknown }
  return !e?.response && (
    e?.code === 'ERR_NETWORK' ||
    e?.code === 'ECONNABORTED' ||
    (typeof navigator !== 'undefined' && navigator.onLine === false)
  )
}

/** Queue writes for later only when the current app has offline turned on
 *  (App settings → Offline). Otherwise a failed write must surface as an error
 *  — queuing it showed "you're offline" for apps that never enabled offline. */
export function offlineWritesAllowed(): boolean {
  return !!useAppStore.getState().currentApp?.config?.offline_enabled
}

/** A synthetic id for a record created offline (before the server assigns one).
 *  Prefixed so callers can tell it apart from a real id if needed. */
function tempId(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return `offline-${crypto.randomUUID()}`
  return `offline-${Date.now()}-${Math.round(Math.random() * 1e9)}`
}

export interface OfflineWriteResult {
  /** The record as applied locally (with a temp id for offline creates). */
  record: TableRecord
  /** True when the write was queued for later sync rather than committed now. */
  queued: boolean
}

/**
 * Create a record: network-first, falling back to the outbox + optimistic
 * corpus insert when offline.
 */
export async function offlineCreateRecord(
  qc: QueryClient,
  orgId: string,
  tableId: string,
  data: Record<string, unknown>,
): Promise<OfflineWriteResult> {
  try {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      throw { code: 'ERR_NETWORK' }
    }
    const record = (await tablesApi.createRecord(orgId, tableId, data)) as TableRecord
    patchCorpus(qc, tableId, (rows) => [record, ...rows])
    return { record, queued: false }
  } catch (err) {
    if (!isNetworkError(err) || !offlineWritesAllowed()) throw err
    await enqueueWrite({ method: 'createRecord', orgId, tableId, data })
    const record: TableRecord = { id: tempId(), ...data }
    patchCorpus(qc, tableId, (rows) => [record, ...rows])
    return { record, queued: true }
  }
}

/**
 * Update a record: network-first, falling back to the outbox + optimistic
 * corpus patch when offline.
 */
export async function offlineUpdateRecord(
  qc: QueryClient,
  orgId: string,
  tableId: string,
  recordId: string,
  data: Record<string, unknown>,
): Promise<OfflineWriteResult> {
  try {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      throw { code: 'ERR_NETWORK' }
    }
    const record = (await tablesApi.updateRecord(orgId, tableId, recordId, data)) as TableRecord
    patchCorpus(qc, tableId, (rows) => rows.map((r) => (String(r.id) === recordId ? { ...r, ...record } : r)))
    return { record, queued: false }
  } catch (err) {
    if (!isNetworkError(err) || !offlineWritesAllowed()) throw err
    await enqueueWrite({ method: 'updateRecord', orgId, tableId, recordId, data })
    let record: TableRecord = { id: recordId, ...data }
    patchCorpus(qc, tableId, (rows) =>
      rows.map((r) => {
        if (String(r.id) !== recordId) return r
        record = { ...r, ...data }
        return record
      }),
    )
    return { record, queued: true }
  }
}

/**
 * Delete a record: network-first, falling back to the outbox + optimistic
 * corpus removal when offline.
 */
export async function offlineDeleteRecord(
  qc: QueryClient,
  orgId: string,
  tableId: string,
  recordId: string,
): Promise<{ queued: boolean }> {
  try {
    if (typeof navigator !== 'undefined' && navigator.onLine === false) {
      throw { code: 'ERR_NETWORK' }
    }
    await tablesApi.deleteRecord(orgId, tableId, recordId)
    patchCorpus(qc, tableId, (rows) => rows.filter((r) => String(r.id) !== recordId))
    return { queued: false }
  } catch (err) {
    if (!isNetworkError(err) || !offlineWritesAllowed()) throw err
    await enqueueWrite({ method: 'deleteRecord', orgId, tableId, recordId })
    patchCorpus(qc, tableId, (rows) => rows.filter((r) => String(r.id) !== recordId))
    return { queued: true }
  }
}

/**
 * Shared hook for the "load ALL rows of a table" pattern used by the kanban,
 * schedule, map, timesheet and chart widgets (queryKey ['all-records', id, …]).
 * Online it fetches a large page from the server (honoring the global filter's
 * scope_chain); offline it serves the prewarmed corpus instead of throwing.
 *
 * The offline path ignores the global filter (scope_chain) — the corpus is the
 * unscoped table, so offline these widgets show all cached rows.
 *
 * Returns the records array directly (these widgets only need `.items`).
 */
export function useAllRecordsOfflineAware(
  orgId: string,
  tableId: string | undefined,
  opts: { pageSize?: number; scopeChain?: unknown; enabled?: boolean } = {},
): { records: TableRecord[]; isLoading: boolean } {
  const qc = useQueryClient()
  const isOnline = useOnlineStatus()
  const pageSize = opts.pageSize ?? CORPUS_LIMIT
  const enabled = (opts.enabled ?? true) && !!tableId

  const { data, isLoading } = useQuery({
    queryKey: ['all-records', tableId, isOnline ? (opts.scopeChain ?? null) : 'offline'],
    queryFn: async () => {
      if (!isOnline) {
        // Prefer the prewarmed corpus (all rows). If it's somehow missing,
        // paginate a full pull rather than a single capped request.
        const corpus = qc.getQueryData<TableRecord[]>(corpusQueryKey(tableId!))
          ?? (await tablesApi.listEveryRecord(orgId, tableId!, {
            pageSize: CORPUS_LIMIT,
            maxRows: CORPUS_MAX_ROWS,
          })) as TableRecord[]
        return { items: corpus, total: corpus.length }
      }
      const res = await tablesApi.listRecords(orgId, tableId!, {
        page_size: pageSize,
        scope_chain: (opts.scopeChain as never) ?? undefined,
      })
      return { items: res.items as TableRecord[], total: res.total }
    },
    enabled,
    staleTime: 15_000,
    // `config.refresh_seconds` on a dashboard widget. Outside a widget the
    // context is empty and this is `false` — i.e. unchanged for every other
    // caller. See lib/widgetRefresh.
    ...useAutoRefresh(),
  })

  return { records: data?.items ?? [], isLoading: enabled && isLoading }
}
