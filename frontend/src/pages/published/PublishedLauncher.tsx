/**
 * PublishedLauncher — the PWA launch / home screen for the published portal.
 *
 * This is what `start_url: /published/` opens (the installed app icon lands
 * here). It lists every PUBLISHED app the signed-in user can access, grouped by
 * org, and links each to /published/:orgId/:appId.
 *
 * Auth-gated like the rest of the portal: no token → /login (preserving the
 * intended destination so login can return here).
 */
import { useMemo, useEffect } from 'react'
import { Navigate, useNavigate, useLocation } from 'react-router-dom'
import { useQuery, useQueries, useQueryClient } from '@tanstack/react-query'
import { LayoutDashboard, LogOut, Building2, CloudDownload } from 'lucide-react'
import { orgsApi } from '@/api/orgs'
import { appsApi } from '@/api/apps'
import { authApi } from '@/api/auth'
import { useAuthStore } from '@/store/authStore'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import { clearPublishedQueryCache } from '@/pages/published/PublishedQueryClientProvider'
import { useOfflineSyncStore } from '@/store/offlineSyncStore'
import { isOfflineEnabled } from '@/lib/publishedMultiAppSync'
import { IosInstallHint } from '@/components/published/IosInstallHint'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { cn } from '@/utils/cn'
import type { App, Org } from '@/types'
import { BrandLogo } from '@/components/layout/BrandLogo'

interface OrgGroup {
  org: Org
  apps: App[]
}

