/**
 * PublishedPortal — standalone end-user view of a published Pike app.
 * Shown at /published/:orgId/:appId/:pageId?
 * No AppShell chrome — has its own sidebar with app name, pages list, and logout.
 */
import { useState, useEffect, useLayoutEffect, useCallback, useMemo, useRef } from 'react'
import { useParams, useNavigate, useLocation, Navigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  LayoutDashboard, LogOut, FileText,
  Bell, MessageSquare, CheckCheck, Trash2, ThumbsUp, ThumbsDown,
  Sun, Moon, Monitor, ChevronDown, User as UserIcon, Sparkles, Waves, Leaf, Heart, Flame, Wand2, CloudSun, Sprout, Flower, Sunset,
  PanelLeftClose, PanelLeftOpen, Search, X, Maximize2, Minimize2, MoreHorizontal,
  WifiOff, AlertCircle, LayoutGrid, Home,
} from 'lucide-react'
import { useTheme } from 'next-themes'
import { authApi } from '@/api/auth'
import { appsApi } from '@/api/apps'
import { notificationsApi, approvalsApi, extractApprovalId, cleanMessage } from '@/api/notifications'
import { publishingApi, type SnapshotDashboard } from '@/api/publishing'
import { CustomPageFrame } from '@/components/custom-page/CustomPageFrame'
import { pikeEmit } from '@/components/custom-page/pikeBroker'
import { encodeNavQuery, pageParamsFromUrl } from '@/utils/navParams'
import { AttachmentAppProvider } from '@/components/tables/AttachmentContext'
import { useAuthStore } from '@/store/authStore'
import { useAppStore } from '@/store/appStore'
import type { TabDef, WidgetDef, RowDef, CellDef } from '@/pages/dashboards/DashboardBuilderPage'
import { WidgetCard } from '@/pages/dashboards/DashboardViewPage'
import { PublishedSectionsContext, PublishedFormsContext, PublishedReportsContext, PortalNavContext } from '@/pages/dashboards/publishedContexts'
import type { CustomPageContent } from '@/types'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import { AIChatPage } from '@/pages/apps/AIChatPage'
import { GlobalFilterPanel } from '@/components/ui/GlobalFilterPanel'
import { PublishedSearch } from '@/pages/published/PublishedSearch'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { formatDateTime } from '@/utils/formatters'
import { PublishedPWAController } from '@/pages/published/PublishedPWAController'
import { IosInstallHint } from '@/components/published/IosInstallHint'
import { OfflineSyncButton } from '@/components/published/OfflineSyncButton'
import { clearPublishedQueryCache } from '@/pages/published/PublishedQueryClientProvider'
import { CrossFilterProvider } from '@/components/dashboards/CrossFilterBar'
import { isPageHidden } from '@/pages/dashboards/pageLayout'
import { NavTrail } from '@/components/layout/NavTrail'
import { useNavTrail, crumbNavigator, type Crumb } from '@/components/layout/useNavTrail'
import { orderPages, readPortalConfig } from '@/pages/published/portalConfig'
// Row column count → responsive grid: every page collapses to one column on a
// phone, 2 at `sm`, and the authored count at `md`. Shared with the
// authenticated page renderer so both surfaces stack identically.
import {
  rowGridClass, rowLayout, stripDuplicateTitle, isStretchHeight,
  visibleRowCells, widgetRoleGate, roleAllows,
} from '@/components/dashboards/widgetPresentation'
import { WidgetRefreshProvider } from '@/components/dashboards/WidgetRefreshProvider'
import { membersApi } from '@/api/members'
import type { PageLayoutMeta } from '@/pages/dashboards/pageLayout'
import { BrandLogo } from '@/components/layout/BrandLogo'

// ── Page renderer ─────────────────────────────────────────────────────────────

