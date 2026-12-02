import { useCallback, useEffect, useRef, useState } from 'react'
import { useMatch, useNavigate } from 'react-router-dom'
import { Sparkles } from 'lucide-react'
import { SYSTEM_APP_BUILDER_AGENT_ID } from '@/constants/system_agents'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import {
  useAppBuilderDock, DOCK_MIN_WIDTH, DOCK_MAX_WIDTH,
} from '@/store/appBuilderDockStore'
import { cn } from '@/utils/cn'
import { AgentChat } from './AgentChat'
import { screenKey, useScreenContext } from './screenContext'

/** The App Builder, docked to the right of every app screen.
 *
 *  Mounted in AppShell as a sibling of <main> rather than inside the routed
 *  outlet: the chat keeps streaming across navigation, and the panel doesn't
 *  scroll away with the page.
 */
export function AppBuilderDock() {
  const match = useMatch('/orgs/:orgId/apps/:appId/*')
  const orgId = match?.params.orgId
  const appId = match?.params.appId
  const navigate = useNavigate()
  const { isAdmin } = useAppPermissions(appId)
  const onAppBuilderPage =
    match?.params['*'] === `agents/${SYSTEM_APP_BUILDER_AGENT_ID}`

  const open = useAppBuilderDock((s) => s.open)
  const everOpened = useAppBuilderDock((s) => s.everOpened)
  const width = useAppBuilderDock((s) => s.width)
  const setOpen = useAppBuilderDock((s) => s.setOpen)
  const toggle = useAppBuilderDock((s) => s.toggle)
  const setWidth = useAppBuilderDock((s) => s.setWidth)

  const [busy, setBusy] = useState(false)
  // Which screen label the user waved off. Stored as the label itself, not a
  // flag, so dismissing the chip here doesn't suppress it on the next screen.
  const [dismissedLabel, setDismissedLabel] = useState<string | null>(null)
  const screenContext = useScreenContext()

  // Nothing to show outside an app, for members who can't build, or on the
  // full-page builder — that page IS this conversation.
  const active = !!orgId && !!appId && isAdmin && !onAppBuilderPage

  // ⌘/Ctrl+I toggles the dock (⌘K belongs to GlobalSearch).
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'i') {
        e.preventDefault()
        toggle()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [toggle, active])

  // Drag the left border to resize. Tracked on window so the pointer can leave
  // the 4px handle mid-drag without the panel sticking.
  const draggingRef = useRef(false)
  useEffect(() => {
    const onMove = (e: MouseEvent) => {
      if (!draggingRef.current) return
      setWidth(window.innerWidth - e.clientX)
    }
    const onUp = () => {
      if (!draggingRef.current) return
      draggingRef.current = false
      document.body.style.userSelect = ''
      document.body.style.cursor = ''
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [setWidth])

  const startDrag = () => {
    draggingRef.current = true
    document.body.style.userSelect = 'none'
    document.body.style.cursor = 'col-resize'
  }

  const onBusyChange = useCallback((v: boolean) => setBusy(v), [])
  // Keyed by the screen (section + id), not the label text — the label gains
  // the resource's name once it loads, which mustn't bring a dismissed chip back.
  const onDismissContext = () => setDismissedLabel(screenKey(screenContext))

  if (!active) return null

  const chat = everOpened ? (
    <AgentChat
      orgId={orgId}
      appId={appId}
      agentId={SYSTEM_APP_BUILDER_AGENT_ID}
      dense
      contextLabel={screenKey(screenContext) === dismissedLabel ? null : screenContext}
      onDismissContext={onDismissContext}
      onBusyChange={onBusyChange}
      onCollapse={() => setOpen(false)}
      onOpenFullPage={() => {
        setOpen(false)
        navigate(`/orgs/${orgId}/apps/${appId}/agents/${SYSTEM_APP_BUILDER_AGENT_ID}`)
      }}
    />
  ) : null

  return (
    <>
      {/* Collapsed rail — mirrors the AgentBuilderPage right rail */}
      {!open && (
        <div className="shrink-0 w-11 border-l border-border bg-surface flex flex-col items-center py-3 gap-2">
          <button
            onClick={() => setOpen(true)}
            title="App Builder (Ctrl+I)"
            className="relative p-2 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
          >
            <Sparkles className="h-4 w-4" />
            {/* A build started here keeps running while collapsed — say so. */}
            {busy && (
              <span className="absolute top-1 right-1 h-1.5 w-1.5 rounded-full bg-primary animate-pulse" />
            )}
          </button>
          <span
            className="text-[10px] font-medium tracking-widest text-muted-foreground select-none"
            style={{ writingMode: 'vertical-rl' }}
          >
            APP BUILDER
          </span>
        </div>
      )}

      {/* Open panel. Hidden rather than unmounted so collapsing mid-stream
          doesn't throw away the reply in flight. */}
      <div
        className={cn(
          'relative shrink-0 border-l border-border bg-card flex-col min-h-0',
          open ? 'flex' : 'hidden',
        )}
        style={{ width, minWidth: DOCK_MIN_WIDTH, maxWidth: DOCK_MAX_WIDTH }}
      >
        <div
          onMouseDown={startDrag}
          title="Drag to resize"
          className="absolute left-0 top-0 bottom-0 w-1 -ml-0.5 cursor-col-resize hover:bg-primary/40 transition-colors z-10"
        />
        {/* No header here — AgentChat's dense header carries the title, the
            session controls, "open full page" and the collapse chevron. */}
        <div className="flex-1 min-h-0">{chat}</div>
      </div>
    </>
  )
}
