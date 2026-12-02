/**
 * PublishedPWAController — invisible controller mounted inside the published
 * portal. Responsibilities:
 *  1. Register the service worker (production builds only) scoped to /published/.
 *  2. Show an "update available" toast and apply the update on confirm.
 *  3. On reconnect, drain the offline write outbox, resume paused mutations,
 *     and refetch stale queries.
 *  4. Prewarm the offline caches for the whole app on first online load (and
 *     after reconnect) so any page/widget is available offline — not just the
 *     ones the user happened to open while online.
 *
 * Renders nothing.
 */
import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useRegisterSW } from 'virtual:pwa-register/react'
import { useOfflineSyncStore } from '@/store/offlineSyncStore'
import { toast } from '@/components/ui/toaster'
import type { PublishedSnapshot } from '@/api/publishing'

interface PublishedPWAControllerProps {
  /** Route + snapshot needed to prewarm the whole app's offline caches. When
   *  any is missing (snapshot still loading, launcher view), prewarm is skipped. */
  orgId?: string
  appId?: string
  snapshot?: PublishedSnapshot
  /** Whether this app has offline caching enabled (app.config.offline_enabled).
   *  When false, the data prewarm is skipped — the app is served online-only.
   *  SW registration and the offline write-outbox drain still run regardless
   *  (those aren't data caching; they're PWA lifecycle + queued-write replay). */
  offlineEnabled?: boolean
}

export function PublishedPWAController({ orgId, appId, snapshot, offlineEnabled = false }: PublishedPWAControllerProps = {}) {
  const queryClient = useQueryClient()

  // SW registration + update lifecycle. In dev (import.meta.env.PROD === false)
  // vite-plugin-pwa's dev SW is disabled, so this is a no-op there.
  const {
    needRefresh: [needRefresh, setNeedRefresh],
    updateServiceWorker,
  } = useRegisterSW({
    onRegisterError(err) {
      console.error('Portal SW registration failed', err)
    },
  })

  useEffect(() => {
    if (!needRefresh) return
    toast({
      title: 'Update available',
      description: 'A new version of this app is ready.',
      variant: 'default',
      duration: 1000 * 60 * 60, // keep it until the user acts
      action: {
        label: 'Reload',
        onClick: () => { void updateServiceWorker(true) },
      },
    })
    setNeedRefresh(false)
  }, [needRefresh, setNeedRefresh, updateServiceWorker])

  const runSync = useOfflineSyncStore((s) => s.runSync)

  // Background auto-sync — the SAME runSync the manual button uses, so there's
  // one observable code path. Runs:
  //   • once when the app opens online (warms the whole app for offline use), and
  //   • again on every reconnect (pushes queued writes, then re-pulls fresh data).
  // Skipped until the snapshot + route are known (launcher view passes none),
  // and skipped entirely when the app has offline disabled — an online-only app
  // must not cache its data. (Queued-write replay for a previously-offline app
  // is handled by runSync itself, but with offline off there's nothing to
  // drain, so gating here is correct.)
  useEffect(() => {
    if (!offlineEnabled) return
    if (!orgId || !appId || !snapshot) return
    const ctx = { qc: queryClient, orgId, appId, snapshot }

    const onOnline = () => { void runSync(ctx) }
    window.addEventListener('online', onOnline)

    // Kick off immediately if we loaded already-online (first-open prewarm +
    // draining any backlog queued from a previous offline session).
    if (typeof navigator === 'undefined' || navigator.onLine) void runSync(ctx)

    return () => window.removeEventListener('online', onOnline)
  }, [runSync, queryClient, orgId, appId, snapshot, offlineEnabled])

  return null
}
