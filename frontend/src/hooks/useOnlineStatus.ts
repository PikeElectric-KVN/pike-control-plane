import { useSyncExternalStore } from 'react'

/**
 * useOnlineStatus — reactive `navigator.onLine`.
 *
 * Returns true when the browser believes it has a network connection, updating
 * on the window `online`/`offline` events. Backed by useSyncExternalStore so it
 * stays consistent across concurrent renders and needs no effect.
 *
 * Caveat: `navigator.onLine === true` only means the device has a network
 * interface up, not that the server is reachable. Treat it as a hint — the
 * request layer (axios/Workbox) is still the source of truth for a real
 * failure. We use it to switch the form widget into its offline code paths
 * (client-side search + queued writes) before a request even fires.
 */
function subscribe(callback: () => void): () => void {
  window.addEventListener('online', callback)
  window.addEventListener('offline', callback)
  return () => {
    window.removeEventListener('online', callback)
    window.removeEventListener('offline', callback)
  }
}

function getSnapshot(): boolean {
  return typeof navigator === 'undefined' ? true : navigator.onLine
}

// The portal never server-renders, but keep a stable server snapshot anyway so
// useSyncExternalStore is satisfied.
function getServerSnapshot(): boolean {
  return true
}

export function useOnlineStatus(): boolean {
  return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot)
}
