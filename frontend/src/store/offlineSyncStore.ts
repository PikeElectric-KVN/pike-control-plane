/**
 * offlineSyncStore — single source of truth for the published portal's offline
 * data sync. It wraps the two halves of "make this app work offline":
 *   1. drain the write outbox (push queued offline edits to the server), then
 *   2. prewarm every table-backed widget's data into the cache (pull).
 *
 * Both the background auto-sync (PublishedPWAController, on app-open + reconnect)
 * and the manual "Sync" button call the SAME `runSync` action here, so there is
 * exactly one code path and one observable status. Before this store, sync ran
 * invisibly inside an effect with no way to see whether it succeeded — which made
 * "offline has no data" impossible to diagnose. Now status/progress/lastSyncedAt
 * are visible in the header button.
 */
import { create } from 'zustand'
import type { QueryClient } from '@tanstack/react-query'
import type { PublishedSnapshot } from '@/api/publishing'
import { prewarmPublishedApp, type SyncedTable, type SyncError } from '@/lib/publishedPrewarm'
import { drainOutbox, outboxSize } from '@/lib/publishedWriteOutbox'
import { syncAllOfflineApps, type AppSyncSummary } from '@/lib/publishedMultiAppSync'
import { clearAllCorpora } from '@/lib/offlineRecords'

export type SyncStatus = 'idle' | 'syncing' | 'success' | 'error' | 'offline'

const LAST_SYNCED_KEY = 'pike_portal_last_synced'
const APP_SUMMARIES_KEY = 'pike_portal_app_summaries'

function readLastSynced(): number | null {
  try {
    const v = localStorage.getItem(LAST_SYNCED_KEY)
    return v ? Number(v) : null
  } catch {
    return null
  }
}

// The per-app summaries live in-memory in the store, which is wiped on refresh.
// Persist them so the popover shows last-known counts immediately after a
// reload (then a background sync refreshes them). Only completed summaries are
// worth persisting; transient 'pending'/'syncing' states aren't.
function readAppSummaries(): AppSyncSummary[] {
  try {
    const v = localStorage.getItem(APP_SUMMARIES_KEY)
    return v ? (JSON.parse(v) as AppSyncSummary[]) : []
  } catch {
    return []
  }
}

function writeAppSummaries(summaries: AppSyncSummary[]): void {
  try {
    localStorage.setItem(APP_SUMMARIES_KEY, JSON.stringify(summaries))
  } catch {
    /* ignore quota / serialization errors */
  }
}

interface SyncContext {
  qc: QueryClient
  orgId: string
  appId: string
  snapshot: PublishedSnapshot
}

interface OfflineSyncState {
  status: SyncStatus
  /** 0..1 fraction of prewarm tasks done; null when not syncing. */
  progress: number | null
  /** Epoch ms of the last successful sync, or null if never. Persisted. */
  lastSyncedAt: number | null
  /** Tasks that failed in the last sync (partial-success indicator). */
  failedCount: number
  /** Offline writes pushed in the last sync. */
  pushedCount: number
  /** Per-table breakdown of what was cached in the last successful sync. */
  tables: SyncedTable[]
  /** Table-backed widgets the prewarm found on this app's published pages. */
  widgetCount: number
  /** Custom (AI-built) pages whose content was cached in the last sync. */
  customPageCount: number
  /** Sections (reusable AI-built blocks) cached in the last single-app sync. */
  sectionCount: number
  /** Attachment files cached in the last single-app sync. */
  attachmentCount: number
  /** Total bytes of cached attachment files (single-app sync). */
  attachmentBytes: number
  /** Failure details from the last single-app sync (fallback view). */
  errors: SyncError[]
  /** Short human message for the UI tooltip / error surface. */
  message: string | null

  /** Per-app summaries from the last multi-app sync — every offline-enabled app
   *  the user can access, not just the open one. Empty until a multi-app sync
   *  runs (the launcher + portal both trigger it). */
  appSummaries: AppSyncSummary[]

  /**
   * Run a full sync: push queued writes, then pull/refresh all offline data.
   * Safe to call repeatedly; ignores concurrent calls (returns the in-flight
   * promise's eventual settle). Set `manual` for a user-triggered run so the UI
   * can distinguish it from a silent background pass.
   */
  runSync: (ctx: SyncContext, manual?: boolean) => Promise<void>

  /**
   * Run a multi-app sync: prewarm every offline-enabled app the user can access,
   * populating `appSummaries` with live per-app progress. Shares the underlying
   * single-flight guard in publishedMultiAppSync, so overlapping triggers
   * (launcher mount + portal open + reconnect) collapse into one run.
   *
   * `opts.reconcile` drops every cached corpus first, forcing a fresh full pull
   * per table (instead of an incremental delta). Use it to clear rows that
   * silently left the user's scope via an RLS filter change — those emit no
   * tombstone, so only a full reconcile evicts them.
   */
  runAllSync: (qc: QueryClient, opts?: { manual?: boolean; reconcile?: boolean }) => Promise<void>
}

// Module-level guard so overlapping triggers (open + online event firing
// together) don't start two syncs at once.
let inFlight: Promise<void> | null = null
// Separate guard for the multi-app run so it doesn't clobber the per-app one.
let allInFlight: Promise<void> | null = null

