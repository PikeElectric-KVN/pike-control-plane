import { useEffect } from 'react'
import { Navigate, Outlet, useLocation, useParams } from 'react-router-dom'
import { useAppStore } from '@/store/appStore'
import { FullPageSpinner } from '@/components/ui/spinner'
import { OrgTableAccessContext, actingAppOf, useOrgTableAccessQuery } from './orgTableAccess'

/**
 * Layout route for the org-level data screens: /orgs/:orgId/tables/** and
 * /orgs/:orgId/designer.
 *
 * These used to live under an app, which supplied the role every table request
 * was checked against. Here there is no app in the URL, so this resolves the
 * one whose role grants table access and publishes it as `actingAppId` — the
 * API client sends it as X-Pike-App-Id while no app is current — and hands the
 * per-action access down to the pages.
 */
export function OrgTablesWrapper() {
  const { orgId } = useParams<{ orgId: string }>()
  const setActingAppId = useAppStore((s) => s.setActingAppId)
  const actingAppId = useAppStore((s) => s.actingAppId)
  const { data: access, isLoading } = useOrgTableAccessQuery(orgId)
  const actingApp = actingAppOf(access)

  useEffect(() => {
    setActingAppId(actingApp)
    return () => setActingAppId(null)
  }, [actingApp, setActingAppId])

  if (isLoading) return <FullPageSpinner />

  if (!access?.can.view) {
    return (
      <div className="p-8 text-sm text-muted-foreground">
        You don't have access to this organization's tables. Table access comes
        from a role in one of its apps — ask an app admin to grant it.
      </div>
    )
  }

  // Render the pages only once the acting app is in the store: their queries
  // start in effects that run BEFORE this component's, so without the wait the
  // first requests would go out with no X-Pike-App-Id.
  if (actingAppId !== actingApp) return <FullPageSpinner />

  return (
    <OrgTableAccessContext.Provider value={access}>
      <Outlet />
    </OrgTableAccessContext.Provider>
  )
}

/**
 * The old app-level URLs — /orgs/:orgId/apps/:appId/tables[/:id] and
 * /designer — from bookmarks and from links still built with an app in them.
 * Drops the `/apps/:appId` segment and keeps the rest, query string included
 * (`?search=`, `?table=`).
 */
export function RedirectAppToOrg() {
  const { appId } = useParams<{ appId: string }>()
  const { pathname, search } = useLocation()
  return <Navigate to={pathname.replace(`/apps/${appId}`, '') + search} replace />
}
