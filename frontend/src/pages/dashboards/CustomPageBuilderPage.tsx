import { useEffect, useMemo, useRef, useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Clock, Save, Sparkles, AlertCircle } from 'lucide-react'
import CodeMirror from '@uiw/react-codemirror'
import { dracula } from '@uiw/codemirror-theme-dracula'
import { dashboardsApi } from '@/api/reports'
import { aiCheckpointsApi } from '@/api/aiCheckpoints'
import { Button } from '@/components/ui/button'
import { PageVisibilityToggle } from '@/components/dashboards/PageVisibilityToggle'
import { isPageHidden } from './pageLayout'
import { CustomPageFrame } from '@/components/custom-page/CustomPageFrame'
import type { CustomPageContent, CustomPageChatMessage } from '@/types'
import { useAppBuilderDock } from '@/store/appBuilderDockStore'

type EditorTab = 'html' | 'css' | 'js'

export function CustomPageBuilderPage() {
  const { orgId, appId, dashboardId } = useParams<{ orgId: string; appId: string; dashboardId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  // Asking the AI for a page happens in the App Builder panel now — one agent,
  // one app-level conversation, on every screen.
  const openDock = useAppBuilderDock((s) => s.setOpen)

  const [html, setHtml] = useState('')
  const [css, setCss] = useState('')
  const [js, setJs] = useState('')
  // Kept only to round-trip them on save: `ai_prompt` and the transcript from
  // when this page had its own chat are the team's record of how it was built,
  // so saving from the editors must not wipe them. Nothing writes them now.
  const [aiPrompt, setAiPrompt] = useState('')
  const [chat, setChat] = useState<CustomPageChatMessage[]>([])
  const [tab, setTab] = useState<EditorTab>('html')
  const [err, setErr] = useState<string | null>(null)
  const [previewContent, setPreviewContent] = useState<CustomPageContent | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [showCheckpoints, setShowCheckpoints] = useState(false)
  const checkpointsRef = useRef<HTMLDivElement>(null)

  // Close the checkpoints popover on outside click.
  useEffect(() => {
    if (!showCheckpoints) return
    const handler = (e: MouseEvent) => {
      if (checkpointsRef.current && !checkpointsRef.current.contains(e.target as Node)) {
        setShowCheckpoints(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [showCheckpoints])

  const { data: checkpoints = [], refetch: refetchCheckpoints } = useQuery({
    queryKey: ['ai-checkpoints', appId, dashboardId],
    queryFn: () => aiCheckpointsApi.list(appId!, dashboardId!),
    enabled: !!appId && !!dashboardId,
  })

  const createCheckpointMutation = useMutation({
    mutationFn: (args: { label: string; snapshot: { html: string; css: string; js: string } }) =>
      aiCheckpointsApi.create(appId!, {
        resource_type: 'dashboard',
        resource_id: dashboardId!,
        label: args.label,
        content: args.snapshot,
      }),
    onSuccess: () => refetchCheckpoints(),
    onError: (e: any) => setErr(e?.message ?? 'Failed to save checkpoint.'),
  })

  const deleteCheckpointMutation = useMutation({
    mutationFn: (checkpointId: string) => aiCheckpointsApi.delete(appId!, checkpointId),
    onSuccess: () => refetchCheckpoints(),
  })

  const { data: dashboard, isError: dashboardError } = useQuery({
    queryKey: ['dashboard', dashboardId],
    queryFn: () => dashboardsApi.get(orgId!, appId!, dashboardId!),
    enabled: !!dashboardId,
    staleTime: 0,
  })

  // A stale cross-app id (e.g. leaked by an old export/import bug) must never
  // load the other app's page into the builder — Save would PATCH that app's row.
  const wrongApp = !!dashboard && !!appId && dashboard.app_id !== appId

  useEffect(() => {
    if (dashboard && !loaded) {
      const c = dashboard.custom_content
      setHtml(c?.html ?? '')
      setCss(c?.css ?? '')
      setJs(c?.js ?? '')
      setAiPrompt(c?.ai_prompt ?? '')
      setChat(c?.chat_history ?? [])
      setPreviewContent({ html: c?.html ?? '', css: c?.css ?? '', js: c?.js ?? '' })
      setLoaded(true)
    }
  }, [dashboard, loaded])

  // Nav visibility. A custom page never writes `layout` otherwise, so spreading
  // the server's copy is enough to keep the icon keys intact.
  const hiddenMutation = useMutation({
    mutationFn: (hidden: boolean) => {
      // PATCH replaces `layout` wholesale, so drop the key rather than send
      // `hidden: false` — that keeps the stored shape the same as a page that
      // was never hidden.
      const rest = Object.fromEntries(
        Object.entries(dashboard?.layout ?? {}).filter(([k]) => k !== 'hidden'),
      )
      return dashboardsApi.update(orgId!, appId!, dashboardId!, {
        layout: hidden ? { ...rest, hidden: true } : rest,
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dashboard', dashboardId] })
      qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] })
    },
    onError: () => setErr('Could not change page visibility.'),
  })

  const liveContent = useMemo<CustomPageContent>(() => ({ html, css, js }), [html, css, js])

  // Debounce live edits into the preview so it auto-updates 500ms after the
  // user stops typing rather than on every keystroke.
  useEffect(() => {
    const t = setTimeout(() => setPreviewContent(liveContent), 500)
    return () => clearTimeout(t)
  }, [liveContent])

  const saveMutation = useMutation({
    mutationFn: () =>
      dashboardsApi.update(orgId!, appId!, dashboardId!, {
        page_kind: 'custom',
        // Spread the stored content first so keys this editor doesn't own
        // (e.g. `source` on an imported HTML app) survive a manual save.
        custom_content: { ...dashboard?.custom_content, html, css, js, ai_prompt: aiPrompt || null, chat_history: chat },
      }),
    onSuccess: () => {
      setErr(null)
      qc.invalidateQueries({ queryKey: ['dashboard', dashboardId] })
      qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] })
    },
    onError: (e: any) => setErr(e?.response?.data?.detail ?? e?.message ?? 'Save failed.'),
  })

  const editorValue = tab === 'html' ? html : tab === 'css' ? css : js
  const setEditorValue = tab === 'html' ? setHtml : tab === 'css' ? setCss : setJs

  if (dashboardError || wrongApp) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <p className="text-sm font-medium text-muted-foreground">Page not found in this app</p>
        <p className="text-xs text-muted-foreground mt-1">
          It may have been deleted, or the link points at a page in another app.
        </p>
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages`)}
          className="text-xs text-primary hover:underline mt-2"
        >
          Back to Pages
        </button>
      </div>
    )
  }

  return (
    <div className="flex flex-col h-[calc(100vh-7rem)]">
      {/* Header */}
      <div className="flex items-center gap-3 mb-3">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        {/* The preview below renders the page's own title bar (the generator is
            required to lead with a `pk-toolbar` + `pk-h1`), so this identifies
            what is being edited without competing as a second heading. */}
        <div className="flex-1 min-w-0">
          <p className="text-xs text-muted-foreground truncate">
            <span className="font-medium text-foreground">{dashboard?.name ?? 'Custom Page'}</span>
            {' · '}Custom (AI) page — full HTML/CSS/JS, sandboxed
          </p>
        </div>
        <PageVisibilityToggle
          hidden={isPageHidden(dashboard?.layout)}
          onChange={(h) => hiddenMutation.mutate(h)}
          disabled={!dashboard || hiddenMutation.isPending}
        />
        <div className="relative" ref={checkpointsRef}>
          <Button variant="outline" size="sm" onClick={() => setShowCheckpoints((v) => !v)} title="Checkpoints">
            <Clock className="h-4 w-4 mr-1.5" />
            Checkpoints{checkpoints.length > 0 && <span className="ml-1 text-[10px] text-muted-foreground">({checkpoints.length})</span>}
          </Button>
          {showCheckpoints && (
            <div className="absolute right-0 top-full mt-1 z-30 w-80 rounded-lg border border-border bg-popover shadow-lg p-3 space-y-2">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold text-foreground flex items-center gap-1.5">
                  <Clock className="h-3.5 w-3.5 text-muted-foreground" /> Checkpoints
                </p>
                <Button size="sm" variant="outline" onClick={() => createCheckpointMutation.mutate({ label: 'Manual checkpoint', snapshot: { html, css, js } })} isLoading={createCheckpointMutation.isPending}>
                  Save
                </Button>
              </div>
              {checkpoints.length === 0 ? (
                <p className="text-[11px] text-muted-foreground italic">No checkpoints yet. Save one before a risky edit to get a restore point.</p>
              ) : (
                <div className="space-y-1 max-h-56 overflow-y-auto">
                  {checkpoints.map((cp) => (
                    <div key={cp.id} className="flex items-center gap-2 rounded-md border border-border bg-surface/50 px-2 py-1.5">
                      <div className="flex-1 min-w-0">
                        <p className="text-xs font-medium text-foreground truncate">{cp.label}</p>
                        <p className="text-[10px] text-muted-foreground">{new Date(cp.created_at).toLocaleString()}</p>
                      </div>
                      <button
                        onClick={() => { setHtml(cp.content.html); setCss(cp.content.css); setJs(cp.content.js); setShowCheckpoints(false) }}
                        className="shrink-0 text-[11px] px-2 py-0.5 rounded border border-border text-muted-foreground hover:text-foreground hover:border-primary/50 transition-colors"
                      >
                        Restore
                      </button>
                      <button
                        onClick={() => deleteCheckpointMutation.mutate(cp.id)}
                        className="shrink-0 text-[11px] px-1.5 py-0.5 rounded border border-border text-muted-foreground hover:text-destructive hover:border-destructive/40 transition-colors"
                        title="Delete checkpoint"
                      >
                        ×
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
        <Button variant="outline" size="sm" onClick={() => saveMutation.mutate()} isLoading={saveMutation.isPending}>
          <Save className="h-4 w-4 mr-1.5" /> Save
        </Button>
      </div>

      {err && (
        <div className="flex items-center gap-2 text-xs text-destructive mb-2">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" /> {err}
        </div>
      )}
      <div className="flex-1 grid grid-cols-2 gap-3 min-h-0">
        {/* Left: code editors */}
        <div className="flex flex-col min-h-0 border border-border rounded-lg overflow-hidden">
          {/* Editor tabs */}
          <div className="flex items-center gap-0.5 border-b border-border px-2 bg-surface">
            {(['html', 'css', 'js'] as EditorTab[]).map((t) => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`flex items-center gap-1.5 px-3 py-1.5 text-xs uppercase tracking-wide border-b-2 transition-colors ${
                  tab === t ? 'border-primary text-primary font-medium' : 'border-transparent text-muted-foreground hover:text-foreground'
                }`}
              >
                {t}
              </button>
            ))}
            {/* Where the per-page chat tab used to be: one AI, app-wide. */}
            <button
              onClick={() => openDock(true)}
              title="Open the App Builder panel (Ctrl+I)"
              className="ml-auto flex items-center gap-1.5 px-2 py-1 text-[11px] text-muted-foreground hover:text-primary transition-colors"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Build with AI
            </button>
          </div>

          <div className="flex-1 min-h-0 overflow-auto">
            <CodeMirror
              value={editorValue}
              onChange={(v) => setEditorValue(v)}
              theme={dracula}
              height="100%"
              style={{ height: '100%', fontSize: 13 }}
            />
          </div>
        </div>

        {/* Right: live preview */}
        <div className="flex flex-col min-h-0 border border-border rounded-lg overflow-hidden bg-background">
          <div className="px-3 py-1.5 border-b border-border bg-surface text-[11px] text-muted-foreground">
            Preview (sandboxed) — updates automatically as you edit
          </div>
          <div className="flex-1 min-h-0">
            <CustomPageFrame content={previewContent} orgId={orgId!} appId={appId!} title={dashboard?.name} />
          </div>
        </div>
      </div>
    </div>
  )
}
