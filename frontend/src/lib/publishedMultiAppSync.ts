/**
 * publishedMultiAppSync — prewarms the offline caches for EVERY app the signed-in
 * user can access that has offline explicitly enabled (config.offline_enabled),
 * not just the one app currently open.
 *
 * Why this exists:
 *  - The per-app prewarm (PublishedPWAController → prewarmPublishedApp) only warms
 *    the app the user has open. Switching apps left the others blank offline.
 *  - This runs at the portal launcher level AND from the open portal: it discovers
 *    the user's accessible published apps, keeps only the offline-enabled ones,
 *    fetches each app's published snapshot, and calls the SAME prewarmPublishedApp
 *    per app. The per-app cache keys already namespace by table/app id, so multiple
 *    apps coexist in the one persisted QueryClient without collision.
 *
 * It reports a per-app summary (name, cached tables + record counts) via an
 * onProgress callback so the offline-sync popover can list every offline app,
 * not just the open one.
 *
 * It is best-effort and idempotent: a failing app is marked errored and skipped,
 * apps are warmed sequentially to avoid flooding the network, and TanStack's
 * staleTime keeps a recent warm from re-downloading. The write outbox is drained
 * once up front so queued offline edits are pushed before we pull fresh data.
 */
import type { QueryClient } from '@tanstack/react-query'
import type { App } from '@/types'
import { orgsApi } from '@/api/orgs'
import { appsApi } from '@/api/apps'
import { publishingApi } from '@/api/publishing'
import { prewarmPublishedApp, type SyncedTable, type SyncError } from '@/lib/publishedPrewarm'
import { drainOutbox, outboxSize } from '@/lib/publishedWriteOutbox'

export type AppSyncStatus = 'pending' | 'syncing' | 'success' | 'error'

/** Per-app offline-sync summary, surfaced in the sync popover. */
export interface AppSyncSummary {
  appId: string
  orgId: string
  name: string
  icon: string | null
  status: AppSyncStatus
  /** Per-table cached-record breakdown (empty until the app finishes). */
  tables: SyncedTable[]
  /** Total cached records across the app's tables. */
  recordCount: number
  /** Custom (AI-built) pages cached for the app. */
  customPageCount: number
  /** Sections (reusable AI-built blocks) cached for the app. */
  sectionCount: number
  /** Attachment files cached for offline use. */
  attachmentCount: number
  /** Total bytes of cached attachment files. */
  attachmentBytes: number
  /** Prefetch tasks that failed within the app (partial-success indicator). */
  failed: number
  /** Details of failures within the app, for the popover error list. */
  errors: SyncError[]
}

export interface MultiAppSyncResult {
  /** Offline-enabled apps discovered. */
  apps: number
  /** Apps whose prewarm completed without throwing. */
  succeeded: number
  /** Apps whose prewarm threw (skipped). */
  failed: number
  /** Offline writes pushed before the pull. */
  pushed: number
  /** Per-app summaries (final state). */
  summaries: AppSyncSummary[]
}

export interface MultiAppSyncOptions {
  /** Called with the full summary list whenever an app's status changes, so the
   *  UI can render live progress. Always receives a fresh array copy. */
  onProgress?: (summaries: AppSyncSummary[]) => void
}

/** True when a published app is flagged for offline caching. */
export function isOfflineEnabled(app: App): boolean {
  return app.status === 'published' && !!app.config?.offline_enabled
}

/** Short message for a whole-app failure (e.g. the snapshot fetch threw). */
function appErrorMessage(err: unknown): string {
  const e = err as { response?: { status?: number }; message?: string; code?: string }
  if (e?.response?.status) return `Failed to load app (HTTP ${e.response.status})`
  if (e?.code === 'ERR_NETWORK') return 'Network error loading app'
  return e?.message || 'Failed to sync app'
}

// Module-level guard so overlapping launcher mounts / reconnect events don't
// start two multi-syncs at once. Mirrors offlineSyncStore's single-flight guard.
let inFlight: Promise<MultiAppSyncResult> | null = null

/**
 * Discover and prewarm all offline-enabled apps the user can access.
 *
 * @param qc    the portal's persisted, offlineFirst QueryClient
 * @param opts  optional progress callback for live per-app status
 */
export function syncAllOfflineApps(
  qc: QueryClient,
  opts: MultiAppSyncOptions = {},
): Promise<MultiAppSyncResult> {
  if (inFlight) return inFlight

  if (typeof navigator !== 'undefined' && !navigator.onLine) {
    return Promise.resolve({ apps: 0, succeeded: 0, failed: 0, pushed: 0, summaries: [] })
  }

  const run = (async () => {
    // 1. PUSH — replay any writes queued while offline, once for all apps.
    let pushed = 0
    try {
      if ((await outboxSize()) > 0) {
        pushed = (await drainOutbox()).succeeded
      }
      await qc.resumePausedMutations()
    } catch {
      // Best-effort: a failed push must not block the pull.
    }

    // 2. DISCOVER — every published, offline-enabled app across the user's orgs.
    const offlineApps: App[] = []
    try {
      const orgs = await orgsApi.list()
      for (const org of orgs) {
        try {
          const apps = await appsApi.list(org.id)
          for (const app of apps) {
            if (isOfflineEnabled(app)) offlineApps.push(app)
          }
        } catch {
          // Skip an org we can't list; keep going.
        }
      }
    } catch {
      return { apps: 0, succeeded: 0, failed: 0, pushed, summaries: [] as AppSyncSummary[] }
    }

    // Seed one summary per app (all pending) so the popover can show the full
    // list immediately, filling in counts as each app finishes.
    const summaries: AppSyncSummary[] = offlineApps.map((app) => ({
      appId: app.id,
      orgId: app.org_id,
      name: app.name,
      icon: app.icon,
      status: 'pending',
      tables: [],
      recordCount: 0,
      customPageCount: 0,
      sectionCount: 0,
      attachmentCount: 0,
      attachmentBytes: 0,
      failed: 0,
      errors: [],
    }))
    const report = () => opts.onProgress?.(summaries.map((s) => ({ ...s })))
    report()

    // 3. PULL — warm each app's caches sequentially (the per-app prewarm already
    // caps its own internal concurrency, so we don't stack them).
    let succeeded = 0
    let failed = 0
    for (let i = 0; i < offlineApps.length; i++) {
      const app = offlineApps[i]
      summaries[i].status = 'syncing'
      report()
      try {
        const snapshot = await publishingApi.getPublishedSnapshot(app.org_id, app.id)
        const result = await prewarmPublishedApp(qc, app.org_id, app.id, snapshot)
        summaries[i] = {
          ...summaries[i],
          status: 'success',
          tables: result.tables,
          recordCount: result.tables.reduce((n, t) => n + t.recordCount, 0),
          customPageCount: result.customPages,
          sectionCount: result.sections,
          attachmentCount: result.attachmentCount,
          attachmentBytes: result.attachmentBytes,
          failed: result.failed,
          errors: result.errors,
        }
        succeeded++
      } catch (err) {
        // Whole-app failure (snapshot fetch threw) — surface it as one error.
        summaries[i] = {
          ...summaries[i],
          status: 'error',
          failed: (summaries[i].failed || 0) + 1,
          errors: [{ label: 'app sync', message: appErrorMessage(err) }],
        }
        failed++
      }
      report()
    }

    return { apps: offlineApps.length, succeeded, failed, pushed, summaries }
  })()

  // Clear the single-flight guard once the run settles, whether or not the
  // caller awaits the returned promise.
  inFlight = run.finally(() => { inFlight = null }) as Promise<MultiAppSyncResult>
  return inFlight
}
