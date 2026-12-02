import { useEffect } from 'react'
import { Navigate, Outlet, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { appsApi } from '@/api/apps'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { useAppStore } from '@/store/appStore'
import { FullPageSpinner } from '@/components/ui/spinner'

/**
 * Layout route wrapper for all /orgs/:orgId/apps/:appId/** routes.
 * Fetches the app and syncs it into the store so that useScopeChain,
 * GlobalFilterPanel, and any other store consumers always have currentApp.
 *
 * Also enforces the "portal only" surface gate: a member flagged portal_only
 * keeps their role but must never see the builder. Since this wrapper wraps the
 * entire /orgs/:orgId/apps/:appId/* tree, redirecting here covers every builder
 * route. The backend require_app_config_access is the defense-in-depth backstop.
 */
export function AppContextWrapper() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { setCurrentApp } = useAppStore()
  const { isPortalOnly, isLoadingPermissions } = useAppPermissions(appId)

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  useEffect(() => {
    if (app) setCurrentApp(app)
    return () => setCurrentApp(null)
  }, [app, setCurrentApp])

  // Wait for permissions before rendering anything, so a portal-only member
  // never sees a flash of builder chrome before the redirect lands. Only block
  // while genuinely loading — if the query errors (e.g. a non-member), fall
  // through to the builder tree so child routes surface that error as before.
  if (isLoadingPermissions) return <FullPageSpinner />

  if (isPortalOnly) return <Navigate to={`/published/${orgId}/${appId}`} replace />

  return <Outlet />
}
