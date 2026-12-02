/**
 * publishedWriteOutbox — a tiny FIFO queue, persisted in IndexedDB, for writes
 * issued by custom-page iframes (Pike.createRecord/updateRecord/deleteRecord)
 * while the published portal is offline.
 *
 * Those writes do NOT go through TanStack Query's useMutation (they arrive over
 * postMessage and are serviced by CustomPageFrame.handleCall), so they can't
 * ride TanStack's mutation pause/resume. This outbox fills that gap: when a
 * write fails because the network is down, it is appended here and replayed —
 * in order — once connectivity returns.
 *
 * Ordering: entries replay sequentially (one await at a time) so a create
 * followed by an update on the same record applies in the order the user made
 * them. Terminal server rejections (404/409/4xx) drop the entry; network
 * failures keep it for the next reconnect (up to MAX_ATTEMPTS).
 */
import { get, set, del } from 'idb-keyval'
import { tablesApi } from '@/api/tables'

const OUTBOX_KEY = 'pike-write-outbox-v1'
const MAX_ATTEMPTS = 5

export type OutboxMethod = 'createRecord' | 'updateRecord' | 'deleteRecord'

export interface OutboxEntry {
  id: string
  method: OutboxMethod
  orgId: string
  tableId: string
  recordId?: string
  data?: Record<string, unknown>
  enqueuedAt: number
  attempts: number
}

/** Result of draining: how many entries succeeded, were dropped, or remain. */
export interface DrainResult {
  succeeded: number
  dropped: number
  remaining: number
}

async function readQueue(): Promise<OutboxEntry[]> {
  return (await get<OutboxEntry[]>(OUTBOX_KEY)) ?? []
}

async function writeQueue(entries: OutboxEntry[]): Promise<void> {
  if (entries.length === 0) {
    await del(OUTBOX_KEY)
  } else {
    await set(OUTBOX_KEY, entries)
  }
}

/** A monotonic-ish id without Date.now()/Math.random (both fine in app runtime). */
function makeId(): string {
  // crypto.randomUUID is available in all browsers the portal targets.
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID()
  return `${Date.now()}-${Math.round(Math.random() * 1e9)}`
}

export async function enqueueWrite(
  entry: Omit<OutboxEntry, 'id' | 'enqueuedAt' | 'attempts'>,
): Promise<OutboxEntry> {
  const queue = await readQueue()
  const full: OutboxEntry = { ...entry, id: makeId(), enqueuedAt: Date.now(), attempts: 0 }
  queue.push(full)
  await writeQueue(queue)
  return full
}

export async function outboxSize(): Promise<number> {
  return (await readQueue()).length
}

export async function clearOutbox(): Promise<void> {
  await del(OUTBOX_KEY)
}

/** True for an Axios/network error that means "couldn't reach the server". */
function isNetworkError(err: unknown): boolean {
  const e = err as { code?: string; response?: unknown }
  return !e?.response && (e?.code === 'ERR_NETWORK' || e?.code === 'ECONNABORTED' || typeof navigator !== 'undefined' && navigator.onLine === false)
}

/** True when the server responded with a status that makes a retry pointless. */
function isTerminalStatus(err: unknown): boolean {
  const status = (err as { response?: { status?: number } })?.response?.status
  if (status == null) return false
  // 404 (already deleted), 409 (conflict), other 4xx (validation/permission).
  // 401 is handled separately — the caller clears the whole queue on logout.
  return status >= 400 && status < 500 && status !== 401 && status !== 429
}

async function runEntry(entry: OutboxEntry): Promise<void> {
  switch (entry.method) {
    case 'createRecord':
      await tablesApi.createRecord(entry.orgId, entry.tableId, entry.data ?? {})
      return
    case 'updateRecord':
      await tablesApi.updateRecord(entry.orgId, entry.tableId, entry.recordId ?? '', entry.data ?? {})
      return
    case 'deleteRecord':
      await tablesApi.deleteRecord(entry.orgId, entry.tableId, entry.recordId ?? '')
      return
  }
}

/**
 * Replay queued writes in FIFO order. Stops early on a network error (we're
 * offline again) leaving the rest of the queue intact. Returns counts so the
 * caller can surface a toast and invalidate affected queries.
 */
export async function drainOutbox(): Promise<DrainResult> {
  let succeeded = 0
  let dropped = 0

  // Re-read on each pass so a concurrent enqueue isn't lost.
  for (;;) {
    const queue = await readQueue()
    if (queue.length === 0) break

    const entry = queue[0]
    try {
      await runEntry(entry)
      succeeded++
      await writeQueue(queue.slice(1)) // pop head on success
    } catch (err) {
      if (isNetworkError(err)) {
        // Still offline — keep the queue, try again on the next reconnect.
        return { succeeded, dropped, remaining: queue.length }
      }
      if (isTerminalStatus(err) || entry.attempts + 1 >= MAX_ATTEMPTS) {
        dropped++
        await writeQueue(queue.slice(1)) // give up on this entry
      } else {
        // Transient (5xx/429) — bump attempts and stop this pass.
        queue[0] = { ...entry, attempts: entry.attempts + 1 }
        await writeQueue(queue)
        return { succeeded, dropped, remaining: queue.length }
      }
    }
  }

  return { succeeded, dropped, remaining: 0 }
}
