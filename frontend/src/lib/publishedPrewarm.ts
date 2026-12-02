/**
 * publishedPrewarm — fills the offline caches for a whole published app after
 * the first ONLINE visit, so the user can later open any page/widget offline.
 *
 * Why this exists:
 *  - The portal's offline story has two cache layers: the Workbox service-worker
 *    runtime cache (keyed by request URL, NetworkFirst) and the TanStack Query
 *    cache persisted to IndexedDB. BOTH are populated lazily — only for requests
 *    actually issued while online. A page/widget the user never opened online has
 *    nothing cached, so it renders blank offline.
 *  - This walks the published snapshot (every page → every widget) and reissues
 *    each widget's INITIAL data request with the same params it would use on
 *    first render. Each GET is intercepted by the SW and stored in the runtime
 *    cache (keyed by URL); routing through `prefetchQuery` also seeds the RQ
 *    IndexedDB cache so an offline reload renders instantly.
 *
 * It is best-effort and idempotent: failures are swallowed per-widget, requests
 * are run with a small concurrency cap, and a fresh-enough query is skipped by
 * TanStack's staleTime. Call it on first online load and after reconnect.
 *
 * Maintenance note: the per-widget logic mirrors the queryKey/params used in
 * DashboardViewPage's widget components. If a widget's initial fetch changes
 * there, update the matching branch here. The scope_chain is intentionally
 * omitted (null) — a fresh portal load has no global filter active, so widgets
 * fetch unscoped first, which is exactly what we want to cache.
 */
import type { QueryClient } from '@tanstack/react-query'
import type { PublishedSnapshot, SnapshotDashboard } from '@/api/publishing'
import type { WidgetDef, WidgetConfig, TabDef, RowDef, CellDef } from '@/pages/dashboards/DashboardBuilderPage'
import { tablesApi } from '@/api/tables'
import { reportsApi } from '@/api/reports'
import { formsApi } from '@/api/forms'
import { savedViewsApi } from '@/api/savedViews'
import { fieldsApi } from '@/api/fields'
import { dataGridsApi } from '@/api/dataGrids'
import { designerApi } from '@/api/designer'
import { viewsApi } from '@/api/views'
import { dashboardsApi } from '@/api/reports'
import { sectionsApi } from '@/api/sections'
import { corpusQueryKey, CORPUS_MAX_ROWS, syncCorpusIncremental, getCorpus } from '@/lib/offlineRecords'
import { cacheAttachmentsForRows, attachmentStatsForApp } from '@/lib/offlineAttachments'

/** Extract a short, human-readable message from an unknown error — prefers an
 *  Axios HTTP status + server detail, falls back to the error message. */
function errorMessage(err: unknown): string {
  const e = err as {
    response?: { status?: number; statusText?: string; data?: { error?: { message?: string }; detail?: string } }
    message?: string
    code?: string
  }
  const resp = e?.response
  if (resp) {
    const detail = resp.data?.error?.message || resp.data?.detail
    const status = resp.status ? `${resp.status}` : ''
    if (detail) return status ? `${status}: ${detail}` : detail
    if (status) return `HTTP ${status}${resp.statusText ? ` ${resp.statusText}` : ''}`
  }
  if (e?.code === 'ERR_NETWORK') return 'Network error'
  return e?.message || 'Unknown error'
}

// Cap concurrent prefetches so we don't flood the network on a large app.
const CONCURRENCY = 6
// Treat anything fetched within the last 5 min as fresh enough to skip.
const PREWARM_STALE = 5 * 60_000
// The per-table offline corpus (key + row cap) lives in the shared offline
// layer (offlineRecords.ts) so every table-backed widget reads/writes the same
// cached rows. The prewarm is the writer: it fills the corpus on the first
// online visit for each table any widget on the app depends on.

/** Collect every widget on a page, across both the row/cell layout and the
 *  legacy flat `widgets` array. Custom pages carry no widgets (their content is
 *  already in the snapshot), so they contribute nothing.
 *
 *  A `tabs` widget's panels are flattened in with everything else: only one panel
 *  is on screen at a time, but the point of the prewarm is that switching to the
 *  second panel offline still shows data. */
