import { createContext, useContext } from 'react'
import { useQuery } from '@tanstack/react-query'
import { tablesApi, type OrgTableAccess } from '@/api/tables'

/**
 * Access for the org-level Tables / DB Designer screens.
 *
 * Tables belong to the org but roles live on apps, so the backend reports, per
 * action, which of the caller's apps grants it (`apps`) — and the screens carry
 * each action out as that app. Kept out of OrgTablesWrapper.tsx so that file
 * only exports a component (Fast Refresh).
 */
export const OrgTableAccessContext = createContext<OrgTableAccess | null>(null)

/**
 * The app the org screens act as for `/tables/{id}/...` requests (fields,
 * records), which carry no app in their path. The app granting EDIT when there
 * is one, so a user whose edit rights come from a different app than their
 * first viewable one can still change fields; otherwise the view app.
 *
 * null when there is no app to act as: the backend reports `""` for an org
 * owner/admin (or super admin) in an org with no app granting it, who then
 * acts as the org itself — so no X-Pike-App-Id is sent.
 */
export function actingAppOf(access: OrgTableAccess | null | undefined): string | null {
  return access?.apps.edit || access?.apps.view || null
}

/** The access the enclosing OrgTablesWrapper resolved; null outside one. */
export function useOrgTableAccess(): OrgTableAccess | null {
  return useContext(OrgTableAccessContext)
}

/** Fetch it directly — for the sidebar, which sits outside the wrapper. */
export function useOrgTableAccessQuery(orgId: string | undefined) {
  return useQuery({
    queryKey: ['org-table-access', orgId],
    queryFn: () => tablesApi.orgAccess(orgId!),
    enabled: !!orgId,
    staleTime: 60_000,
  })
}