function PageRenderer({ orgId, appId, pageId, snapshotPage, onNavigatePage, onListPages, onBack, canGoBack }: {
  orgId: string; appId: string; pageId: string
  snapshotPage?: SnapshotDashboard
  onNavigatePage?: (pageId: string, params?: Record<string, unknown> | null) => void
  onListPages?: () => Array<{ id: string; name: string }>
  // Pike.back() for a custom page — the portal's own, so a page that draws its
  // own back control retraces exactly what the header button would.
  onBack?: () => void
  canGoBack?: boolean
}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const [activeTabId, setActiveTabId] = useState<string | null>(null)

  const layout = snapshotPage?.layout as ({ tabs?: TabDef[] } & PageLayoutMeta) | undefined
  const tabs: TabDef[] = layout?.tabs ?? []

  // Who is looking, for `config.visible_to_roles`. The portal is authenticated,
  // and `/my-membership` is served to any app member including a portal-only
  // one, so this resolves here exactly as it does in the authenticated shell.
  // A failure leaves `viewer` undefined, which means "show it" — this hides
  // widgets, it does not secure them.
  const { data: viewer, isPending: viewerPending } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId),
    enabled: !!appId,
    staleTime: 60_000,
    retry: false,
  })
  const gatePending = !!appId && viewerPending

  // Honor ?tab= from the URL (set by global search). If ?widget= is present, scroll to it after the tab activates.
  const urlTabId = searchParams.get('tab')
  const urlWidgetId = searchParams.get('widget')
  useEffect(() => {
    if (urlTabId && tabs.some((t) => t.id === urlTabId)) {
      setActiveTabId(urlTabId)
    }
  }, [urlTabId, pageId, tabs])

  useEffect(() => {
    if (!urlWidgetId) return
    const el = document.getElementById(`widget-${urlWidgetId}`)
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' })
      el.classList.add('ring-2', 'ring-primary', 'ring-offset-2', 'ring-offset-background')
      const t = setTimeout(() => el.classList.remove('ring-2', 'ring-primary', 'ring-offset-2', 'ring-offset-background'), 2000)
      // Strip the params so refresh / further nav is clean
      const next = new URLSearchParams(searchParams)
      next.delete('tab'); next.delete('widget')
      setSearchParams(next, { replace: true })
      return () => clearTimeout(t)
    } else {
      // Tab may not have rendered yet — strip on next tick anyway so it doesn't loop
      const next = new URLSearchParams(searchParams)
      next.delete('tab'); next.delete('widget')
      setSearchParams(next, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlWidgetId, activeTabId])

  // If only ?tab= was set (no widget), strip it after activation
  useEffect(() => {
    if (urlTabId && !urlWidgetId && activeTabId === urlTabId) {
      const next = new URLSearchParams(searchParams)
      next.delete('tab')
      setSearchParams(next, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlTabId, urlWidgetId, activeTabId])

  const effectiveTabId = activeTabId ?? tabs[0]?.id
  const rawTab = tabs.find((t) => t.id === effectiveTabId) ?? tabs[0]

  // The portal header prints the page name, so a leading title widget repeating
  // it is dropped here exactly as the authenticated renderer drops it. Its
  // subtitle becomes the page's one-line summary.
  const { tab: activeTab, removed: titleEcho } = useMemo(
    () => stripDuplicateTitle(rawTab, snapshotPage?.name),
    [rawTab, snapshotPage?.name],
  )
  const pageDescription = titleEcho?.config?.text_secondary ?? null

  // Navigation params from Pike.navigate (?pp=) — the ?tab=/?widget= strip
  // effects above delete only their own keys, so pp survives them.
  // Plus the native drill params (`?record=`, `?filters=`/`?filter_table=`), so
  // a standard widget drilling into a custom page reaches Pike.params() too.
  const pikeParams = useMemo(() => pageParamsFromUrl(searchParams), [searchParams])

  // Custom (AI-built) pages: render the published HTML/CSS/JS in the same
  // sandboxed iframe used everywhere else. Fills the content area.
  if (snapshotPage?.page_kind === 'custom') {
    return (
      <div className="flex-1 flex flex-col min-h-0">
        <CustomPageFrame
          content={snapshotPage.custom_content ?? null}
          orgId={orgId}
          appId={appId}
          title={snapshotPage.name}
          className="w-full h-full flex-1 border-0 bg-background"
          params={pikeParams}
          onNavigatePage={onNavigatePage}
          onListPages={onListPages}
          onBack={onBack}
          canGoBack={canGoBack}
        />
      </div>
    )
  }

  return (
    <div className="flex-1 flex flex-col min-h-0 p-3 sm:p-6 overflow-y-auto">
      {/* Page title */}
      <div className="mb-4">
        <h1 className="text-xl font-semibold text-foreground">{snapshotPage?.name}</h1>
        {pageDescription && <p className="text-sm text-muted-foreground mt-0.5">{pageDescription}</p>}
      </div>

      {/* Tab bar */}
      {tabs.length > 1 && (
        <div className="flex items-center gap-0.5 border-b border-border mb-5">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              onClick={() => setActiveTabId(tab.id)}
              className={cn(
                'px-4 py-2 text-sm border-b-2 transition-colors',
                tab.id === effectiveTabId
                  ? 'border-primary text-primary font-medium'
                  : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              {tab.label}
            </button>
          ))}
        </div>
      )}

      {/* Widgets. Same chart cross-filter provider the authenticated page uses —
          keyed on the tab so switching tabs drops the selection. */}
      {/* The page's default auto-refresh cadence; each WidgetCard nests its own
          `config.refresh_seconds` inside this one. */}
      <WidgetRefreshProvider seconds={layout?.refresh_seconds}>
      <CrossFilterProvider key={effectiveTabId} orgId={orgId}>
      {!activeTab || (!activeTab.rows?.length && !activeTab.widgets?.length) ? (
        <div className="flex flex-col items-center justify-center py-24 text-center">
          <FileText className="h-10 w-10 text-muted-foreground/20 mb-3" />
          <p className="text-sm text-muted-foreground">This page has no content yet.</p>
        </div>
      ) : activeTab.rows ? (
        // When any row holds a full-page widget, let the rows container grow so
        // that row can flex-fill the remaining page height (a fixed min-height
        // alone leaves a gap below). Pages without a full widget keep their
        // natural content-driven stacking.
        <div className={cn('space-y-4', activeTab.rows.some((r) => r.cells?.some((c) => isStretchHeight(c.widget))) && 'flex flex-col flex-1 min-h-0')}>
          {activeTab.rows.map((row: RowDef) => {
            // Role-gated cells drop out before layout, so a row whose widgets
            // are all hidden collapses rather than leaving an empty band.
            const cells = visibleRowCells(row, viewer, gatePending)
            if (!cells) return null
            const hasFull = cells.some((c) => isStretchHeight(c.widget))
            const rowGrid = rowLayout(row)
            return (
            <div key={row.id} className={rowGrid.gridClass + ' gap-4' + (hasFull ? ' flex-1 min-h-0' : '')}>
              {cells.map((cell: CellDef) => (
                // A full-page widget must stretch to the row height, so its cell
                // spans all columns and becomes a flex column the card fills —
                // replacing, not joining, whatever width the cell asked for.
                <div key={cell.id} className={isStretchHeight(cell.widget) ? 'col-span-full flex flex-col min-h-0' : (rowGrid.spanClass(cell) || undefined)}>
                  {cell.widget && <WidgetCard id={`widget-${cell.widget.id}`} widget={{ ...cell.widget, col_span: 4 }} orgId={orgId} appId={appId} maximizable fill />}
                </div>
              ))}
            </div>
            )
          })}
        </div>
      ) : (
        <div className={rowGridClass(4) + ' gap-4'}>
          {(activeTab.widgets ?? [])
            .filter((widget: WidgetDef) => {
              const gate = widgetRoleGate(widget)
              return gate.length === 0 ? true : !gatePending && roleAllows(gate, viewer)
            })
            .map((widget: WidgetDef) => (
              <WidgetCard key={widget.id} id={`widget-${widget.id}`} widget={widget} orgId={orgId} appId={appId} maximizable fill />
            ))}
        </div>
      )}
      </CrossFilterProvider>
      </WidgetRefreshProvider>
    </div>
  )
}

// ── Notifications panel ───────────────────────────────────────────────────────

function ApprovalButtons({ approvalId, onDecision }: { approvalId: string; onDecision: () => void }) {
  const [decided, setDecided] = useState<'approved' | 'rejected' | null>(null)

  const approveMutation = useMutation({
    mutationFn: () => approvalsApi.approve(approvalId),
    onSuccess: () => { setDecided('approved'); onDecision() },
  })
  const rejectMutation = useMutation({
    mutationFn: () => approvalsApi.reject(approvalId),
    onSuccess: () => { setDecided('rejected'); onDecision() },
  })

  if (decided) {
    return (
      <p className={cn('text-xs mt-2 font-medium', decided === 'approved' ? 'text-success' : 'text-destructive')}>
        {decided === 'approved' ? '✓ Approved' : '✗ Rejected'}
      </p>
    )
  }

  return (
    <div className="flex items-center gap-2 mt-2" onClick={(e) => e.stopPropagation()}>
      <Button
        size="sm"
        variant="outline"
        className="h-7 text-xs gap-1.5 text-success border-success/40 hover:bg-success/10"
        onClick={() => approveMutation.mutate()}
        isLoading={approveMutation.isPending}
        disabled={rejectMutation.isPending}
      >
        <ThumbsUp className="h-3 w-3" />
        Approve
      </Button>
      <Button
        size="sm"
        variant="outline"
        className="h-7 text-xs gap-1.5 text-destructive border-destructive/40 hover:bg-destructive/10"
        onClick={() => rejectMutation.mutate()}
        isLoading={rejectMutation.isPending}
        disabled={approveMutation.isPending}
      >
        <ThumbsDown className="h-3 w-3" />
        Reject
      </Button>
    </div>
  )
}

function NotificationsPanel() {
  const qc = useQueryClient()

  const { data: notifications = [] } = useQuery({
    queryKey: ['notifications'],
    queryFn: () => notificationsApi.list(50),
    staleTime: 15_000,
  })

  const markRead = useMutation({
    mutationFn: (id: string) => notificationsApi.markRead(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })

  const markAll = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })

  const del = useMutation({
    mutationFn: (id: string) => notificationsApi.delete(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })

  const unread = notifications.filter((n) => !n.is_read)

  return (
    <div className="flex-1 flex flex-col min-h-0 p-6">
      <div className="flex items-center justify-between mb-5">
        <div>
          <h1 className="text-xl font-semibold text-foreground">Notifications</h1>
          {unread.length > 0 && (
            <p className="text-sm text-muted-foreground mt-0.5">{unread.length} unread</p>
          )}
        </div>
        {unread.length > 0 && (
          <Button variant="outline" size="sm" onClick={() => markAll.mutate()}>
            <CheckCheck className="h-3.5 w-3.5" />
            Mark all read
          </Button>
        )}
      </div>

      {notifications.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-24 text-center">
          <Bell className="h-10 w-10 text-muted-foreground/20 mb-3" />
          <p className="text-sm text-muted-foreground">No notifications yet</p>
        </div>
      ) : (
        <div className="space-y-2 overflow-y-auto">
          {notifications.map((n) => {
            const approvalId = extractApprovalId(n.message)
            const displayMessage = cleanMessage(n.message)
            return (
              <div
                key={n.id}
                onClick={() => !n.is_read && markRead.mutate(n.id)}
                className={cn(
                  'rounded-lg border border-border p-4 flex items-start gap-3 cursor-pointer transition-colors',
                  n.is_read ? 'bg-card' : 'bg-accent/5 border-accent/30',
                )}
              >
                <div className={cn('h-2 w-2 rounded-full mt-1.5 shrink-0', n.is_read ? 'bg-transparent' : 'bg-accent')} />
                <div className="flex-1 min-w-0">
                  <p className={cn('text-sm', n.is_read ? 'text-foreground' : 'text-foreground font-medium')}>{n.title}</p>
                  <p className="text-xs text-muted-foreground mt-0.5">{displayMessage}</p>
                  {approvalId && (
                    <ApprovalButtons
                      approvalId={approvalId}
                      onDecision={() => {
                        markRead.mutate(n.id)
                        qc.invalidateQueries({ queryKey: ['notifications'] })
                      }}
                    />
                  )}
                  <p className="text-[10px] text-muted-foreground/60 mt-1">{formatDateTime(n.created_at)}</p>
                </div>
                <button
                  onClick={(e) => { e.stopPropagation(); del.mutate(n.id) }}
                  className="text-muted-foreground/40 hover:text-destructive transition-colors"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ── Published Portal (main export) ────────────────────────────────────────────

type ToolView = 'notifications' | null

export function PublishedPortal() {
  const { orgId, appId, pageId } = useParams<{ orgId: string; appId: string; pageId?: string }>()
  const navigate = useNavigate()
  const location = useLocation()
  const { token, logout } = useAuthStore()
  const { setCurrentApp } = useAppStore()
  const [toolView, setToolView] = useState<ToolView>(null)
  const [userMenuOpen, setUserMenuOpen] = useState(false)
  // Top-tabs overflow. The strip scrolls, but its scrollbar is hidden, so with
  // more tabs than fit there was no affordance at all: a mouse user could not
  // see — let alone reach — the pages past the right edge. When the strip
  // overflows we surface an "All pages" menu beside it that lists every one.
  const [tabsMenuOpen, setTabsMenuOpen] = useState(false)
  const [tabsOverflow, setTabsOverflow] = useState(false)
  const tabStripRef = useRef<HTMLElement | null>(null)
  // Whether there is a portal page to go back TO. Every move inside the portal
  // — a tab, a sidebar page, a chart drilling into a filtered page, a row
  // opening its record page — is a router push, so the browser's own Back
  // already retraces it; what was missing was an on-screen way to do it. An
  // installed PWA, a kiosk browser and most tablets show no browser chrome at
  // all, which leaves a drilled-into record page with no exit except the
  // sidebar — and in `tabs` / `none` mode, no exit at all.
  //
  // React Router stamps a monotonically increasing `idx` into history state.
  // The entry index is whatever it was when this portal mounted, so
  // `idx > entry` means every entry in between is one we pushed and
  // `navigate(-1)` is guaranteed to land back inside the app. If `idx` isn't
  // there (a memory history, an old session), the button stays hidden rather
  // than risk walking the user out of the portal entirely.
  const backEntryIdxRef = useRef<number | null>(null)
  const [canGoBack, setCanGoBack] = useState(false)
  // Start collapsed on phone-sized viewports so the sidebar drawer is closed
  // by default — the user opens it with the hamburger. On desktop (md+) we
  // keep the original "always-expanded" default so existing users see no change.
  const [collapsed, setCollapsed] = useState(() => {
    if (typeof window === 'undefined') return false
    return window.innerWidth < 768
  })
  const [searchOpen, setSearchOpen] = useState(false)
  const [pageFilter, setPageFilter] = useState('')
  const [aiChatOpen, setAiChatOpen] = useState(false)
  const [aiChatMaximized, setAiChatMaximized] = useState(false)
  const [isOffline, setIsOffline] = useState(() => typeof navigator !== 'undefined' && !navigator.onLine)
  const [sessionExpired, setSessionExpired] = useState(false)

  // Track connectivity for the offline banner.
  useEffect(() => {
    const goOnline = () => { setIsOffline(false); setSessionExpired(false) }
    const goOffline = () => setIsOffline(true)
    window.addEventListener('online', goOnline)
    window.addEventListener('offline', goOffline)
    return () => {
      window.removeEventListener('online', goOnline)
      window.removeEventListener('offline', goOffline)
    }
  }, [])

  // The client.ts interceptor fires this instead of redirecting to /login when
  // a 401 happens while offline — so we show a banner rather than loop.
  useEffect(() => {
    const onExpired = () => setSessionExpired(true)
    window.addEventListener('pike:auth-expired', onExpired)
    return () => window.removeEventListener('pike:auth-expired', onExpired)
  }, [])

  const qc = useQueryClient()
  const { theme, setTheme } = useTheme()

  const { data: currentUser } = useQuery({
    queryKey: ['me'],
    queryFn: () => authApi.me(),
    staleTime: 300_000,
    enabled: !!token,
  })
  // Publish the signed-in user to the auth store, as the builder's AppShell
  // does. Grids, forms and custom pages read the user from there to preview
  // `{{current_user}}` defaults and user auto-fill — without it a new row's
  // "Requested By" showed blank in the portal (the server still filled it).
  const setAuthUser = useAuthStore((s) => s.setUser)
  useEffect(() => {
    if (currentUser) setAuthUser(currentUser)
  }, [currentUser, setAuthUser])

  // Auth guard — preserve the current URL so login can redirect back. Stash to
  // sessionStorage too so the destination survives the SSO full-page redirect.
  if (!token) {
    const dest = location.pathname + location.search
    try { sessionStorage.setItem('pike_post_login_redirect', dest) } catch { /* ignore */ }
    return <Navigate to="/login" state={{ from: dest }} replace />
  }

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  // Sync app into store so GlobalFilterPanel and useScopeChain can access filter_chain config
  useEffect(() => {
    if (app) setCurrentApp(app)
    return () => setCurrentApp(null)
  }, [app, setCurrentApp])

  const { data: snapshot, isLoading: pagesLoading } = useQuery({
    queryKey: ['published-snapshot', orgId, appId],
    queryFn: () => publishingApi.getPublishedSnapshot(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  // Snapshot pages in the live Page Order from App Settings — no republish needed.
  const pages: SnapshotDashboard[] = useMemo(
    () => orderPages(snapshot?.snapshot.dashboards ?? [], app?.config),
    [snapshot, app?.config],
  )

  // ── Author-controlled chrome (app.config.portal) ────────────────────────────
  // Read live from the app row, not the snapshot, so a settings change shows up
  // without a republish. Every field defaults to the portal's original
  // behaviour, so an app that never configured this is untouched.
  const portal = useMemo(() => readPortalConfig(app?.config), [app?.config])

  // The shell page frames every OTHER page, so it must be a custom page that
  // exists in the published snapshot. Anything else (deleted, unpublished, a
  // standard page) is ignored rather than blanking the portal.
  const shellPage = useMemo(() => {
    if (!portal.shell_page_id) return null
    const hit = pages.find((p) => p.id === portal.shell_page_id)
    return hit?.page_kind === 'custom' ? hit : null
  }, [pages, portal.shell_page_id])

  // A shell supplies the navigation, so the built-in chrome stands down.
  const navMode = shellPage ? 'none' : portal.nav_mode

  // The app's own palette, applied as a DEFAULT rather than a lock.
  //
  // next-themes keeps one theme for the whole origin, so without this a
  // published app opens in whatever the viewer last picked in some other app,
  // and an app the builder deliberately dressed in green shows up midnight
  // blue. Applying it on every render would be the opposite mistake: the theme
  // toggle would snap back the instant anything re-rendered.
  //
  // So it is applied once per app per browser session, recorded against the
  // VALUE as well as the app id — an owner who changes the app theme sees the
  // new one take effect, while a viewer who reaches for the toggle keeps their
  // choice for the rest of the session.
  useEffect(() => {
    if (!appId || !portal.theme) return
    const key = `pike:portal-theme:${appId}`
    try {
      if (sessionStorage.getItem(key) === portal.theme) return
      sessionStorage.setItem(key, portal.theme)
    } catch {
      // Private-mode / blocked storage: fall through and apply it. Being
      // slightly too eager beats never showing the app its own colours.
    }
    setTheme(portal.theme)
  }, [appId, portal.theme, setTheme])

  // ⌘K opens search. An app that hides the search button hides the shortcut with
  // it — otherwise the panel opens with no header affordance to reach or explain it.
  useEffect(() => {
    if (!portal.show_search) return
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault()
        setSearchOpen(true)
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [portal.show_search])

  // Pages the sidebar/tabs and search offer. A hidden page is still rendered
  // when something navigates to it by id (a drill-down, a record target, Pike
  // .navigate) — it just isn't advertised. `pages` stays the lookup set. The
  // shell is chrome, never a destination.
  const navPages = useMemo(
    () => pages.filter((p) => !isPageHidden(p.layout) && p.id !== shellPage?.id),
    [pages, shellPage],
  )

  // Does the tab strip have tabs past its right edge? Measured, because it
  // depends on the rendered width of every page name, the viewport, and how
  // much room the action cluster leaves. Laid out before paint so the overflow
  // button doesn't flash in on the frame after the tabs.
  //
  // This can't oscillate: showing the button narrows the strip, which can only
  // keep it overflowing, and hiding it widens the strip, which can only keep it
  // fitting. The 1px slack absorbs sub-pixel layout rounding.
  useLayoutEffect(() => {
    const strip = tabStripRef.current
    if (navMode !== 'tabs' || !strip) { setTabsOverflow(false); return }
    const measure = () => setTabsOverflow(strip.scrollWidth > strip.clientWidth + 1)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(strip)
    return () => ro.disconnect()
  }, [navMode, navPages])

  // Keep the active tab in view. Navigation doesn't always come from the strip
  // — a widget drill-down, Pike.navigate, a bookmarked URL — and landing on a
  // page whose tab is scrolled out of sight reads as "my page isn't in the
  // nav". `block: 'nearest'` keeps this horizontal; the page itself must not
  // scroll.
  useEffect(() => {
    if (navMode !== 'tabs' || !pageId) return
    tabStripRef.current
      ?.querySelector(`[data-tab-page="${CSS.escape(pageId)}"]`)
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' })
  }, [navMode, pageId, navPages])

  // Track how deep into its own history the portal is — see `canGoBack`.
  // Keyed on `location.key`, which changes on every navigation including a
  // replace, so the depth is re-read whenever the entry does.
  useEffect(() => {
    const idx = (window.history.state as { idx?: number } | null)?.idx
    if (typeof idx !== 'number') return
    if (backEntryIdxRef.current === null) backEntryIdxRef.current = idx
    setCanGoBack(idx > backEntryIdxRef.current)
  }, [location.key])

  // Frozen section content from the snapshot, keyed by id — fed to embedded
  // `section` widgets so the portal shows the PUBLISHED version, never the
  // author's live draft. Always an object (never null) so the widget knows it's
  // running in the portal even when the app has no sections.
  const publishedSections = useMemo<Record<string, CustomPageContent | null>>(() => {
    const out: Record<string, CustomPageContent | null> = {}
    for (const s of snapshot?.snapshot.sections ?? []) out[s.id] = s.content ?? null
    return out
  }, [snapshot])

  const publishedForms = useMemo(() => {
    const out: Record<string, import('@/api/publishing').SnapshotForm> = {}
    for (const f of snapshot?.snapshot.forms ?? []) out[f.id] = f
    return out
  }, [snapshot])

  const publishedReports = useMemo(() => {
    const out: Record<string, import('@/api/publishing').SnapshotReport> = {}
    for (const r of snapshot?.snapshot.reports ?? []) out[r.id] = r
    return out
  }, [snapshot])

  const { data: unreadCount = 0 } = useQuery({
    queryKey: ['notifications-unread'],
    queryFn: () => notificationsApi.unreadCount(),
    staleTime: 30_000,
    refetchInterval: 60_000,
  })

  // Pike.listPages() from any custom page in the portal — served from the
  // snapshot, so it lists what the portal actually navigates to (published,
  // nav-visible, shell excluded) and needs no designer-scoped request.
  const handleListPages = useCallback(
    () => navPages.map((p) => ({ id: p.id, name: p.name })),
    [navPages],
  )

  // All frames in this group hear the host's `pike:page`. The shell is the only
  // member today; keying by app keeps it scoped if that ever changes.
  const shellBrokerKey = `portal-shell:${appId}`
  const activePage = pageId ? pages.find((p) => p.id === pageId) : undefined

  // Where the user has been inside this portal, drawn as a breadcrumb above the
  // page. This is the portal's way out of a drill-down: the header has no Back
  // button, and on the devices this portal is built for — an installed PWA, a
  // kiosk, a tablet — there is no browser chrome either. Each crumb stores
  // `pathname + search`, so a drilled-in URL (`?record=`, `?filters=`) comes
  // back exactly as it was left.
  const trail = useNavTrail(`published:${appId}`, activePage?.name)
  // Is there anywhere to go back to? Drives the header's Back button, and rides
  // out to a shell page (as `canBack`) so it can show or hide a back control of
  // its own. An open tool panel counts: it is not a history entry, but it IS
  // the last move the user made, so Back closes it first.
  const backAvailable = canGoBack || !!toolView
  const emitActivePage = useCallback(() => {
    pikeEmit(shellBrokerKey, 'pike:page', activePage
      ? { id: activePage.id, name: activePage.name, canBack: backAvailable }
      : { id: null, name: null, canBack: backAvailable })
  }, [shellBrokerKey, activePage, backAvailable])

  // Tell the shell which page is showing, and whether Back has anywhere to go.
  // It never reloads across navigation (stable key, no `params`), so this event
  // is the only thing that moves — and `onReady` covers the other direction, a
  // shell that mounts mid-session.
  // NOTE: every hook must sit above the redirect below — nothing after it runs
  // on the render that redirects.
  useEffect(() => {
    if (shellPage) emitActivePage()
  }, [shellPage, emitActivePage])

  // The page the portal opens on. The author's choice wins; resolution is
  // against `pages` rather than `navPages` so a HIDDEN page can be the home
  // page — `hidden` means "not advertised in nav", and naming one home is an
  // explicit decision. The fallback still guards the accidental case, where
  // landing on a hidden page would show it with no record/filter context.
  const homePage =
    pages.find((p) => p.id === portal.home_page_id && p.id !== shellPage?.id)
    ?? navPages[0]

  // The trail always starts at the home page, even on a cold deep link. A
  // bookmarked record page has no history behind it, and "you are here, with no
  // way out" is the dead end the old Back button left — it hid itself in
  // exactly that case. The home crumb carries no `idx` (there is no history
  // entry to return to), so clicking it pushes.
  const homePath = homePage ? `/published/${orgId}/${appId}/${homePage.id}` : null
  const crumbs: Crumb[] = [
    ...(homePage && homePath && trail[0]?.path !== homePath
      ? [{ path: homePath, label: homePage.name }]
      : []),
    ...trail,
    // An open panel is where the user is, but it is local state rather than a
    // route, so it ends the trail as a label with nowhere to click to.
    ...(toolView === 'notifications' ? [{ path: '', label: 'Notifications' }] : []),
  ]
  const goToCrumb = crumbNavigator(navigate)
  const handleCrumb = (crumb: Crumb) => {
    // A panel closes before anything moves: it sits on top of the page, so the
    // page's own crumb means "close this", not "navigate".
    const wasTool = !!toolView
    setToolView(null)
    if (crumb.path && !(wasTool && crumb.path === location.pathname + location.search)) {
      goToCrumb(crumb)
    }
  }

  // Auto-navigate to the home page if no pageId and no tool view active.
  if (!pageId && !toolView && homePage) {
    return <Navigate to={`/published/${orgId}/${appId}/${homePage.id}`} replace />
  }

  // A page this member's role can't view is not in their snapshot (the server
  // removes it), so a bookmarked or shared link to it lands on the home page
  // rather than an empty frame.
  if (pageId && !toolView && snapshot && !pagesLoading && !activePage && homePage && homePage.id !== pageId) {
    return <Navigate to={`/published/${orgId}/${appId}/${homePage.id}`} replace />
  }

  const handleLogout = () => {
    // Wipe the portal's persisted offline cache so the next user on this device
    // can't restore this user's cached data.
    void clearPublishedQueryCache()
    logout()
    navigate('/login', { state: { from: location.pathname + location.search }, replace: true })
  }

  const handlePageClick = (pid: string) => {
    setToolView(null)
    navigate(`/published/${orgId}/${appId}/${pid}`)
    // On phone-sized viewports the sidebar is an overlay drawer; close it
    // after navigation so the user actually sees the page they tapped.
    // Desktop (md+) keeps its sidebar open since it doesn't cover content.
    if (typeof window !== 'undefined' && window.innerWidth < 768) {
      setCollapsed(true)
    }
  }

  // Pike.navigate() from a custom page — resolve against the SNAPSHOT's pages
  // (fully client-side, so it works offline) and stay under /published/.
  // Throwing here rejects the page's Pike.navigate promise cleanly.
  const handleNavigatePage = (target: string, navParams?: Record<string, unknown> | null) => {
    const want = target.toLowerCase()
    const hit = pages.find((p) => p.id === target)
      ?? pages.find((p) => (p.name ?? '').toLowerCase() === want)
    if (!hit) throw new Error(`Pike.navigate: unknown page "${target}"`)
    setToolView(null)
    // Reserved keys ride as native params here as well — a published page must
    // drill exactly like the authenticated one.
    navigate(`/published/${orgId}/${appId}/${hit.id}${encodeNavQuery(navParams)}`)
  }

  // One step back, portal-safe: an open notifications/search panel is closed
  // first (it is the last move the user made, even though it never became a
  // history entry), and only then is the history walked. Shared by the header
  // button and by `Pike.back()` from a custom or shell page, so both behave
  // identically — and neither can step outside the portal, since `canGoBack`
  // is measured against the entry the portal mounted on.
  const goBack = () => {
    if (toolView) setToolView(null)
    else navigate(-1)
  }

  const toggleTool = (tool: ToolView) => {
    setToolView((prev) => prev === tool ? null : tool)
    if (tool === 'notifications') {
      qc.invalidateQueries({ queryKey: ['notifications'] })
      qc.invalidateQueries({ queryKey: ['notifications-unread'] })
    }
  }

  const AppIconCmp = (app?.icon && PAGE_ICON_MAP[app.icon]) ? PAGE_ICON_MAP[app.icon] : LayoutDashboard
  const appIconColor = app?.icon_color

  // The shell's frame, rendered into whichever band `shell_position` picks. The
  // constant `key` and the absent `params` are what keep it from reloading as
  // the user moves between pages.
  const renderShell = () => shellPage && (
    <CustomPageFrame
      key="portal-shell"
      content={shellPage.custom_content ?? null}
      orgId={orgId!}
      appId={appId!}
      title={shellPage.name}
      className="w-full h-full border-0 bg-transparent"
      brokerKey={shellBrokerKey}
      onNavigatePage={handleNavigatePage}
      onListPages={handleListPages}
      onBack={goBack}
      canGoBack={backAvailable}
      onReady={emitActivePage}
    />
  )

  return (
    <AttachmentAppProvider value={appId}>
    <PublishedFormsContext.Provider value={publishedForms}>
    <PublishedReportsContext.Provider value={publishedReports}>
    <PublishedSectionsContext.Provider value={publishedSections}>
    {/* Sections are rendered by the shared `WidgetCard`, so a `Pike.navigate()`
        from inside one would otherwise hit CustomPageFrame's builder-URL
        fallback and drop the viewer out of the portal. Same handlers the
        page-level frame gets, so a section drills exactly like a page. */}
    <PortalNavContext.Provider value={{ onNavigatePage: handleNavigatePage, onListPages: handleListPages, onBack: goBack, canGoBack: backAvailable }}>
    <PublishedPWAController orgId={orgId} appId={appId} snapshot={snapshot} offlineEnabled={!!app?.config?.offline_enabled} />
    <IosInstallHint />
    {/* The Toaster is mounted once at the App root — a second one here would
        render every toast twice. */}
    <div className="flex flex-col h-screen w-screen bg-background overflow-hidden">
      {/* ── Top bar (always full-width, fixed) ─────────────────────────────── */}
      {/* h-grow-safe-top + pl/pr-safe: on an installed iOS PWA the status bar
          overlaps web content (black-translucent), so the header grows by the
          top inset and pads around the notch instead of sitting under it. */}
      <header className="h-12 h-grow-safe-top pl-safe pr-safe border-b border-border bg-card flex items-center px-4 gap-3 shrink-0">
        {navMode === 'sidebar' && (
          <button
            onClick={() => { setCollapsed((c) => !c); setUserMenuOpen(false) }}
            className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors focus:outline-none focus:ring-2 focus:ring-ring"
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed
              ? <PanelLeftOpen className="h-4 w-4" />
              : <PanelLeftClose className="h-4 w-4" />}
          </button>
        )}

        <BrandLogo className="hidden sm:block" />

        <div className="flex items-center gap-1.5 rounded-md px-2 py-1 min-w-0">
          <AppIconCmp
            className="h-3.5 w-3.5 shrink-0"
            style={appIconColor ? { color: appIconColor } : undefined}
          />
          <span className="text-sm text-foreground truncate min-w-0 sm:max-w-[240px]">
            {app?.name ?? 'App'}
          </span>
          {portal.show_version_badge && snapshot?.version_number != null && (
            <span
              className="ml-1 rounded-md border border-border bg-muted/40 px-1.5 py-0.5 text-[10px] font-mono text-muted-foreground shrink-0 hidden sm:inline"
              title={snapshot.published_at ? `Published ${formatDateTime(snapshot.published_at)}` : 'Published version'}
            >
              v{snapshot.version_number}
            </span>
          )}
        </div>

        {/* Back to home — prominent on mobile/tablet where the sidebar is hidden */}
        {portal.show_all_apps && (
          <button
            onClick={() => navigate('/published')}
            title="Back to all apps"
            className={cn(
              'flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium transition-colors',
              'text-muted-foreground hover:text-foreground hover:bg-secondary focus:outline-none focus:ring-2 focus:ring-ring',
              'border border-border/60 shrink-0',
            )}
          >
            <Home className="h-3.5 w-3.5 shrink-0" />
            <span className="hidden sm:inline">All apps</span>
          </button>
        )}

        {/* Top tabs — the sidebar's job in a horizontal strip. Scrolls rather
            than wraps, so a phone shows a few tabs and swipes to the rest. */}
        {navMode === 'tabs' ? (
          <div className="flex-1 min-w-0 flex items-center gap-1">
            <nav
              ref={tabStripRef}
              className="min-w-0 flex-1 flex items-center gap-1 overflow-x-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
            >
              {navPages.map((page) => {
                const meta = page.layout as PageLayoutMeta | undefined
                const PageIcon = (meta?.icon && PAGE_ICON_MAP[meta.icon]) ? PAGE_ICON_MAP[meta.icon] : LayoutDashboard
                const isActive = pageId === page.id && !toolView
                return (
                  <button
                    key={page.id}
                    data-tab-page={page.id}
                    onClick={() => handlePageClick(page.id)}
                    title={page.name}
                    className={cn(
                      'flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-sm transition-colors shrink-0',
                      isActive
                        ? 'bg-primary/15 text-primary font-medium'
                        : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                    )}
                  >
                    <PageIcon
                      className="h-4 w-4 shrink-0"
                      style={meta?.iconColor ? { color: meta.iconColor } : undefined}
                    />
                    <span className="truncate max-w-[160px]">{page.name}</span>
                  </button>
                )
              })}
            </nav>

            {/* The way to reach a tab that didn't fit. It lists EVERY page, not
                just the overflowing ones: which tabs are cut off shifts with
                the viewport, and a menu whose contents change as you resize is
                harder to trust than one that is always the full list. It sits
                outside the <nav> because that clips its own overflow — a
                dropdown inside it would be cut off at the strip's edge. */}
            {tabsOverflow && (
              <div className="relative shrink-0">
                <button
                  onClick={() => setTabsMenuOpen((o) => !o)}
                  title="All pages"
                  aria-haspopup="menu"
                  aria-expanded={tabsMenuOpen}
                  className={cn(
                    'flex items-center gap-1 rounded-md px-2 py-1.5 text-sm transition-colors',
                    'focus:outline-none focus:ring-2 focus:ring-ring',
                    tabsMenuOpen
                      ? 'bg-secondary text-foreground'
                      : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                  )}
                >
                  <MoreHorizontal className="h-4 w-4 shrink-0" />
                  <span className="hidden lg:inline">More</span>
                </button>

                {tabsMenuOpen && (
                  <>
                    {/* Backdrop to close on outside click */}
                    <div className="fixed inset-0 z-40" onClick={() => setTabsMenuOpen(false)} />
                    <div
                      role="menu"
                      className="absolute top-full right-0 mt-1 min-w-[220px] max-h-[70vh] overflow-y-auto rounded-md border border-border bg-popover p-1 shadow-md z-50"
                    >
                      {navPages.map((page) => {
                        const meta = page.layout as PageLayoutMeta | undefined
                        const PageIcon = (meta?.icon && PAGE_ICON_MAP[meta.icon]) ? PAGE_ICON_MAP[meta.icon] : LayoutDashboard
                        const isActive = pageId === page.id && !toolView
                        return (
                          <button
                            key={page.id}
                            role="menuitem"
                            onClick={() => { setTabsMenuOpen(false); handlePageClick(page.id) }}
                            className={cn(
                              'w-full flex items-center gap-2 rounded-md px-2 py-1.5 text-sm text-left transition-colors',
                              isActive
                                ? 'bg-primary/15 text-primary font-medium'
                                : 'text-foreground hover:bg-secondary',
                            )}
                          >
                            <PageIcon
                              className="h-4 w-4 shrink-0"
                              style={meta?.iconColor ? { color: meta.iconColor } : undefined}
                            />
                            <span className="truncate">{page.name}</span>
                          </button>
                        )
                      })}
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        ) : (
          <div className="flex-1 min-w-0" />
        )}

        {/* Action cluster — pinned so it never gets pushed off-screen on narrow
            (mobile) viewports, where the user menu was previously clipped. */}
        <div className="flex items-center gap-3 shrink-0">
        {app?.config?.offline_enabled && (
          <OfflineSyncButton orgId={orgId} appId={appId} snapshot={snapshot} />
        )}
        {portal.show_search && (
          <button
            onClick={() => setSearchOpen(true)}
            className={cn(
              'flex items-center gap-2 rounded-md border border-border bg-background px-3 py-1.5 text-sm text-muted-foreground',
              'hover:bg-surface hover:text-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-ring',
            )}
            title="Search pages, sections, and components (⌘K)"
          >
            <Search className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Search…</span>
            <kbd className="hidden sm:inline-flex items-center gap-0.5 rounded border border-border bg-muted px-1.5 py-0.5 text-[10px] font-mono text-muted-foreground/70">
              {typeof navigator !== 'undefined' && navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'} K
            </kbd>
          </button>
        )}

        {portal.show_notifications && (
          <button
            onClick={() => toggleTool('notifications')}
            className={cn(
              'relative p-1.5 rounded-md transition-colors focus:outline-none focus:ring-2 focus:ring-ring',
              toolView === 'notifications'
                ? 'bg-primary/15 text-primary'
                : 'text-muted-foreground hover:text-foreground hover:bg-secondary',
            )}
            title="Notifications"
          >
            <Bell className="h-4 w-4" />
            {unreadCount > 0 && (
              <span className="absolute -top-0.5 -right-0.5 h-4 w-4 rounded-full bg-primary text-[9px] font-bold text-primary-foreground flex items-center justify-center">
                {unreadCount > 9 ? '9+' : unreadCount}
              </span>
            )}
          </button>
        )}

        {/* User menu */}
        <div className="relative">
          <button
            onClick={() => setUserMenuOpen((o) => !o)}
            title={currentUser?.full_name || 'Account'}
            className={cn(
              'flex items-center gap-2 rounded-md px-2 py-1 text-sm transition-colors focus:outline-none focus:ring-2 focus:ring-ring',
              userMenuOpen
                ? 'bg-secondary text-foreground'
                : 'text-foreground hover:bg-secondary',
            )}
          >
            <div className="h-6 w-6 rounded-full bg-primary/20 flex items-center justify-center shrink-0">
              <UserIcon className="h-3.5 w-3.5 text-primary" />
            </div>
            <span className="text-sm text-foreground max-w-[160px] truncate hidden sm:inline">
              {currentUser?.full_name || currentUser?.email || 'Account'}
            </span>
            <ChevronDown className="h-3.5 w-3.5 text-muted-foreground hidden sm:inline" />
          </button>

          {userMenuOpen && (
            <>
              {/* Backdrop to close on outside click */}
              <div className="fixed inset-0 z-40" onClick={() => setUserMenuOpen(false)} />

              <div className="absolute top-full right-0 mt-1 min-w-[240px] rounded-md border border-border bg-popover p-1 shadow-md z-50">
                {/* Email header */}
                <div className="px-2 py-1.5 border-b border-border mb-1">
                  <p className="text-xs text-muted-foreground truncate">{currentUser?.email}</p>
                </div>

                {/* Theme picker */}
                {portal.show_theme_toggle && (
                <div className="px-2 py-1.5">
                  {([
                    { group: 'light', label: 'Light', options: [
                      { value: 'light',    label: 'Light',    icon: Sun,      color: '#1866C1' },
                      { value: 'lavender', label: 'Lavender', icon: Wand2,    color: '#9f7aea' },
                      { value: 'sky',      label: 'Sky',      icon: CloudSun, color: '#0ea5e9' },
                      { value: 'sage',     label: 'Sage',     icon: Sprout,   color: '#22c55e' },
                      { value: 'blush',    label: 'Blush',    icon: Flower,   color: '#f43f5e' },
                      { value: 'sand',     label: 'Sand',     icon: Sunset,   color: '#f59e0b' },
                    ]},
                    { group: 'dark', label: 'Dark', options: [
                      { value: 'dark',     label: 'Dark',     icon: Moon,     color: '#3D8EEE' },
                      { value: 'midnight', label: 'Midnight', icon: Sparkles, color: '#a78bfa' },
                      { value: 'ocean',    label: 'Ocean',    icon: Waves,    color: '#22d3ee' },
                      { value: 'forest',   label: 'Forest',   icon: Leaf,     color: '#34d399' },
                      { value: 'rose',     label: 'Rose',     icon: Heart,    color: '#fb7185' },
                      { value: 'amber',    label: 'Amber',    icon: Flame,    color: '#fbbf24' },
                    ]},
                  ] as const).map(({ group, label: groupLabel, options }) => (
                    <div key={group} className="mb-2">
                      <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-1">{groupLabel}</p>
                      <div className="grid grid-cols-3 gap-1">
                        {options.map(({ value, label, icon: Icon, color }) => (
                          <button
                            key={value}
                            onClick={() => setTheme(value)}
                            className={cn(
                              'flex flex-col items-center gap-1 rounded-md px-1 py-1.5 text-[10px] transition-colors',
                              theme === value
                                ? 'bg-primary/15 text-primary'
                                : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                            )}
                            title={label}
                          >
                            <div className="relative">
                              <Icon className="h-3.5 w-3.5" />
                              <span
                                className="absolute -bottom-0.5 -right-1 h-1.5 w-1.5 rounded-full border border-background"
                                style={{ backgroundColor: color }}
                              />
                            </div>
                            {label}
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                  <div>
                    <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-1">Auto</p>
                    <button
                      onClick={() => setTheme('system')}
                      className={cn(
                        'w-full flex items-center gap-2 rounded-md px-2 py-1.5 text-[10px] transition-colors',
                        theme === 'system'
                          ? 'bg-primary/15 text-primary'
                          : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                      )}
                    >
                      <Monitor className="h-3.5 w-3.5 shrink-0" />
                      Use system preference
                    </button>
                  </div>
                </div>
                )}

                <div className="my-1 h-px bg-border" />

                <button
                  onClick={() => { setUserMenuOpen(false); navigate('/published') }}
                  className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer hover:bg-secondary outline-none"
                >
                  <LayoutGrid className="h-4 w-4 text-muted-foreground" />
                  Switch app
                </button>

                <button
                  onClick={handleLogout}
                  className="w-full flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer hover:bg-secondary outline-none"
                >
                  <LogOut className="h-4 w-4 text-muted-foreground" />
                  Sign out
                </button>
              </div>
            </>
          )}
        </div>
        </div>
      </header>

      {/* ── Connectivity / session banners ─────────────────────────────────── */}
      {sessionExpired ? (
        <div className="w-full bg-destructive/15 border-b border-destructive/30 px-4 py-1.5 text-xs text-destructive flex items-center gap-2 shrink-0">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          Your session expired. Reconnect to the internet to sign in again.
        </div>
      ) : isOffline ? (
        <div className="w-full bg-warning/15 border-b border-warning/30 px-4 py-1.5 text-xs text-warning flex items-center gap-2 shrink-0">
          <WifiOff className="h-3.5 w-3.5 shrink-0" />
          You're offline — viewing cached data. Changes will sync when you reconnect.
        </div>
      ) : null}

      {/* Global context filters normally live at the foot of the sidebar. With
          no sidebar they become a strip under the header — the app still has a
          filter chain, and losing it would silently change what widgets show.
          Renders nothing when the app has no chain. */}
      {navMode !== 'sidebar' && (
        <GlobalFilterPanel orgId={orgId ?? ''} orientation="horizontal" />
      )}

      {/* ── Shell page (top band) ──────────────────────────────────────────── */}
      {/*  A custom page rendered as live chrome above every other page. It is
          mounted ONCE with a stable key and no `params`, so navigating pages
          leaves its srcDoc memo untouched and the frame never reloads — its
          own state (an open menu, a scroll offset) survives. */}
      {shellPage && portal.shell_position === 'top' && (
        <div className="shrink-0 border-b border-border" style={{ height: portal.shell_size }}>
          {renderShell()}
        </div>
      )}

      {/* ── Body: collapsible sidebar + main ───────────────────────────────── */}
      <div className="flex flex-1 min-h-0 relative">
      {/* Backdrop — only renders on mobile when the drawer is open. Tap to close. */}
      {navMode === 'sidebar' && !collapsed && (
        <div
          className="md:hidden fixed inset-0 top-12 z-30 bg-black/50"
          onClick={() => setCollapsed(true)}
          aria-hidden="true"
        />
      )}

      {/* ── Shell page (left rail) ─────────────────────────────────────────── */}
      {shellPage && portal.shell_position === 'left' && (
        <div className="shrink-0 border-r border-border" style={{ width: portal.shell_size }}>
          {renderShell()}
        </div>
      )}
      {/* ── Left sidebar ───────────────────────────────────────────────────── */}
      {/*  Mobile: fixed-position drawer that slides in over the content.
          Desktop (md+): static flex column with the original collapse width
          behavior. The same `collapsed` state drives both presentations —
          on mobile collapsed=true means "off-screen", on desktop collapsed=
          true means "narrow w-14 rail". */}
      {navMode === 'sidebar' && (
      <aside className={cn(
        'flex flex-col border-r border-border bg-sidebar transition-transform duration-200 md:transition-all',
        // Mobile drawer positioning
        'fixed inset-y-0 top-12 left-0 z-40 w-64',
        collapsed ? '-translate-x-full' : 'translate-x-0',
        // Desktop overrides: static placement, no transform, original widths
        'md:static md:inset-auto md:translate-x-0 md:shrink-0',
        collapsed ? 'md:w-14' : 'md:w-56',
      )}>
        {/* Fixed page-search header */}
        {!collapsed && (
          <div className="shrink-0 p-2 pt-3 pb-0">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
              <input
                value={pageFilter}
                onChange={(e) => setPageFilter(e.target.value)}
                placeholder="Search pages…"
                className="w-full bg-background border border-border rounded-md pl-8 pr-7 py-1.5 text-xs text-foreground placeholder:text-muted-foreground outline-none focus:bg-surface focus:ring-2 focus:ring-ring transition-colors"
              />
              {pageFilter && (
                <button
                  onClick={() => setPageFilter('')}
                  className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          </div>
        )}

        {/* Scrollable pages + tools */}
        <nav className="flex-1 overflow-y-auto p-2 pt-3 min-h-0">
          {pagesLoading && !collapsed && (
            <div className="space-y-1 px-3">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-8 rounded bg-surface animate-pulse" />
              ))}
            </div>
          )}
          {(() => {
            const filtered = navPages.filter((page) => !pageFilter.trim() || page.name.toLowerCase().includes(pageFilter.trim().toLowerCase()))
            if (!collapsed && pageFilter.trim() && filtered.length === 0) {
              return <p className="px-3 py-3 text-xs text-muted-foreground italic">No pages match</p>
            }
            return filtered.map((page) => {
              const pageLayout = page.layout as { icon?: string; iconColor?: string } | undefined
              const iconName = pageLayout?.icon
              const iconColor = pageLayout?.iconColor
              const PageIcon = (iconName && PAGE_ICON_MAP[iconName]) ? PAGE_ICON_MAP[iconName] : LayoutDashboard
              const isActive = pageId === page.id && !toolView
              return (
                <button
                  key={page.id}
                  onClick={() => handlePageClick(page.id)}
                  title={collapsed ? page.name : undefined}
                  className={cn(
                    'w-full flex items-center rounded-md py-2 text-sm transition-colors text-left',
                    collapsed ? 'justify-center px-2' : 'gap-2.5 px-3',
                    isActive
                      ? 'bg-primary/15 text-primary font-medium'
                      : 'text-sidebar-foreground hover:bg-sidebar-accent/10 hover:text-foreground',
                  )}
                >
                  <PageIcon
                    className="h-4 w-4 shrink-0"
                    style={iconColor ? { color: iconColor } : undefined}
                  />
                  {!collapsed && <span className="truncate">{page.name}</span>}
                </button>
              )
            })
          })()}

        </nav>

        {/* Global hierarchical context filters */}
        <GlobalFilterPanel orgId={orgId ?? ''} collapsed={collapsed} />
      </aside>
      )}

      {/* ── Main content ───────────────────────────────────────────────────── */}
      <main className="flex-1 flex flex-col min-w-0 overflow-hidden">
        {/* Breadcrumb — above the page, not in the header, so a shell page or a
            custom page is framed by it too. `NavTrail` renders nothing for a
            single crumb, so a portal sitting on its home page keeps the full
            height it has today. */}
        {portal.show_breadcrumb && (
          <NavTrail
            crumbs={crumbs}
            onNavigate={handleCrumb}
            className="shrink-0 border-b border-border bg-card px-4 py-1.5"
          />
        )}
        {toolView === 'notifications' && portal.show_notifications ? (
          <NotificationsPanel />
        ) : pageId ? (
          <PageRenderer
            orgId={orgId!}
            appId={appId!}
            pageId={pageId}
            snapshotPage={pages.find((p) => p.id === pageId)}
            onNavigatePage={handleNavigatePage}
            onListPages={handleListPages}
            onBack={goBack}
            canGoBack={backAvailable}
          />
        ) : (
          <div className="flex-1 flex items-center justify-center">
            <p className="text-sm text-muted-foreground">
              {navPages.length === 0
                ? 'No pages have been added to this app yet.'
                : navMode === 'none'
                  ? 'Choose a page to get started.'
                  : `Select a page from the ${navMode === 'tabs' ? 'tabs above' : 'sidebar'}.`}
            </p>
          </div>
        )}
      </main>
      </div>

      <PublishedSearch
        open={searchOpen}
        onClose={() => setSearchOpen(false)}
        orgId={orgId}
        appId={appId}
        pages={navPages}
      />

      {/* ── Floating AI chat panel ──────────────────────────────────────────── */}
      {portal.show_ai_chat && aiChatOpen && (
        <div
          className={cn(
            'fixed z-50 rounded-2xl border border-border bg-background shadow-2xl flex flex-col overflow-hidden',
            aiChatMaximized
              ? 'inset-4'
              : 'bottom-24 right-4 w-[520px] h-[680px] max-h-[calc(100vh-7rem)] max-w-[calc(100vw-2rem)]',
          )}
        >
          <div className="shrink-0 flex items-center justify-between px-4 py-3 border-b border-border bg-card">
            <div className="flex items-center gap-2">
              <MessageSquare className="h-4 w-4 text-primary" />
              <span className="text-sm font-semibold text-foreground">AI Chat</span>
            </div>
            <div className="flex items-center gap-1">
              <button
                onClick={() => setAiChatMaximized((m) => !m)}
                className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors"
                title={aiChatMaximized ? 'Restore' : 'Maximize'}
              >
                {aiChatMaximized ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
              </button>
              <button
                onClick={() => { setAiChatOpen(false); setAiChatMaximized(false) }}
                className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-secondary transition-colors"
                title="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>
          <div className="flex-1 overflow-hidden">
            <AIChatPage embedded />
          </div>
        </div>
      )}

      {/* ── Floating AI chat bubble ─────────────────────────────────────────── */}
      {portal.show_ai_chat && (
        <button
          onClick={() => setAiChatOpen((o) => !o)}
          className={cn(
            // bottom-safe lifts the bubble above the iOS home bar in standalone mode.
            'fixed bottom-safe right-4 z-50 h-14 w-14 rounded-full shadow-xl flex items-center justify-center transition-all',
            'bg-primary text-primary-foreground hover:scale-105 hover:shadow-2xl focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 focus:ring-offset-background',
          )}
          title={aiChatOpen ? 'Close AI Chat' : 'Open AI Chat'}
          aria-label={aiChatOpen ? 'Close AI Chat' : 'Open AI Chat'}
        >
          {aiChatOpen ? <X className="h-6 w-6" /> : <MessageSquare className="h-6 w-6" />}
        </button>
      )}
    </div>
    </PortalNavContext.Provider>
    </PublishedSectionsContext.Provider>
    </PublishedReportsContext.Provider>
    </PublishedFormsContext.Provider>
    </AttachmentAppProvider>
  )
}
