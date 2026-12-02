/**
 * A breadcrumb built from where the user has actually been.
 *
 * The portal and the page view are flat: every page is a sibling, so there is
 * no static hierarchy to draw a breadcrumb from. What there IS is a trail —
 * you were on Work Orders, you clicked a row, you are now on Work Order Detail.
 * That trail is the useful thing to show, and clicking a crumb is a better exit
 * than a Back button: it says where it goes, it can skip more than one step,
 * and it is visible on the page rather than hiding in the chrome.
 *
 * The trail is keyed on React Router's history depth (`history.state.idx`), so
 * it follows the browser's own back/forward rather than drifting from it, and
 * it is mirrored into `sessionStorage` so a reload doesn't blank it — the
 * history entries themselves survive a reload, so the crumbs must too.
 *
 * Kept out of React state deliberately: the trail belongs to the history stack,
 * not to any one component, and several hosts (the portal, the page view) read
 * the same scope. `useSyncExternalStore` is the right shape for that.
 *
 * The row that renders this lives in `NavTrail.tsx`. Kept in a separate file so
 * that one stays a component-only module (fast refresh).
 */

import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { useLocation, type NavigateFunction } from 'react-router-dom'

export interface Crumb {
  /** Where clicking this crumb goes: pathname + search, within the app. */
  path: string
  label: string
  /**
   * The history depth this crumb was recorded at, when it came from a real
   * navigation. Absent for a synthetic crumb (a "home" or "Pages" root the host
   * prepends, or the tool panel the portal appends) — those are pushed rather
   * than stepped back to.
   */
  idx?: number
}

/** Beyond this the row stops being a trail and starts being a queue. Oldest
 *  crumbs fall off the front; the root the host prepends is unaffected. */
const MAX_CRUMBS = 5

function historyIdx(): number {
  if (typeof window === 'undefined') return 0
  const idx = (window.history.state as { idx?: number } | null)?.idx
  return typeof idx === 'number' ? idx : 0
}

// ── The store ────────────────────────────────────────────────────────────────
// One trail per scope (`published:{appId}`, `app:{appId}`), so a user with the
// portal open in one tab and the designer in another doesn't get one trail
// spliced through the other.

type Listener = () => void

const trails = new Map<string, Crumb[]>()
const listeners = new Map<string, Set<Listener>>()

const EMPTY: Crumb[] = []

function storageKey(scope: string): string {
  return `pike:navtrail:${scope}`
}

function read(scope: string): Crumb[] {
  const cached = trails.get(scope)
  if (cached) return cached
  let restored: Crumb[] = EMPTY
  try {
    const raw = sessionStorage.getItem(storageKey(scope))
    const parsed = raw ? JSON.parse(raw) : null
    if (Array.isArray(parsed)) restored = parsed as Crumb[]
  } catch {
    // A quota error, a private-mode throw, or hand-edited JSON. A breadcrumb is
    // never worth failing a render over — start the trail fresh.
  }
  trails.set(scope, restored)
  return restored
}

function write(scope: string, next: Crumb[]): void {
  trails.set(scope, next)
  try {
    sessionStorage.setItem(storageKey(scope), JSON.stringify(next))
  } catch {
    // See `read` — the in-memory trail is still correct for this session.
  }
  listeners.get(scope)?.forEach((fn) => fn())
}

/**
 * Fold one visited location into the trail.
 *
 * Two rules, and they are what keep the row readable:
 *  - Landing somewhere already on the trail TRUNCATES to it. Going A → B → A
 *    leaves "A", not "A › B › A"; a breadcrumb must never offer two routes to
 *    the same place.
 *  - Otherwise everything at or past the current depth is dropped before the
 *    new crumb is appended. That is what makes browser Back, a crumb click and
 *    `Pike.back()` all rewind the trail instead of extending it.
 */
function record(scope: string, path: string, label: string): void {
  const prev = read(scope)
  const idx = historyIdx()

  const seen = prev.findIndex((c) => c.path === path)
  const base = seen >= 0 ? prev.slice(0, seen) : prev.filter((c) => (c.idx ?? -1) < idx)
  const tail = base[base.length - 1]
  if (tail && tail.path === path && tail.label === label && tail.idx === idx) return

  write(scope, [...base, { path, label, idx }].slice(-MAX_CRUMBS))
}

function subscribe(scope: string, fn: Listener): () => void {
  let set = listeners.get(scope)
  if (!set) { set = new Set(); listeners.set(scope, set) }
  set.add(fn)
  return () => { set.delete(fn) }
}

/**
 * Record the current location under `scope` and return the trail so far.
 *
 * `label` is what the current location should be called — a page name, usually
 * loaded asynchronously. Pass null/undefined until it is known: an unnamed
 * crumb is worse than no crumb, and the hook simply waits.
 */
export function useNavTrail(scope: string, label: string | null | undefined): Crumb[] {
  const location = useLocation()
  const path = location.pathname + location.search

  const trail = useSyncExternalStore(
    useCallback((fn: Listener) => subscribe(scope, fn), [scope]),
    useCallback(() => read(scope), [scope]),
    () => EMPTY,
  )

  useEffect(() => {
    if (label) record(scope, path, label)
  }, [scope, path, label])

  return trail
}

/**
 * Click handler for a crumb: step BACK to it when it is still on the history
 * stack, push it otherwise.
 *
 * Stepping back is what a breadcrumb should do — the entry is still there, so
 * its scroll position and the URL it carried come back with it, and the stack
 * doesn't grow a duplicate of a page the user is leaving. A synthetic crumb (no
 * `idx`) has no entry to return to, so it is pushed.
 */
export function crumbNavigator(navigate: NavigateFunction) {
  return (crumb: Crumb) => {
    const delta = crumb.idx == null ? 0 : crumb.idx - historyIdx()
    if (delta < 0) navigate(delta)
    else navigate(crumb.path)
  }
}
