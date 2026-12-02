import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, LayoutDashboard, Settings2, Trash2, FileText, BarChart2, Layers, Table2, KanbanSquare, CalendarDays, Map, Clock, Sparkles, Copy, Check, EyeOff, Home, PanelTop } from 'lucide-react'
import { useState, useCallback } from 'react'
import { useForm } from 'react-hook-form'
import { dashboardsApi } from '@/api/reports'
import { appsApi } from '@/api/apps'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { cn } from '@/utils/cn'
import type { Dashboard } from '@/types/report'
import { isPageHidden } from './pageLayout'
import { readPortalConfig, writePortalConfig } from '@/pages/published/portalConfig'

function getDashboardStats(layout: Record<string, unknown>) {
  const tabs = (layout?.tabs as { widgets?: { type: string }[] }[]) ?? []
  const allWidgets = tabs.flatMap((t) => t.widgets ?? [])
  const count = (type: string) => allWidgets.filter((w) => w.type === type).length
  return {
    tabs: tabs.length,
    tables: count('table'),
    reports: count('report'),
    forms: count('form'),
    charts: count('chart'),
    kanbans: count('kanban'),
    schedules: count('schedule'),
    maps: count('map'),
    timesheets: count('timesheet'),
  }
}

export function DashboardsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()

  const { data: orgRole } = useQuery({
    queryKey: ['my-org-role', orgId],
    queryFn: () => orgsApi.myRole(orgId!),
    enabled: !!orgId,
    staleTime: 30_000,
  })
  const isOrgViewer = orgRole?.role === 'viewer'
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [pageKind, setPageKind] = useState<'standard' | 'custom'>('standard')
  const [deleteTarget, setDeleteTarget] = useState<Dashboard | null>(null)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const copyId = useCallback((e: React.MouseEvent, id: string) => {
    e.stopPropagation()
    navigator.clipboard.writeText(id)
    setCopiedId(id)
    setTimeout(() => setCopiedId(null), 1500)
  }, [])

  const { data: dashboards = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // The portal's chrome settings, so this list can show which page the portal
  // opens on and which one frames the others. Same source the portal reads.
  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })
  const portal = readPortalConfig(app?.config)

  const shellId = dashboards.find(
    (d) => d.id === portal.shell_page_id && d.page_kind === 'custom',
  )?.id ?? null

  // Mirrors PublishedPortal: the configured page if it still exists and is not
  // the shell, otherwise whichever visible page sorts first.
  const homeId =
    dashboards.find((d) => d.id === portal.home_page_id && d.id !== shellId)?.id ??
    dashboards.find((d) => !isPageHidden(d.layout) && d.id !== shellId)?.id ??
    null

  const homeMutation = useMutation({
    mutationFn: (pageId: string | null) =>
      appsApi.update(orgId!, appId!, {
        config: writePortalConfig(app?.config, { home_page_id: pageId }),
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['app', orgId, appId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => dashboardsApi.delete(orgId!, appId!, id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] })
      setDeleteTarget(null)
    },
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      dashboardsApi.create(orgId!, appId!, { ...data, page_kind: pageKind }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      // Custom (AI) pages open straight into the code/AI builder.
      if (pageKind === 'custom') {
        navigate(`/orgs/${orgId}/apps/${appId}/pages/${created.id}/custom`)
      }
      setPageKind('standard')
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  // Standard pages edit in the widget builder; custom pages in the code/AI builder.
  const editPath = (d: Dashboard) =>
    d.page_kind === 'custom'
      ? `/orgs/${orgId}/apps/${appId}/pages/${d.id}/custom`
      : `/orgs/${orgId}/apps/${appId}/pages/${d.id}`

  return (
    <div>
      <PageHeader
        title="Pages"
        description="Build pages with forms, charts, and data grids"
        actions={
          !isOrgViewer && (
            <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('dashboard', 'create')}>
              <Plus className="h-4 w-4" />
              New Page
            </Button>
          )
        }
      />

      {dashboards.length === 0 ? (
        <EmptyState
          icon={LayoutDashboard}
          title="No pages yet"
          description="Create pages to build interactive portals with forms, charts, and tables."
          action={!isOrgViewer ? { label: 'Create Page', onClick: () => setShowCreate(true) } : undefined}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {dashboards.map((d) => {
            const stats = getDashboardStats(d.layout)
            const isCustom = d.page_kind === 'custom'
            return (
              <Card key={d.id} className="hover:border-primary/50 transition-colors cursor-pointer"
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages/${d.id}/view`)}
              >
                <CardHeader>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <CardTitle className="text-sm">{d.name}</CardTitle>
                      <CardDescription className="min-h-[1.25rem]">{d.description ?? ''}</CardDescription>
                      <div className="flex items-center gap-1 mt-1">
                        <span className="font-mono text-[10px] text-muted-foreground/70 truncate">{d.id}</span>
                        <button
                          onClick={(e) => copyId(e, d.id)}
                          className="shrink-0 p-0.5 rounded text-muted-foreground/50 hover:text-muted-foreground transition-colors"
                          title="Copy page ID"
                        >
                          {copiedId === d.id
                            ? <Check className="h-3 w-3 text-green-500" />
                            : <Copy className="h-3 w-3" />}
                        </button>
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      {can('dashboard', 'edit') && d.id !== shellId && (
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            // Clicking the explicit home again clears it, handing
                            // the portal back to its first-visible-page default.
                            homeMutation.mutate(portal.home_page_id === d.id ? null : d.id)
                          }}
                          disabled={homeMutation.isPending}
                          className={cn(
                            'p-1 rounded transition-colors hover:bg-muted/50',
                            homeId === d.id
                              ? 'text-primary'
                              : 'text-muted-foreground/50 hover:text-foreground',
                          )}
                          title={
                            portal.home_page_id === d.id
                              ? 'The portal opens on this page — click to clear'
                              : homeId === d.id
                                ? 'The portal opens here by default (first visible page). Click to pin it.'
                                : 'Make this the page the published portal opens on'
                          }
                        >
                          <Home className="h-3.5 w-3.5" />
                        </button>
                      )}
                      {can('dashboard', 'edit') && (
                        <button
                          onClick={(e) => { e.stopPropagation(); navigate(editPath(d)) }}
                          className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
                          title="Edit page"
                        >
                          <Settings2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                      {can('dashboard', 'delete') && (
                        <button
                          onClick={(e) => { e.stopPropagation(); setDeleteTarget(d) }}
                          className="p-1 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors"
                          title="Delete dashboard"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                </CardHeader>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 pb-3 pt-2 border-t border-border mt-0">
                  {d.id === homeId && (
                    <span
                      className="flex items-center gap-1 text-xs text-primary"
                      title={
                        portal.home_page_id === d.id
                          ? 'The published portal opens on this page'
                          : 'The published portal opens here by default — the first visible page'
                      }
                    >
                      <Home className="h-3 w-3" />
                      Home{portal.home_page_id === d.id ? '' : ' (default)'}
                    </span>
                  )}
                  {d.id === shellId && (
                    <span
                      className="flex items-center gap-1 text-xs text-primary"
                      title="Rendered as chrome around every other page in the published portal"
                    >
                      <PanelTop className="h-3 w-3" />
                      Portal shell
                    </span>
                  )}
                  {isPageHidden(d.layout) && (
                    <span
                      className="flex items-center gap-1 text-xs text-muted-foreground"
                      title="Not listed in the app’s navigation — reachable only by link"
                    >
                      <EyeOff className="h-3 w-3" />
                      Hidden
                    </span>
                  )}
                  {isCustom ? (
                    <span className="flex items-center gap-1 text-xs text-primary">
                      <Sparkles className="h-3 w-3" />
                      Custom (AI) page
                    </span>
                  ) : (
                  <>
                  <span className="flex items-center gap-1 text-xs text-muted-foreground">
                    <Layers className="h-3 w-3" />
                    {stats.tabs} {stats.tabs === 1 ? 'tab' : 'tabs'}
                  </span>
                  {stats.tables > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Table2 className="h-3 w-3" />
                      {stats.tables}
                    </span>
                  )}
                  {stats.reports > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <BarChart2 className="h-3 w-3" />
                      {stats.reports} {stats.reports === 1 ? 'report' : 'reports'}
                    </span>
                  )}
                  {stats.forms > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <FileText className="h-3 w-3" />
                      {stats.forms} {stats.forms === 1 ? 'form' : 'forms'}
                    </span>
                  )}
                  {stats.charts > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <BarChart2 className="h-3 w-3 text-accent" />
                      {stats.charts} {stats.charts === 1 ? 'chart' : 'charts'}
                    </span>
                  )}
                  {stats.kanbans > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <KanbanSquare className="h-3 w-3" />
                      {stats.kanbans} {stats.kanbans === 1 ? 'kanban' : 'kanbans'}
                    </span>
                  )}
                  {stats.schedules > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <CalendarDays className="h-3 w-3" />
                      {stats.schedules} {stats.schedules === 1 ? 'schedule' : 'schedules'}
                    </span>
                  )}
                  {stats.maps > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Map className="h-3 w-3" />
                      {stats.maps} {stats.maps === 1 ? 'map' : 'maps'}
                    </span>
                  )}
                  {stats.timesheets > 0 && (
                    <span className="flex items-center gap-1 text-xs text-muted-foreground">
                      <Clock className="h-3 w-3" />
                      {stats.timesheets} {stats.timesheets === 1 ? 'timesheet' : 'timesheets'}
                    </span>
                  )}
                  </>
                  )}
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <Modal open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Delete Page" size="sm">
        <p className="text-sm text-muted-foreground mb-4">
          Are you sure you want to delete <span className="font-medium text-foreground">{deleteTarget?.name}</span>? This cannot be undone.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
          <Button
            variant="destructive"
            isLoading={deleteMutation.isPending}
            onClick={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
          >
            Delete
          </Button>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null); setPageKind('standard') }} title="Create Page" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <div>
            <label className="text-xs font-medium text-muted-foreground block mb-1.5">Page type</label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setPageKind('standard')}
                className={`flex items-start gap-2 rounded-md border p-2.5 text-left transition-colors ${pageKind === 'standard' ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40'}`}
              >
                <LayoutDashboard className="h-4 w-4 mt-0.5 shrink-0 text-muted-foreground" />
                <span>
                  <span className="block text-sm font-medium text-foreground">Standard</span>
                  <span className="block text-[11px] text-muted-foreground">Widgets: charts, tables, forms</span>
                </span>
              </button>
              <button
                type="button"
                onClick={() => setPageKind('custom')}
                className={`flex items-start gap-2 rounded-md border p-2.5 text-left transition-colors ${pageKind === 'custom' ? 'border-primary bg-primary/5' : 'border-border hover:border-primary/40'}`}
              >
                <Sparkles className="h-4 w-4 mt-0.5 shrink-0 text-primary" />
                <span>
                  <span className="block text-sm font-medium text-foreground">Custom (AI)</span>
                  <span className="block text-[11px] text-muted-foreground">Build a full page with AI + code</span>
                </span>
              </button>
            </div>
          </div>
          <Input label="Page Name" placeholder="Home" required {...register('name')} />
          <Textarea label="Description" placeholder="What does this dashboard show?" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending}>Create</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
