import { create } from 'zustand'

/** Open/closed + width of the App Builder dock, the right-hand AI panel shown
 *  on every app screen. Kept in a store (not component state) so anything —
 *  the AppHome launcher, a builder page's "refine with AI" hint, the keyboard
 *  shortcut — can open it without prop-drilling through the shell.
 *
 *  Both values persist per device, matching `agentBuilder.rightCollapsed`. */
const OPEN_KEY = 'pike.appBuilder.dockOpen'
const WIDTH_KEY = 'pike.appBuilder.dockWidth'

export const DOCK_MIN_WIDTH = 320
export const DOCK_MAX_WIDTH = 720
const DOCK_DEFAULT_WIDTH = 420

function readOpen(): boolean {
  if (typeof window === 'undefined') return false
  // Default closed: the dock is an offer, not an interruption.
  return window.localStorage.getItem(OPEN_KEY) === '1'
}

function readWidth(): number {
  if (typeof window === 'undefined') return DOCK_DEFAULT_WIDTH
  const saved = Number(window.localStorage.getItem(WIDTH_KEY))
  if (!Number.isFinite(saved) || saved <= 0) return DOCK_DEFAULT_WIDTH
  return Math.min(DOCK_MAX_WIDTH, Math.max(DOCK_MIN_WIDTH, saved))
}

interface AppBuilderDockState {
  open: boolean
  /** Sticky: true once the dock has been opened in this page load. The dock
   *  mounts the chat on the first open and then keeps it mounted — collapsing
   *  must not abort a reply in flight — but someone who never opens the panel
   *  shouldn't pay for its history and session queries. */
  everOpened: boolean
  width: number
  setOpen: (open: boolean) => void
  toggle: () => void
  setWidth: (width: number) => void
}

export const useAppBuilderDock = create<AppBuilderDockState>()((set) => ({
  open: readOpen(),
  everOpened: readOpen(),
  width: readWidth(),
  setOpen: (open) => {
    window.localStorage.setItem(OPEN_KEY, open ? '1' : '0')
    set((s) => ({ open, everOpened: s.everOpened || open }))
  },
  toggle: () => set((s) => {
    const open = !s.open
    window.localStorage.setItem(OPEN_KEY, open ? '1' : '0')
    return { open, everOpened: s.everOpened || open }
  }),
  setWidth: (width) => {
    const clamped = Math.min(DOCK_MAX_WIDTH, Math.max(DOCK_MIN_WIDTH, Math.round(width)))
    window.localStorage.setItem(WIDTH_KEY, String(clamped))
    set({ width: clamped })
  },
}))