export function PublishedLauncher() {
  const navigate = useNavigate()
  const location = useLocation()
  const { token, logout } = useAuthStore()
  const queryClient = useQueryClient()

  const { data: currentUser } = useQuery({
    queryKey: ['me'],
    queryFn: () => authApi.me(),
    staleTime: 300_000,
    enabled: !!token,
  })

  const { data: orgs = [], isLoading: orgsLoading } = useQuery({
    queryKey: ['orgs'],
    queryFn: () => orgsApi.list(),
    enabled: !!token,
    staleTime: 60_000,
  })

  // Fetch each org's apps in parallel; we only surface the published ones.
  const appQueries = useQueries({
    queries: orgs.map((org) => ({
      queryKey: ['apps', org.id],
      queryFn: () => appsApi.list(org.id),
      enabled: !!token && orgs.length > 0,
      staleTime: 60_000,
    })),
  })

  // Group published apps under their org, dropping orgs with no published apps.
  const groups = useMemo<OrgGroup[]>(() => {
    return orgs
      .map((org, i) => ({
        org,
        apps: (appQueries[i]?.data ?? []).filter((a) => a.status === 'published'),
      }))
      .filter((g) => g.apps.length > 0)
  }, [orgs, appQueries])

  const isLoading = orgsLoading || (orgs.length > 0 && appQueries.some((q) => q.isLoading))
  const totalApps = useMemo(() => groups.reduce((n, g) => n + g.apps.length, 0), [groups])

  // Background multi-app offline sync: prewarm every offline-enabled app the
  // user can access (not just one). Runs once the launcher is reachable (token
  // present) and again on reconnect. Best-effort and single-flight guarded, so
  // repeated mounts/events don't stack. Skipped entirely when the user has no
  // offline-enabled apps (the helper discovers that cheaply and returns).
  const runAllSync = useOfflineSyncStore((s) => s.runAllSync)
  useEffect(() => {
    if (!token) return
    const trigger = () => { void runAllSync(queryClient) }
    trigger()
    window.addEventListener('online', trigger)
    return () => window.removeEventListener('online', trigger)
  }, [token, queryClient, runAllSync])

  if (!token) {
    // Stash the destination so it survives the SSO full-page redirect (which
    // wipes React Router state); Login/OAuthCallback read this key as a
    // fallback. state.from still covers the email/password flow.
    const dest = location.pathname + location.search
    try { sessionStorage.setItem('pike_post_login_redirect', dest) } catch { /* ignore */ }
    return <Navigate to="/login" state={{ from: dest }} replace />
  }

  const handleLogout = () => {
    void clearPublishedQueryCache()
    logout()
    navigate('/login', { replace: true })
  }

  return (
    // h-screen + overflow-hidden: the page itself can't scroll (html/body have
    // overflow:hidden globally), so the launcher is its own flex column and the
    // <main> below scrolls internally. Without this, a long app list overflows
    // below the fold with no way to reach it.
    <div className="flex flex-col h-screen w-screen bg-background overflow-hidden">
      <IosInstallHint />
      {/* h-grow-safe-top pads the header around the iOS status bar in an
          installed PWA (no-op in the browser / on non-notched devices). */}
      <header className="h-12 h-grow-safe-top pl-safe pr-safe border-b border-border bg-card flex items-center px-4 gap-3 shrink-0">
        <BrandLogo />
        <span className="text-sm text-muted-foreground">Your apps</span>
        <div className="flex-1" />
        {currentUser && (
          <span className="text-sm text-muted-foreground max-w-[200px] truncate hidden sm:inline">
            {currentUser.full_name || currentUser.email}
          </span>
        )}
        <Button variant="outline" size="sm" onClick={handleLogout}>
          <LogOut className="h-3.5 w-3.5" />
          Sign out
        </Button>
      </header>

      <main className="flex-1 min-h-0 overflow-y-auto p-6 max-w-5xl w-full mx-auto">
        {isLoading ? (
          <div className="flex items-center justify-center py-24">
            <Spinner />
          </div>
        ) : totalApps === 0 ? (
          <div className="flex flex-col items-center justify-center py-24 text-center">
            <LayoutDashboard className="h-10 w-10 text-muted-foreground/20 mb-3" />
            <p className="text-sm text-muted-foreground">No published apps available to you yet.</p>
          </div>
        ) : (
          <div className="space-y-8">
            {groups.map(({ org, apps }) => (
              <section key={org.id}>
                {/* Org header — only show when the user has more than one org so
                    single-org users don't see redundant grouping. */}
                {groups.length > 1 && (
                  <div className="flex items-center gap-2 mb-3">
                    <Building2 className="h-4 w-4 text-muted-foreground" />
                    <h2 className="text-sm font-semibold text-foreground">{org.name}</h2>
                    <span className="text-xs text-muted-foreground">({apps.length})</span>
                  </div>
                )}
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4">
                  {apps.map((app) => {
                    const Icon = (app.icon && PAGE_ICON_MAP[app.icon]) ? PAGE_ICON_MAP[app.icon] : LayoutDashboard
                    const offline = isOfflineEnabled(app)
                    return (
                      <button
                        key={app.id}
                        onClick={() => navigate(`/published/${app.org_id}/${app.id}`)}
                        className={cn(
                          'relative flex items-start gap-3 rounded-lg border p-4 text-left transition-colors',
                          'focus:outline-none focus:ring-2 focus:ring-ring',
                          offline
                            ? 'border-primary/40 bg-primary/5 hover:border-primary/60 hover:bg-primary/10'
                            : 'border-border bg-card hover:border-primary/40 hover:bg-accent/5',
                        )}
                      >
                        <div className="h-10 w-10 rounded-md bg-primary/10 flex items-center justify-center shrink-0">
                          <Icon
                            className="h-5 w-5"
                            style={app.icon_color ? { color: app.icon_color } : undefined}
                          />
                        </div>
                        <div className="min-w-0 flex-1">
                          <p className="text-sm font-medium text-foreground truncate">{app.name}</p>
                          {app.description && (
                            <p className="text-xs text-muted-foreground mt-0.5 line-clamp-2">{app.description}</p>
                          )}
                          {offline && (
                            <span className="mt-1.5 inline-flex items-center gap-1 rounded-full bg-primary/15 px-2 py-0.5 text-[10px] font-medium text-primary">
                              <CloudDownload className="h-3 w-3" />
                              Offline
                            </span>
                          )}
                        </div>
                      </button>
                    )
                  })}
                </div>
              </section>
            ))}
          </div>
        )}
      </main>
    </div>
  )
}
