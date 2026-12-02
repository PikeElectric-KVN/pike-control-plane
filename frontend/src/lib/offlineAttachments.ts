/**
 * offlineAttachments — caches attachment file bytes in IndexedDB so blob-backed
 * attachments (`pikeblob:{id}`) render in the published portal while offline.
 *
 * Why this exists:
 *  - Attachment bytes live in Azure Blob storage, displayed via a short-lived
 *    SAS URL (or the authenticated proxy). Neither is cached by the portal's
 *    service worker (the SAS URL is a cross-origin Azure host; the proxy URL is
 *    only hit on demand). So offline, attachment images render blank.
 *  - The prewarm walks every cached table's rows, finds `pikeblob:` refs, and
 *    downloads each file's bytes through the same-origin proxy while online,
 *    storing the Blob here keyed by attachment id. `useFileUrl` then serves an
 *    object URL from this cache when the network URL can't be reached.
 *
 * Storage:
 *  - Blobs are stored via idb-keyval under a dedicated store, keyed
 *    `att:{appId}:{attachmentId}` so ids never collide across apps and a per-app
 *    wipe is possible. A small metadata record (filename, contentType, size) is
 *    stored alongside so the sync popover can report count + total size without
 *    reading every Blob back.
 *
 * Best-effort: a failed download for one attachment must not abort a sync.
 */
import { get, set, del, keys, createStore } from 'idb-keyval'
import { filesApi } from '@/api/files'
import { parseBlobRef } from '@/components/tables/fileAttachmentUtils'

// Dedicated idb-keyval store so attachment blobs don't share the query-cache DB.
const store = createStore('pike-portal-attachments', 'blobs')

const KEY_PREFIX = 'att:'

function blobKey(appId: string, attachmentId: string): string {
  return `${KEY_PREFIX}${appId}:${attachmentId}`
}
function metaKey(appId: string, attachmentId: string): string {
  return `meta:${appId}:${attachmentId}`
}

export interface CachedAttachmentMeta {
  attachmentId: string
  appId: string
  filename?: string
  contentType?: string
  size: number
}

/** Read a cached attachment Blob, or null if not cached. */
export async function getCachedAttachment(appId: string, attachmentId: string): Promise<Blob | null> {
  try {
    return (await get<Blob>(blobKey(appId, attachmentId), store)) ?? null
  } catch {
    return null
  }
}

/** True when an attachment's bytes are already cached (no Blob read). */
export async function hasCachedAttachment(appId: string, attachmentId: string): Promise<boolean> {
  try {
    return (await get<CachedAttachmentMeta>(metaKey(appId, attachmentId), store)) != null
  } catch {
    return false
  }
}

/**
 * Ensure an attachment's bytes are cached. Skips the download when already
 * present. Returns the stored metadata (existing or freshly fetched), or null
 * on failure. Best-effort — callers ignore the null.
 */
export async function cacheAttachment(
  appId: string,
  ref: { id: string; filename?: string; contentType?: string },
): Promise<CachedAttachmentMeta | null> {
  try {
    const existing = await get<CachedAttachmentMeta>(metaKey(appId, ref.id), store)
    if (existing) return existing

    const blob = await filesApi.getContent(appId, ref.id)
    const meta: CachedAttachmentMeta = {
      attachmentId: ref.id,
      appId,
      filename: ref.filename,
      contentType: ref.contentType || blob.type || undefined,
      size: blob.size,
    }
    await set(blobKey(appId, ref.id), blob, store)
    await set(metaKey(appId, ref.id), meta, store)
    return meta
  } catch {
    return null
  }
}

/**
 * Scan a set of record rows for `pikeblob:` refs and cache each referenced
 * file. Returns per-app cached-attachment stats for the sync popover.
 *
 * Concurrency is capped so a table with many attachments doesn't flood the
 * network. Already-cached files are skipped cheaply.
 */
export async function cacheAttachmentsForRows(
  appId: string,
  rows: ReadonlyArray<Record<string, unknown>>,
  opts: { concurrency?: number } = {},
): Promise<{ count: number; totalBytes: number }> {
  // Collect distinct blob refs across all cells of all rows.
  const refs = new Map<string, { id: string; filename?: string; contentType?: string }>()
  for (const row of rows) {
    for (const v of Object.values(row)) {
      if (typeof v !== 'string') continue
      const parsed = parseBlobRef(v)
      if (parsed) refs.set(parsed.id, parsed)
    }
  }
  if (refs.size === 0) return { count: 0, totalBytes: 0 }

  const queue = [...refs.values()]
  const concurrency = Math.max(1, opts.concurrency ?? 4)
  let count = 0
  let totalBytes = 0

  const worker = async () => {
    while (queue.length > 0) {
      const ref = queue.shift()
      if (!ref) break
      const meta = await cacheAttachment(appId, ref)
      if (meta) {
        count++
        totalBytes += meta.size
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(concurrency, queue.length) }, worker))
  return { count, totalBytes }
}

/** Aggregate cached-attachment stats for one app (count + total bytes), read
 *  from the lightweight metadata records (no Blob reads). */
export async function attachmentStatsForApp(appId: string): Promise<{ count: number; totalBytes: number }> {
  try {
    const allKeys = await keys(store)
    const prefix = `meta:${appId}:`
    let count = 0
    let totalBytes = 0
    for (const k of allKeys) {
      if (typeof k !== 'string' || !k.startsWith(prefix)) continue
      const meta = await get<CachedAttachmentMeta>(k, store)
      if (meta) {
        count++
        totalBytes += meta.size
      }
    }
    return { count, totalBytes }
  } catch {
    return { count: 0, totalBytes: 0 }
  }
}

/** Wipe all cached attachments (called on logout so files don't leak to the
 *  next user on a shared device). */
export async function clearCachedAttachments(): Promise<void> {
  try {
    const allKeys = await keys(store)
    await Promise.all(
      allKeys
        .filter((k) => typeof k === 'string' && (k.startsWith(KEY_PREFIX) || k.startsWith('meta:')))
        .map((k) => del(k, store)),
    )
  } catch {
    /* best-effort */
  }
}

/** Format a byte count as a compact human string (e.g. "1.2 MB"). */
export function formatBytes(bytes: number): string {
  if (bytes <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)))
  const val = bytes / Math.pow(1024, i)
  return `${val >= 10 || i === 0 ? Math.round(val) : val.toFixed(1)} ${units[i]}`
}
