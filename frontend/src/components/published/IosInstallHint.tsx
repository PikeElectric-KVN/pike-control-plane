/**
 * IosInstallHint — one-time "Add to Home Screen" nudge for iOS Safari users.
 *
 * Why this exists: iOS Safari never fires the `beforeinstallprompt` event that
 * Android/Chrome use to surface an install button, and offline storage in a
 * plain Safari tab is evicted after ~7 days of inactivity. Installing to the
 * home screen is what makes the PWA's offline cache durable on iOS — but the
 * user has to do it manually via the Share menu, which is undiscoverable. This
 * shows a small, dismissible banner explaining how.
 *
 * It renders nothing unless ALL of these hold:
 *  - the device is iOS (iPhone/iPad), and
 *  - we're in Safari's browser tab (NOT already an installed standalone PWA), and
 *  - the user hasn't dismissed the hint before (localStorage flag).
 */
import { useState } from 'react'
import { Share, X, Plus } from 'lucide-react'

const DISMISS_KEY = 'pike_ios_install_hint_dismissed'

function isIos(): boolean {
  if (typeof navigator === 'undefined') return false
  const ua = navigator.userAgent
  // iPhone/iPod, plus iPadOS 13+ which reports as "Macintosh" but is touch-capable.
  const iOsDevice = /iphone|ipod|ipad/i.test(ua)
  const iPadOs = /macintosh/i.test(ua) && typeof document !== 'undefined' && 'ontouchend' in document
  return iOsDevice || iPadOs
}

function isStandalone(): boolean {
  if (typeof window === 'undefined') return false
  // iOS exposes navigator.standalone; other browsers use the display-mode query.
  const iosStandalone = (window.navigator as Navigator & { standalone?: boolean }).standalone === true
  const displayModeStandalone = window.matchMedia?.('(display-mode: standalone)').matches ?? false
  return iosStandalone || displayModeStandalone
}

function shouldShowInitially(): boolean {
  let dismissed = false
  try { dismissed = localStorage.getItem(DISMISS_KEY) === '1' } catch { /* private mode */ }
  return !dismissed && isIos() && !isStandalone()
}

export function IosInstallHint() {
  // Computed once on mount (lazy initializer): all checks read browser globals
  // that are stable for the session, so there's no need for an effect.
  const [show, setShow] = useState(shouldShowInitially)

  if (!show) return null

  const dismiss = () => {
    try { localStorage.setItem(DISMISS_KEY, '1') } catch { /* ignore */ }
    setShow(false)
  }

  return (
    <div className="fixed inset-x-3 bottom-safe z-[60] mx-auto max-w-md rounded-xl border border-border bg-popover p-3 shadow-lg pb-safe">
      <div className="flex items-start gap-3">
        <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/15 text-primary">
          <Plus className="h-4 w-4" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">Install for offline access</p>
          <p className="mt-0.5 text-xs text-muted-foreground">
            Tap the Share icon{' '}
            <Share className="inline h-3 w-3 -translate-y-px" aria-label="Share" />
            {' '}then “Add to Home Screen.” Installed apps keep working offline; a
            browser tab loses its cache after about a week.
          </p>
        </div>
        <button
          onClick={dismiss}
          className="shrink-0 rounded-md p-1 text-muted-foreground/60 transition-colors hover:text-foreground"
          aria-label="Dismiss"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    </div>
  )
}