function widgetsOf(page: SnapshotDashboard): WidgetDef[] {
  if (page.page_kind === 'custom') return []
  const layout = page.layout as { tabs?: TabDef[] } | null
  const tabs = layout?.tabs ?? []
  const out: WidgetDef[] = []
  const push = (w: WidgetDef) => {
    out.push(w)
    for (const panel of w.config?.panels ?? []) {
      for (const child of panel.widgets ?? []) push(child)
    }
  }
  for (const tab of tabs) {
    for (const row of (tab.rows ?? []) as RowDef[]) {
      for (const cell of (row.cells ?? []) as CellDef[]) {
        if (cell.widget) push(cell.widget)
      }
    }
    for (const w of (tab.widgets ?? []) as WidgetDef[]) push(w)
  }
  return out
}

/** Drain a queue of thunks with a fixed concurrency cap, including any thunks
 *  appended WHILE draining (two-phase widgets queue follow-up prefetches once
 *  they learn their source table). Never rejects — errors are absorbed by each
 *  thunk. The queue is consumed in place.
 *
 *  `inFlight` guards against a worker exiting on a momentarily-empty queue while
 *  another worker is mid-task and about to append follow-ups: a worker only
 *  stops once the queue is empty AND nothing is still running. */
async function drain(queue: Array<() => Promise<void>>): Promise<void> {
  let inFlight = 0
  const worker = async () => {
    while (queue.length > 0 || inFlight > 0) {
      const thunk = queue.shift()
      if (!thunk) {
        // Queue momentarily empty but tasks are still running and may append.
        await new Promise((r) => setTimeout(r, 0))
        continue
      }
      inFlight++
      try {
        await thunk()
      } finally {
        inFlight--
      }
    }
  }
  await Promise.all(Array.from({ length: CONCURRENCY }, worker))
}

export interface PrewarmProgress {
  /** Prefetch tasks finished so far (success or failure). */
  completed: number
  /** Total tasks discovered so far. Grows as two-phase widgets queue follow-ups. */
  total: number
  /** Tasks that errored (e.g. a single failed request). */
  failed: number
}

/** Per-table summary of what got cached, for the sync details UI. */
export interface SyncedTable {
  tableId: string
  name: string
  recordCount: number
  /** True when the table hit CORPUS_MAX_ROWS — more rows exist server-side and
   *  were not cached (the offline safety ceiling). */
  capped: boolean
}

/** A single prewarm task failure, surfaced so the sync popover can show WHY a
 *  sync reported N failures instead of just the count. */
export interface SyncError {
  /** Short label of what failed (e.g. "records: Orders", "attachment file"). */
  label: string
  /** Human-readable message (HTTP status text or error message). */
  message: string
}

export interface PrewarmResult {
  pages: number
  widgets: number
  /** Custom pages (AI-built) whose content was cached. */
  customPages: number
  /** Sections (reusable AI-built blocks) whose content was cached. */
  sections: number
  /** Attachment files cached for offline use (bytes stored in IndexedDB). */
  attachmentCount: number
  /** Total bytes of cached attachment files. */
  attachmentBytes: number
  /** Distinct prefetch tasks that ran (after de-duplication). */
  tasks: number
  /** How many of those tasks failed. */
  failed: number
  /** Details of the failures (capped to keep the payload small). */
  errors: SyncError[]
  /** Per-table breakdown of cached records (sorted by name). */
  tables: SyncedTable[]
}

export interface PrewarmOptions {
  /** Called as each prefetch task completes, for live UI progress. */
  onProgress?: (p: PrewarmProgress) => void
}

/**
 * Prefetch the data behind every widget in a published snapshot.
 *
 * @param qc        the portal's QueryClient (offlineFirst + IndexedDB-persisted)
 * @param orgId     org slug from the route
 * @param appId     app id from the route
 * @param snapshot  the already-fetched published snapshot
 * @param opts      optional progress callback
 */