export const useOfflineSyncStore = create<OfflineSyncState>((set) => ({
  status: 'idle',
  progress: null,
  lastSyncedAt: readLastSynced(),
  failedCount: 0,
  pushedCount: 0,
  tables: [],
  widgetCount: 0,
  customPageCount: 0,
  sectionCount: 0,
  attachmentCount: 0,
  attachmentBytes: 0,
  errors: [],
  message: null,
  appSummaries: readAppSummaries(),

  runSync: (ctx, manual = false) => {
    if (inFlight) return inFlight

    if (typeof navigator !== 'undefined' && !navigator.onLine) {
      set({ status: 'offline', message: 'No connection — connect to sync.' })
      return Promise.resolve()
    }

    set({ status: 'syncing', progress: 0, message: manual ? 'Syncing…' : null })

    inFlight = (async () => {
      try {
        // 1. PUSH — replay any writes queued while offline (FIFO).
        let pushed = 0
        if ((await outboxSize()) > 0) {
          const res = await drainOutbox()
          pushed = res.succeeded
        }
        // Resume any TanStack mutations paused by offlineFirst, then refresh.
        await ctx.qc.resumePausedMutations()

        // 2. PULL — prewarm every widget's data into the cache with progress.
        const result = await prewarmPublishedApp(ctx.qc, ctx.orgId, ctx.appId, ctx.snapshot, {
          onProgress: ({ completed, total }) => {
            set({ progress: total > 0 ? completed / total : 1 })
          },
        })

        const now = Date.now()
        try { localStorage.setItem(LAST_SYNCED_KEY, String(now)) } catch { /* ignore */ }
        set({
          status: 'success',
          progress: 1,
          lastSyncedAt: now,
          failedCount: result.failed,
          pushedCount: pushed,
          tables: result.tables,
          widgetCount: result.widgets,
          customPageCount: result.customPages,
          sectionCount: result.sections,
          attachmentCount: result.attachmentCount,
          attachmentBytes: result.attachmentBytes,
          errors: result.errors,
          message: result.failed > 0
            ? `Synced with ${result.failed} item${result.failed === 1 ? '' : 's'} skipped.`
            : 'All data synced for offline use.',
        })
      } catch (err) {
        set({
          status: 'error',
          progress: null,
          message: err instanceof Error ? err.message : 'Sync failed.',
        })
      } finally {
        inFlight = null
      }
    })()

    return inFlight
  },

  runAllSync: (qc, opts = {}) => {
    const { manual = false, reconcile = false } = opts
    if (allInFlight) return allInFlight

    if (typeof navigator !== 'undefined' && !navigator.onLine) {
      set({ status: 'offline', message: 'No connection — connect to sync.' })
      return Promise.resolve()
    }

    // Full reconcile: drop every cached corpus so the sync re-pulls each table
    // from scratch, evicting rows that silently left the user's scope.
    if (reconcile) clearAllCorpora(qc)

    set({
      status: 'syncing',
      progress: 0,
      message: manual ? (reconcile ? 'Rebuilding offline data…' : 'Syncing all apps…') : null,
    })

    allInFlight = (async () => {
      // Snapshot the last-known (persisted) counts so we can keep showing them
      // for apps still queued/syncing this pass, instead of flashing zeros.
      const priorById = new Map(readAppSummaries().map((s) => [s.appId, s]))
      try {
        const result = await syncAllOfflineApps(qc, {
          onProgress: (summaries) => {
            const done = summaries.filter((s) => s.status === 'success' || s.status === 'error').length
            // For an app not yet finished this pass, fall back to its prior
            // counts so the popover shows last-known data, not 0.
            const merged = summaries.map((s) => {
              if (s.status === 'success' || s.status === 'error') return s
              const prev = priorById.get(s.appId)
              return prev
                ? { ...s, tables: prev.tables, recordCount: prev.recordCount, customPageCount: prev.customPageCount, sectionCount: prev.sectionCount, attachmentCount: prev.attachmentCount, attachmentBytes: prev.attachmentBytes }
                : s
            })
            set({
              appSummaries: merged,
              progress: summaries.length > 0 ? done / summaries.length : 1,
            })
          },
        })

        const now = Date.now()
        try { localStorage.setItem(LAST_SYNCED_KEY, String(now)) } catch { /* ignore */ }
        // Persist so the popover survives a page refresh (in-memory store is
        // wiped on reload). Keep whatever was discovered even if some apps
        // errored — a partial list beats an empty one.
        if (result.summaries.length > 0) writeAppSummaries(result.summaries)
        set({
          status: 'success',
          progress: 1,
          lastSyncedAt: now,
          failedCount: result.failed,
          pushedCount: result.pushed,
          appSummaries: result.summaries,
          message: result.apps === 0
            ? 'No offline-enabled apps.'
            : result.failed > 0
              ? `Synced ${result.succeeded} of ${result.apps} apps.`
              : `All ${result.apps} offline app${result.apps === 1 ? '' : 's'} synced.`,
        })
      } catch (err) {
        set({
          status: 'error',
          progress: null,
          message: err instanceof Error ? err.message : 'Sync failed.',
        })
      } finally {
        allInFlight = null
      }
    })()

    return allInFlight
  },
}))

/** Non-hook accessor for effects/util code that already has the store. */
export const offlineSync = () => useOfflineSyncStore.getState()
