import { useQuery, keepPreviousData } from '@tanstack/react-query'
import { membersApi } from '@/api/members'

export function useAppPermissions(appId: string | undefined, tableId?: string) {
  const { data, isLoading } = useQuery({
    queryKey: ['my-permissions', appId, tableId],
    queryFn: () => membersApi.myPermissions(appId!, tableId),
    enabled: !!appId,
    staleTime: 30_000,
    // When the caller passes a tableId that only becomes known after another
    // query resolves (e.g. DataGridViewPage waits for the grid to learn its
    // table_id), the queryKey changes mid-flight. Without this, `data` snaps
    // back to undefined on the key change and `can()` returns false until the
    // table-scoped refetch lands — so permission-gated UI (Add record button,
    // delete checkboxes) visibly pops in a beat after the data. Keeping the
    // previous result avoids that gap; the backend still enforces on write.
    placeholderData: keepPreviousData,
  })

  function can(resource: string, action: string): boolean {
    if (!data) return false
    if (data.is_admin) return true
    return data.can[resource]?.[action] ?? false
  }

  return {
    can,
    isAdmin: data?.is_admin ?? false,
    isPortalOnly: data?.portal_only ?? false,
    permissions: data,
    isLoadingPermissions: isLoading,
  }
}