export async function prewarmPublishedApp(
  qc: QueryClient,
  orgId: string,
  appId: string,
  snapshot: PublishedSnapshot,
  opts: PrewarmOptions = {},
): Promise<PrewarmResult> {
  const pages = snapshot.snapshot.dashboards ?? []

  // De-dupe identical prefetches across widgets/pages by a string key so e.g.
  // ten widgets on the same table don't refetch the table ten times.
  const seen = new Set<string>()
  const tasks: Array<() => Promise<void>> = []
  // Per-table cached-record summary, populated by warmCorpus.
  const tableDetails = new Map<string, SyncedTable>()

  // Progress counters — `total` grows as two-phase widgets append follow-ups.
  let completed = 0
  let failed = 0
  // Captured failure details (capped) so the sync popover can show WHY, not
  // just a count. First N are kept; the rest only bump the `failed` counter.
  const MAX_ERRORS = 20
  const errors: SyncError[] = []
  const recordError = (label: string, err: unknown) => {
    failed++
    if (errors.length < MAX_ERRORS) errors.push({ label, message: errorMessage(err) })
  }
  const report = () => opts.onProgress?.({ completed, total: seen.size, failed })

  const prefetch = (key: unknown[], dedupeKey: string, fn: () => Promise<unknown>) => {
    if (seen.has(dedupeKey)) return
    seen.add(dedupeKey)
    report() // total just grew
    tasks.push(async () => {
      try {
        await qc.prefetchQuery({ queryKey: key, queryFn: fn, staleTime: PREWARM_STALE })
      } catch (err) {
        // Best-effort: a single widget's data failing to warm must not abort
        // the rest. The SW will still cache whatever responses did arrive.
        recordError(dedupeKey, err)
      } finally {
        completed++
        report()
      }
    })
  }

  // Warm the SHARED offline corpus for a table — the single cached row set every
  // table-backed widget reads/writes via offlineRecords.ts. Also seeds the
  // legacy ['all-records', tid] key (still read by kanban/schedule/chart/map/
  // timesheet) from the same fetch so we don't double-download.
  //
  // Records per-table details (name + cached row count + cap-hit flag) so the
  // sync UI can show "what got synced". Keyed by tableId, so a table referenced
  // by several widgets is reported once.
  const warmCorpus = (tableId: string) => {
    const dedupeKey = `corpus:${tableId}`
    if (seen.has(dedupeKey)) return
    seen.add(dedupeKey)
    report() // total just grew
    tasks.push(async () => {
      try {
        // Incremental: pull only rows changed since the newest cached row plus
        // deletions, and merge. On a cold cache this transparently does a full
        // pull (syncCorpusIncremental handles that), so first sync is unchanged.
        // Respect the prewarm staleness window: skip the network entirely when
        // the corpus was refreshed recently (e.g. a page refresh that restored
        // the persisted cache) — but STILL record details below from cache.
        const state = qc.getQueryState(corpusQueryKey(tableId))
        const fresh = state?.dataUpdatedAt != null && state.dataUpdatedAt > Date.now() - PREWARM_STALE
        if (!fresh) {
          await syncCorpusIncremental(qc, orgId, tableId)
        }
      } catch (err) {
        // Best-effort: a single table failing to warm must not abort the rest.
        const meta = qc.getQueryData<{ display_name?: string; name?: string }>(['table', tableId])
        recordError(`records: ${meta?.display_name || meta?.name || tableId.slice(0, 8)}`, err)
      } finally {
        // ALWAYS report from whatever is in cache now — independent of whether a
        // fetch ran this pass. This is what makes the per-app summary survive a
        // refresh (previously it was empty because the fetch was skipped).
        const rows = getCorpus(qc, tableId)
        const t = qc.getQueryData<{ display_name?: string; name?: string }>(['table', tableId])
        tableDetails.set(tableId, {
          tableId,
          name: t?.display_name || t?.name || tableId.slice(0, 8),
          recordCount: rows.length,
          capped: rows.length >= CORPUS_MAX_ROWS,
        })
        // Cache any blob-backed attachment files referenced by these rows so
        // they render offline. Already-cached files are skipped cheaply, so a
        // fresh-cache pass is nearly free. Best-effort — never throws. The
        // popover totals come from the persistent store at the end (so a
        // refresh with everything already cached still reports the real count).
        try {
          await cacheAttachmentsForRows(appId, rows)
        } catch { /* ignore — attachments are best-effort */ }
        completed++
        report()
      }
    })
  }

  // Resolve a report-backed widget's source table id, then warm its corpus.
  // kanban/schedule/chart/map/timesheet all read the report first, then the
  // underlying table's rows.
  const warmReportBackedTable = (sourceId: string) => {
    prefetch(['report', sourceId], `report:${sourceId}`, async () => {
      const report = await reportsApi.get(orgId, appId, sourceId)
      const cfg = (report.published_config ?? report.config) as { table_id?: string; view_id?: string } | null
      // Older App Builder timesheets carry the table only on the report itself.
      const tableId = cfg?.table_id ?? report.table_id ?? undefined
      const viewId = report.view_id ?? cfg?.view_id
      if (tableId) {
        prefetch(['table', tableId], `table:${tableId}`, () => tablesApi.get(orgId, tableId))
        warmCorpus(tableId)
      } else if (viewId) {
        // View-mode chart: POST /views/{id}/run. The SW can't cache POSTs, but
        // seeding RQ here still makes it render on an offline reload.
        prefetch(['view-run', viewId], `view-run:${viewId}`, () => viewsApi.runSaved(viewId))
      }
      return report
    })
  }

  // Warm EVERY table this app can reach up front — not just tables a widget
  // references. `tablesApi.list` is org-wide, so this covers tables owned by a
  // sibling app too (records still flow through the RLS-filtered records
  // endpoint, so access stays correct).
  // The per-widget walk below still runs (for widget-specific metadata: saved
  // views, fields, report data, etc.), but this guarantees a table is cached
  // even if it's only used inside a custom page, an unwired widget type, or not
  // shown by any widget at all. These land in tableDetails (via warmCorpus) so
  // they appear in the sync popover. Best-effort: if the list call fails
  // (offline / permissions) we fall back to the per-widget tables.
  try {
    const allTables = await tablesApi.list(orgId, appId)
    for (const t of allTables) {
      // Seed the table-meta cache so warmCorpus can resolve a display name.
      qc.setQueryData(['table', t.id], t)
      warmCorpus(t.id)
    }
  } catch {
    // Fall through to the per-widget walk, which warms referenced tables.
  }

  let widgetCount = 0
  for (const page of pages) {
    for (const widget of widgetsOf(page)) {
      widgetCount++
      const sid = widget.source_id
      const cfg: WidgetConfig = widget.config ?? {}

      switch (widget.type) {
        case 'table': {
          if (!sid) break
          const ps = cfg.page_size ?? 10
          prefetch(['table', sid], `table:${sid}`, () => tablesApi.get(orgId, sid))
          prefetch(['saved-views', sid], `saved-views:${sid}`, () => savedViewsApi.list(sid))
          // First-page records for instant online render + the full corpus for
          // offline filter/sort/paginate.
          prefetch(['records', sid, 1, ps, '', null, 'asc', null], `records:${sid}:${ps}`, () =>
            tablesApi.listRecords(orgId, sid, { page: 1, page_size: ps, sort_dir: 'asc' }))
          warmCorpus(sid)
          break
        }
        case 'report': {
          if (!sid) break
          const ps = cfg.page_size ?? 10
          // Two-phase: fetch the report (to learn its name + source table), cache
          // its first page of data (what the widget renders), and — when it's a
          // plain table/summary report over a real table — warm that table's
          // corpus too so it shows in the sync details. View-mode reports run
          // server SQL and can't be reproduced offline; we still cache their
          // first page so the widget renders on an offline reload.
          prefetch(['report', sid], `report:${sid}`, async () => {
            const report = await reportsApi.get(orgId, appId, sid)
            prefetch(['report-data', sid, ps, 0, '', null], `report-data:${sid}:${ps}`, () =>
              reportsApi.getData(sid, ps, 0, ''))
            const cfgR = (report.published_config ?? report.config) as { table_id?: string } | null
            const tid = report.table_id ?? cfgR?.table_id
            if (tid) {
              prefetch(['table', tid], `table:${tid}`, () => tablesApi.get(orgId, tid))
              warmCorpus(tid)
            }
            return report
          })
          break
        }
        case 'data_grid': {
          if (!sid) break
          // Two-phase: fetch the grid to learn its table, then warm the grid's
          // records + supporting metadata using the same initial params the
          // embedded DataGridViewPage uses (page 1, pageSize 50, no filters).
          prefetch(['data-grid', sid], `data-grid:${sid}`, async () => {
            const grid = await dataGridsApi.get(sid)
            const tid = grid.table_id
            prefetch(['table', tid], `table:${tid}`, () => tablesApi.get(orgId, tid))
            prefetch(['fields', tid], `fields:${tid}`, () => fieldsApi.list(orgId, tid))
            prefetch(['saved-views', tid], `saved-views:${tid}`, () => savedViewsApi.list(tid))
            prefetch(['relationships', orgId, appId], `relationships:${appId}`, () =>
              designerApi.listRelationships(orgId, appId))
            prefetch(
              ['data-grid-records', sid, 1, 50, undefined, undefined, undefined, null, 'asc'],
              `data-grid-records:${sid}`,
              () => tablesApi.listRecords(orgId, tid, { page: 1, page_size: 50, sort_dir: 'asc' }),
            )
            warmCorpus(tid)
            return grid
          })
          break
        }
        case 'kanban':
        case 'schedule':
        case 'chart':
        case 'map':
        case 'timesheet':
          if (sid) warmReportBackedTable(sid)
          break
        case 'count': {
          if (cfg.count_source_type === 'view' && cfg.count_view_id) {
            const vid = cfg.count_view_id
            prefetch(['count-view', vid], `count-view:${vid}`, () => viewsApi.countSaved(vid))
          } else if (cfg.count_table_id) {
            const tid = cfg.count_table_id
            prefetch(['table', tid], `table:${tid}`, () => tablesApi.get(orgId, tid))
            prefetch(['count-table', tid, null], `count-table:${tid}`, () =>
              tablesApi.listRecords(orgId, tid, { page_size: 1 }))
            // Corpus so the count can be derived offline from cached rows.
            warmCorpus(tid)
          }
          break
        }
        case 'stat_group':
        case 'progress': {
          // Each tile is its own table + aggregate, so warm every distinct one.
          // The corpus is what a `sum`/`avg` tile reduces over offline; a plain
          // count can come off it too.
          const tids = new Set(
            [...(cfg.stats ?? []), ...(cfg.progress_items ?? [])]
              .map((s) => s.table_id)
              .filter((t): t is string => !!t),
          )
          for (const tid of tids) {
            prefetch(['table', tid], `table:${tid}`, () => tablesApi.get(orgId, tid))
            warmCorpus(tid)
          }
          break
        }
        case 'filter_bar': {
          // The controls' options are read off the cached rows, so an unwarmed
          // filter bar in the portal renders as a row of empty dropdowns.
          if (cfg.filter_table_id) {
            const tid = cfg.filter_table_id
            prefetch(['table', tid], `table:${tid}`, () => tablesApi.get(orgId, tid))
            warmCorpus(tid)
          }
          break
        }
        case 'form': {
          if (!sid) break
          prefetch(['form', sid], `form:${sid}`, async () => {
            const form = await formsApi.get(orgId, appId, sid)
            if (form.table_id) {
              prefetch(['table', form.table_id], `table:${form.table_id}`, () =>
                tablesApi.get(orgId, form.table_id))
              // Offline corpus for client-side record search + load.
              warmCorpus(form.table_id)
            }
            return form
          })
          prefetch(['form-fields', sid], `form-fields:${sid}`, () => formsApi.listFields(orgId, appId, sid))
          break
        }
        // 'section' content is frozen in the snapshot already; 'link' and
        // 'agent' have no cacheable initial GET worth warming offline; the
        // layout primitives ('text', 'divider', 'spacer', 'image') have no
        // data source at all — their content rides along in widget.config.
        // 'tabs' holds no data of its own: widgetsOf() already flattened its
        // panels into this walk, so each child was warmed on its own terms.
        default:
          break
      }
    }
  }

  // ── Custom pages (AI-built) ──────────────────────────────────────────────
  // widgetsOf() intentionally returns [] for custom pages because they carry
  // no data widgets. Warm the dashboard object itself (carries custom_content:
  // {html,css,js}) so the page renders offline with its published content.
  let customPageCount = 0
  for (const page of pages) {
    if (page.page_kind !== 'custom') continue
    customPageCount++
    prefetch(['dashboard', page.id], `dashboard:${page.id}`, () =>
      dashboardsApi.get('', appId, page.id))
  }

  // ── Sections ─────────────────────────────────────────────────────────────
  // Warm each section object (carries content: {html,css,js}) so embedded
  // sections render offline.
  const snapshotSections = snapshot.snapshot.sections ?? []
  let sectionCount = 0
  for (const section of snapshotSections) {
    sectionCount++
    prefetch(['section', section.id], `section:${section.id}`, () =>
      sectionsApi.get('', appId, section.id))
  }

  await drain(tasks)

  // Attachment totals come from the persistent store (not this run's downloads)
  // so they reflect everything cached for the app — correct even on a refresh
  // where the files were already stored and nothing was re-downloaded.
  const att = await attachmentStatsForApp(appId)

  const tables = [...tableDetails.values()].sort((a, b) => a.name.localeCompare(b.name))
  return {
    pages: pages.length,
    widgets: widgetCount,
    customPages: customPageCount,
    sections: sectionCount,
    attachmentCount: att.count,
    attachmentBytes: att.totalBytes,
    tasks: seen.size,
    failed,
    errors,
    tables,
  }
}
