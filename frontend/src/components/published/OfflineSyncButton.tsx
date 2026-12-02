/**
 * OfflineSyncButton — header control that shows offline-sync status and opens a
 * details popover listing exactly what's cached for offline use (each table +
 * its cached record count). Backed by offlineSyncStore, so it reflects the SAME
 * sync the background auto-run performs (on app open + reconnect).
 *
 * Click the status pill → open the details popover. The "Sync now" action inside
 * forces a full re-sync.
 */
import { useState, useRef, useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Cloud, CloudOff, Check, Database, AlertTriangle, ChevronDown, FileCode, LayoutDashboard, Puzzle, Paperclip, RotateCcw } from 'lucide-react'
import { useOfflineSyncStore } from '@/store/offlineSyncStore'
import { formatBytes } from '@/lib/offlineAttachments'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import type { PublishedSnapshot } from '@/api/publishing'
import { cn } from '@/utils/cn'
import { CORPUS_MAX_ROWS } from '@/lib/offlineRecords'

/** Shown on tables cut off at the offline row ceiling (`capped`). */
const CAPPED_HINT = `More rows exist online — only the first ${CORPUS_MAX_ROWS.toLocaleString()} are cached`

function relativeTime(ts: number | null): string {
  if (!ts) return 'never'
  const s = Math.floor((Date.now() - ts) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

export function OfflineSyncButton({
  orgId, appId, snapshot,
}: {
  orgId?: string
  appId?: string
  snapshot?: PublishedSnapshot
}) {
  const qc = useQueryClient()
  const { status, progress, lastSyncedAt, message, tables, failedCount, customPageCount, sectionCount, attachmentCount, attachmentBytes, errors, appSummaries, runAllSync } = useOfflineSyncStore()
  const [open, setOpen] = useState(false)
  const [expanded, setExpanded] = useState<string | null>(null)
  const ref = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const ready = !!orgId && !!appId && !!snapshot
  const syncing = status === 'syncing'
  const pct = progress != null ? Math.round(progress * 100) : 0

  // Sync now warms EVERY offline-enabled app the user can access (which includes
  // the open one), so the popover reflects the whole offline set. Falls back to
  // the single-app sync only if we somehow can't run the multi-app pass.
  const triggerSync = () => {
    if (syncing) return
    void runAllSync(qc, { manual: true })
  }

  // Full reconcile: drop all cached corpora and re-pull every table from
  // scratch. Heavier, but the only way to evict rows that silently left the
  // user's scope (RLS filter changes emit no tombstone) or to recover from a
  // partial/corrupt cache.
  const triggerReconcile = () => {
    if (syncing) return
    void runAllSync(qc, { manual: true, reconcile: true })
  }

  // Kick a background multi-app sync the first time the popover opens if it has
  // never run this session (e.g. the user landed straight on a deep link into
  // the portal, bypassing the launcher). Silent — no `manual` flag.
  useEffect(() => {
    if (open && appSummaries.length === 0 && status !== 'syncing') {
      void runAllSync(qc)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  let Icon = Cloud
  let iconClass = 'text-muted-foreground'
  if (syncing) { Icon = RefreshCw; iconClass = 'text-primary animate-spin' }
  else if (status === 'success') { Icon = Check; iconClass = 'text-success' }
  else if (status === 'error') { Icon = CloudOff; iconClass = 'text-destructive' }
  else if (status === 'offline') { Icon = CloudOff; iconClass = 'text-muted-foreground/50' }

  const label = syncing
    ? `Syncing ${pct}%`
    : status === 'error'
      ? 'Sync failed'
      : `Synced ${relativeTime(lastSyncedAt)}`

  // Multi-app view is the primary surface: every offline-enabled app the user
  // can access. Falls back to the single (open) app's tables only when a
  // multi-app sync hasn't populated summaries yet (e.g. offline deep-link).
  const hasMultiApp = appSummaries.length > 0
  const totalAppRecords = appSummaries.reduce((n, a) => n + a.recordCount, 0)
  const totalRecords = hasMultiApp
    ? totalAppRecords
    : tables.reduce((n, t) => n + t.recordCount, 0)
  const hasContent = hasMultiApp || tables.length > 0 || customPageCount > 0 || sectionCount > 0 || attachmentCount > 0 || errors.length > 0

  const emptyMsg = status === 'error'
    ? (message ?? 'Sync failed — tap Sync now to retry.')
    : status === 'success'
      ? 'No offline-enabled apps. Enable "Offline Access" in an app\'s settings.'
      : ready
        ? 'Not synced yet — tap Sync now.'
        : 'Open an app to cache its data.'

  const footerParts = hasMultiApp
    ? [
        `${appSummaries.length} app${appSummaries.length === 1 ? '' : 's'}`,
        failedCount > 0 ? `${failedCount} failed` : '',
      ].filter(Boolean).join(' · ')
    : [
        tables.length > 0 ? `${tables.length} table${tables.length === 1 ? '' : 's'}` : '',
        customPageCount > 0 ? `${customPageCount} custom page${customPageCount === 1 ? '' : 's'}` : '',
        failedCount > 0 ? `${failedCount} failed` : '',
      ].filter(Boolean).join(' · ')

  return (
    <div className="relative" ref={ref}>
      <button
        onClick={() => setOpen((o) => !o)}
        title="Offline sync status — click for details"
        aria-label={label}
        className={cn(
          'flex items-center gap-1.5 rounded-md px-2 py-1.5 text-xs transition-colors focus:outline-none focus:ring-2 focus:ring-ring',
          'text-muted-foreground hover:text-foreground hover:bg-secondary',
          open && 'bg-secondary text-foreground',
        )}
      >
        <Icon className={cn('h-4 w-4 shrink-0', iconClass)} />
        <span className="hidden md:inline tabular-nums">{label}</span>
        <ChevronDown className="h-3 w-3 hidden md:inline text-muted-foreground/60" />
      </button>

      {open && (
        <div className="absolute top-full right-0 mt-1 w-72 rounded-md border border-border bg-popover shadow-lg z-50 overflow-hidden">
          {/* Header */}
          <div className="px-3 py-2.5 border-b border-border">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-medium text-foreground">Offline apps</span>
              <button
                onClick={triggerSync}
                disabled={syncing}
                className={cn(
                  'flex items-center gap-1 rounded px-1.5 py-0.5 text-[11px] transition-colors',
                  'text-primary hover:bg-primary/10 disabled:text-muted-foreground/50 disabled:hover:bg-transparent disabled:cursor-default',
                )}
              >
                <RefreshCw className={cn('h-3 w-3', syncing && 'animate-spin')} />
                {syncing ? `${pct}%` : 'Sync now'}
              </button>
            </div>
            <p className="text-[11px] text-muted-foreground mt-0.5">
              {status === 'error'
                ? (message ?? 'Last sync failed.')
                : `Last synced ${relativeTime(lastSyncedAt)}`}
            </p>
          </div>

          {/* Content list */}
          {!hasContent ? (
            <p className="px-3 py-4 text-xs text-muted-foreground text-center">{emptyMsg}</p>
          ) : hasMultiApp ? (
            /* Multi-app view: one row per offline-enabled app, expandable to
               show its cached tables. */
            <div className="max-h-72 overflow-y-auto">
              {appSummaries.map((a) => {
                const AppIcon = (a.icon && PAGE_ICON_MAP[a.icon]) ? PAGE_ICON_MAP[a.icon] : LayoutDashboard
                const isOpen = expanded === a.appId
                const isCurrent = a.appId === appId
                return (
                  <div key={a.appId} className="border-b border-border/50 last:border-0">
                    <button
                      onClick={() => setExpanded(isOpen ? null : a.appId)}
                      className="w-full flex items-center gap-2 px-3 py-2 text-left hover:bg-muted/40 transition-colors"
                    >
                      <AppIcon className="h-3.5 w-3.5 text-muted-foreground/70 shrink-0" />
                      <span className="text-xs text-foreground truncate flex-1" title={a.name}>
                        {a.name}
                        {isCurrent && <span className="ml-1 text-[10px] text-muted-foreground">(current)</span>}
                      </span>
                      {a.status === 'syncing' && <RefreshCw className="h-3 w-3 text-primary animate-spin shrink-0" />}
                      {a.status === 'pending' && <span className="text-[10px] text-muted-foreground/60 shrink-0">queued</span>}
                      {a.status === 'error' && (
                        <span title="This app failed to sync">
                          <CloudOff className="h-3 w-3 text-destructive shrink-0" />
                        </span>
                      )}
                      {a.status === 'success' && (
                        <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                          {a.recordCount.toLocaleString()}
                        </span>
                      )}
                      {(a.tables.length > 0 || a.customPageCount > 0 || a.sectionCount > 0 || a.attachmentCount > 0 || a.errors.length > 0) && (
                        <ChevronDown className={cn('h-3 w-3 text-muted-foreground/50 shrink-0 transition-transform', isOpen && 'rotate-180')} />
                      )}
                    </button>
                    {isOpen && (
                      <div className="bg-muted/20 pb-1">
                        {a.tables.map((t) => (
                          <div key={t.tableId} className="flex items-center gap-2 px-3 py-1 pl-8">
                            <Database className="h-3 w-3 text-muted-foreground/50 shrink-0" />
                            <span className="text-[11px] text-foreground/90 truncate flex-1" title={t.name}>{t.name}</span>
                            {t.capped && (
                              <span title={CAPPED_HINT}>
                                <AlertTriangle className="h-3 w-3 text-warning shrink-0" />
                              </span>
                            )}
                            <span className="text-[10px] text-muted-foreground tabular-nums shrink-0">
                              {t.recordCount.toLocaleString()}
                            </span>
                          </div>
                        ))}
                        {a.customPageCount > 0 && (
                          <div className="flex items-center gap-2 px-3 py-1 pl-8">
                            <FileCode className="h-3 w-3 text-muted-foreground/50 shrink-0" />
                            <span className="text-[11px] text-foreground/90 flex-1">Custom pages</span>
                            <span className="text-[10px] text-muted-foreground tabular-nums shrink-0">{a.customPageCount}</span>
                          </div>
                        )}
                        {a.sectionCount > 0 && (
                          <div className="flex items-center gap-2 px-3 py-1 pl-8">
                            <Puzzle className="h-3 w-3 text-muted-foreground/50 shrink-0" />
                            <span className="text-[11px] text-foreground/90 flex-1">Sections</span>
                            <span className="text-[10px] text-muted-foreground tabular-nums shrink-0">{a.sectionCount}</span>
                          </div>
                        )}
                        {a.attachmentCount > 0 && (
                          <div className="flex items-center gap-2 px-3 py-1 pl-8">
                            <Paperclip className="h-3 w-3 text-muted-foreground/50 shrink-0" />
                            <span className="text-[11px] text-foreground/90 flex-1">Attachments</span>
                            <span className="text-[10px] text-muted-foreground tabular-nums shrink-0">
                              {a.attachmentCount} · {formatBytes(a.attachmentBytes)}
                            </span>
                          </div>
                        )}
                        {a.errors.length > 0 && (
                          <div className="mt-1 border-t border-border/50 pt-1">
                            {a.errors.map((e, i) => (
                              <div key={i} className="flex items-start gap-2 px-3 py-1 pl-8">
                                <AlertTriangle className="h-3 w-3 text-destructive shrink-0 mt-0.5" />
                                <span className="text-[10px] text-destructive/90 flex-1 break-words">
                                  <span className="font-medium">{e.label}</span> — {e.message}
                                </span>
                              </div>
                            ))}
                            {a.failed > a.errors.length && (
                              <p className="px-3 pl-8 py-0.5 text-[10px] text-muted-foreground/70">
                                +{a.failed - a.errors.length} more
                              </p>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          ) : (
            /* Fallback: single (open) app's tables, before a multi-app sync runs. */
            <div className="max-h-64 overflow-y-auto">
              {tables.map((t) => (
                <div
                  key={t.tableId}
                  className="flex items-center gap-2 px-3 py-1.5 border-b border-border/50 last:border-0"
                >
                  <Database className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />
                  <span className="text-xs text-foreground truncate flex-1" title={t.name}>{t.name}</span>
                  {t.capped && (
                    <span title={CAPPED_HINT}>
                      <AlertTriangle className="h-3 w-3 text-warning shrink-0" />
                    </span>
                  )}
                  <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                    {t.recordCount.toLocaleString()}
                  </span>
                </div>
              ))}
              {customPageCount > 0 && (
                <div className="flex items-center gap-2 px-3 py-1.5 border-b border-border/50 last:border-0">
                  <FileCode className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />
                  <span className="text-xs text-foreground flex-1">Custom pages</span>
                  <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                    {customPageCount}
                  </span>
                </div>
              )}
              {sectionCount > 0 && (
                <div className="flex items-center gap-2 px-3 py-1.5 border-b border-border/50 last:border-0">
                  <Puzzle className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />
                  <span className="text-xs text-foreground flex-1">Sections</span>
                  <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                    {sectionCount}
                  </span>
                </div>
              )}
              {attachmentCount > 0 && (
                <div className="flex items-center gap-2 px-3 py-1.5 border-b border-border/50 last:border-0">
                  <Paperclip className="h-3.5 w-3.5 text-muted-foreground/60 shrink-0" />
                  <span className="text-xs text-foreground flex-1">Attachments</span>
                  <span className="text-[11px] text-muted-foreground tabular-nums shrink-0">
                    {attachmentCount} · {formatBytes(attachmentBytes)}
                  </span>
                </div>
              )}
              {errors.length > 0 && (
                <div className="border-t border-border/50">
                  {errors.map((e, i) => (
                    <div key={i} className="flex items-start gap-2 px-3 py-1.5">
                      <AlertTriangle className="h-3.5 w-3.5 text-destructive shrink-0 mt-0.5" />
                      <span className="text-[11px] text-destructive/90 flex-1 break-words">
                        <span className="font-medium">{e.label}</span> — {e.message}
                      </span>
                    </div>
                  ))}
                  {failedCount > errors.length && (
                    <p className="px-3 py-0.5 text-[11px] text-muted-foreground/70">
                      +{failedCount - errors.length} more
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Footer */}
          {hasContent && (
            <div className="px-3 py-2 border-t border-border bg-muted/30 flex items-center justify-between">
              <span className="text-[11px] text-muted-foreground">{footerParts}</span>
              <span className="text-[11px] font-medium text-foreground tabular-nums">
                {totalRecords.toLocaleString()} records
              </span>
            </div>
          )}

          {/* Full reconcile — clears the cache and re-pulls everything. Placed
              last and understated since it's the heavier, occasional action. */}
          <button
            onClick={triggerReconcile}
            disabled={syncing}
            className={cn(
              'w-full flex items-center gap-1.5 px-3 py-2 border-t border-border text-[11px] transition-colors',
              'text-muted-foreground hover:bg-muted/50 hover:text-foreground',
              'disabled:text-muted-foreground/40 disabled:hover:bg-transparent disabled:cursor-default',
            )}
            title="Clear cached offline data and rebuild it from scratch. Use if data looks stale or out of sync."
          >
            <RotateCcw className={cn('h-3 w-3 shrink-0', syncing && 'animate-spin')} />
            Full reconcile
            <span className="ml-auto text-muted-foreground/60">rebuild all</span>
          </button>
        </div>
      )}
    </div>
  )
}
