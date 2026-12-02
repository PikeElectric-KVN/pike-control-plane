import { useQuery } from '@tanstack/react-query'
import { filesApi } from '@/api/files'
import { getCachedAttachment } from '@/lib/offlineAttachments'
import { useOnlineStatus } from '@/hooks/useOnlineStatus'
import { isBlobRef, parseBlobRef } from './fileAttachmentUtils'

/**
 * Resolve a cell value to a displayable URL.
 * - Embedded values (data:, raw <svg>, http) are returned as-is (no fetch).
 * - Blob refs (`pikeblob:{id}`) are resolved to a short-lived SAS/proxy URL via
 *   the backend, cached in TanStack Query. `staleTime` is kept under the SAS
 *   TTL (server default ~300s) so a cached URL never expires mid-use.
 * - When OFFLINE (or the network resolve fails), falls back to the attachment
 *   bytes cached in IndexedDB by the prewarm and serves them as an object URL,
 *   so blob-backed images render without a connection.
 */
export function useFileUrl(appId: string | undefined, value: string | undefined) {
  const ref = value && isBlobRef(value) ? value : null
  const id = ref ? parseBlobRef(ref)?.id ?? null : null
  const isOnline = useOnlineStatus()

  const query = useQuery({
    // Key includes connectivity so going offline re-resolves via the cache path.
    queryKey: ['file-url', appId, id, isOnline ? 'online' : 'offline'],
    queryFn: async () => {
      // Offline: serve the prewarmed bytes as an object URL.
      if (!isOnline) {
        const blob = appId && id ? await getCachedAttachment(appId, id) : null
        if (blob) return { url: URL.createObjectURL(blob) }
        return { url: '' }
      }
      // Online: resolve the signed/proxy URL; on failure (e.g. flaky link) fall
      // back to a cached blob if we have one.
      try {
        return await filesApi.getUrl(appId!, id!)
      } catch (err) {
        const blob = appId && id ? await getCachedAttachment(appId, id) : null
        if (blob) return { url: URL.createObjectURL(blob) }
        throw err
      }
    },
    enabled: !!appId && !!id,
    staleTime: 4 * 60 * 1000,   // < server SAS TTL (300s default) leaves headroom
    gcTime: 5 * 60 * 1000,
    retry: 1,
  })

  if (!value) return { url: '', isResolving: false, error: null as unknown }
  if (!ref) return { url: value, isResolving: false, error: null as unknown }
  return { url: query.data?.url ?? '', isResolving: query.isLoading, error: query.error }
}

/** Fetch the raw text of a blob attachment (used to load an SVG document into
 *  the markup editor). Returns the resolved URL's body as text. */
export async function fetchBlobText(appId: string, value: string): Promise<string> {
  const id = parseBlobRef(value)?.id
  if (!id) throw new Error('Not a blob reference')
  const { url } = await filesApi.getUrl(appId, id)
  const res = await fetch(url)
  if (!res.ok) throw new Error(`Failed to load attachment (${res.status})`)
  return res.text()
}
