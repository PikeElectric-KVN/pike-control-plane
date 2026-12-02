/**
 * PublishedQueryClientProvider — gives the published portal its OWN TanStack
 * Query client, isolated from the authoring app's global client.
 *
 * Why a separate client:
 *  - The portal is offline-capable; its queries use networkMode 'offlineFirst'
 *    so they return cached data instead of throwing when the device is offline.
 *    We don't want that behavior bleeding into the authoring app.
 *  - The portal's cache (and paused mutations) are persisted to IndexedDB so a
 *    reload while offline still renders. The authoring app is never persisted.
 *
 * The persisted cache is keyed by the logged-in user's token so one user can
 * never restore another user's cached data on a shared device. On logout/401
 * the caller invokes clearPublishedQueryCache() to wipe both the in-memory and
 * on-disk cache.
 */
import { useMemo } from 'react'
import { QueryClient } from '@tanstack/react-query'
import { PersistQueryClientProvider } from '@tanstack/react-query-persist-client'
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister'
import { get, set, del } from 'idb-keyval'
import { clearCachedAttachments } from '@/lib/offlineAttachments'

const CACHE_MAX_AGE = 1000 * 60 * 60 * 24 // 24h — matches the SW runtime-cache TTL

// Per-user persist key. Using only a token suffix avoids storing the full JWT
// (which is PII / a credential) as an IndexedDB key.
function persistKeyForToken(): string {
  const token = (typeof localStorage !== 'undefined' && localStorage.getItem('pike_token')) || 'anon'
  return `pike-portal-query-cache-${token.slice(-12)}`
}

// Module-level handles so clearPublishedQueryCache() (called from logout/401,
// outside React) can reach the live client and its storage key.
let activeClient: QueryClient | null = null
let activeKey: string | null = null

/** Wipe the portal's in-memory + persisted query/mutation cache. */
export async function clearPublishedQueryCache(): Promise<void> {
  try {
    activeClient?.clear()
    if (activeKey) await del(activeKey)
    // Drop the persisted offline-sync summaries too — they carry app names and
    // must not leak to the next user on a shared device.
    try {
      localStorage.removeItem('pike_portal_app_summaries')
      localStorage.removeItem('pike_portal_last_synced')
    } catch { /* ignore */ }
    // Wipe cached attachment bytes (they belong to this user's apps).
    await clearCachedAttachments()
  } catch {
    // best-effort — never block logout on a cache-clear failure
  }
}

export function PublishedQueryClientProvider({ children }: { children: React.ReactNode }) {
  const persistKey = useMemo(() => persistKeyForToken(), [])

  const queryClient = useMemo(() => {
    const client = new QueryClient({
      defaultOptions: {
        queries: {
          staleTime: 60_000,
          gcTime: CACHE_MAX_AGE,
          retry: 1,
          networkMode: 'offlineFirst',
          refetchOnWindowFocus: false,
        },
        mutations: {
          networkMode: 'offlineFirst',
          retry: 1,
        },
      },
    })
    activeClient = client
    activeKey = persistKey
    return client
  }, [persistKey])

  const persistOptions = useMemo(() => {
    const persister = createAsyncStoragePersister({
      key: persistKey,
      throttleTime: 2_000,
      storage: {
        getItem: (k) => get(k),
        setItem: (k, v) => set(k, v),
        removeItem: (k) => del(k),
      },
    })
    return {
      persister,
      maxAge: CACHE_MAX_AGE,
      // Persist mutations too, so paused notification/approval mutations resume
      // after an offline reload (dehydrate defaults to persisting mutations).
    }
  }, [persistKey])

  return (
    <PersistQueryClientProvider client={queryClient} persistOptions={persistOptions}>
      {children}
    </PersistQueryClientProvider>
  )
}
