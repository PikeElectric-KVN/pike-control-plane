import { useQuery } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import {
  Table, FileText, BarChart2, Workflow, Users, GitBranch,
  LayoutDashboard, Code2, ArrowRight, Clock, CheckCircle2, Circle,
  Sparkles,
  KanbanSquare, CalendarDays, Map, ScrollText,
} from 'lucide-react'
import { appsApi } from '@/api/apps'
import { tablesApi } from '@/api/tables'
import { formsApi } from '@/api/forms'
import { reportsApi, dashboardsApi } from '@/api/reports'
import { workflowsApi } from '@/api/workflows'
import { membersApi } from '@/api/members'
import { publishingApi } from '@/api/publishing'
import { viewsApi } from '@/api/views'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { formatRelative } from '@/utils/formatters'
import { useAppBuilderDock } from '@/store/appBuilderDockStore'

// ── Stat card ────────────────────────────────────────────────────────────────

function StatCard({
  icon: Icon,
  label,
  count,
  color,
  onClick,
}: {
  icon: React.ElementType
  label: string
  count: number | undefined
  color: string
  onClick: () => void
}) {
  return (
    <button
      onClick={onClick}
      className="group flex flex-col gap-3 rounded-xl border border-border bg-card p-4 text-left hover:border-primary/40 hover:bg-muted/30 transition-all"
    >
      <div className="flex items-center justify-between">
        <div className={`rounded-lg p-2 ${color}`}>
          <Icon className="h-4 w-4" />
        </div>
        <ArrowRight className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary group-hover:translate-x-0.5 transition-all" />
      </div>
      <div>
        <p className="text-2xl font-bold text-foreground tabular-nums">
          {count === undefined ? '—' : count}
        </p>
        <p className="text-xs text-muted-foreground mt-0.5">{label}</p>
      </div>
    </button>
  )
}

// ── Page ─────────────────────────────────────────────────────────────────────

export function AppHome() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const navigate = useNavigate()
  const { isAdmin } = useAppPermissions(appId)
  const go = (path: string) => navigate(`/orgs/${orgId}/apps/${appId}/${path}`)
  // The App Builder is a panel on every app screen now, not a page to go to.
  const openDock = useAppBuilderDock((s) => s.setOpen)

  // ── Data fetches (parallel) ───────────────────────────────────────────────

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: forms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: reports = [] } = useQuery({
    queryKey: ['reports', orgId, appId],
    queryFn: () => reportsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: dashboards = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: workflows = [] } = useQuery({
    queryKey: ['workflows', orgId, appId],
    queryFn: () => workflowsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: members = [] } = useQuery({
    queryKey: ['members', orgId, appId],
    queryFn: () => membersApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: versions = [] } = useQuery({
    queryKey: ['versions', orgId, appId],
    queryFn: () => publishingApi.versions(orgId!, appId!),
    enabled: !!orgId && !!appId && isAdmin,
  })

  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  if (!app) return null

  const latestVersion = versions[0]
  const activeWorkflows = workflows.filter((w) => w.is_active).length
  const kanbans = reports.filter((r) => r.report_type === 'kanban')
  const schedules = reports.filter((r) => r.report_type === 'schedule')
  const charts = reports.filter((r) => r.report_type === 'chart')
  const maps = reports.filter((r) => r.report_type === 'map')
  const timesheets = reports.filter((r) => r.report_type === 'timesheet')
  const tableReports = reports.filter((r) => !['kanban', 'schedule', 'chart', 'map', 'timesheet'].includes(r.report_type))

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="space-y-6">
      <PageHeader
        title={app.name}
        description={app.description ?? undefined}
        actions={
          <div className="flex items-center gap-2">
            <Badge variant={app.status === 'published' ? 'success' : 'secondary'}>
              {app.status === 'published' ? (
                <><CheckCircle2 className="h-3 w-3 mr-1" /> Published</>
              ) : (
                <><Circle className="h-3 w-3 mr-1" /> Draft</>
              )}
            </Badge>
            {isAdmin && (
              <Button variant="outline" size="sm" onClick={() => go('publish')}>
                <GitBranch className="h-3.5 w-3.5" />
                {latestVersion ? `v${latestVersion.version_number}` : 'Publish'}
              </Button>
            )}
          </div>
        }
      />

      {/* ── App info bar ─────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-xs text-muted-foreground border-b border-border pb-4">
        <span className="flex items-center gap-1.5">
          <Clock className="h-3.5 w-3.5" />
          Updated {formatRelative(app.updated_at)}
        </span>
        {isAdmin && latestVersion && (
          <span className="flex items-center gap-1.5">
            <GitBranch className="h-3.5 w-3.5" />
            Last published {formatRelative(latestVersion.created_at)}
            {latestVersion.release_notes && (
              <span className="text-foreground/60 italic">— {latestVersion.release_notes}</span>
            )}
          </span>
        )}
        {isAdmin && !latestVersion && (
          <span className="text-warning">Never published</span>
        )}
        {isAdmin && <span>{versions.length} version{versions.length !== 1 ? 's' : ''}</span>}
      </div>

      {/* ── Stat cards ───────────────────────────────────────────────────── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-3">
        <StatCard icon={Table}          label="Tables"     count={tables.length}          color="bg-info/10 text-info"        onClick={() => go('tables')} />
        <StatCard icon={FileText}       label="Forms"      count={forms.length}           color="bg-success/10 text-success"  onClick={() => go('forms')} />
        <StatCard icon={ScrollText}     label="Reports"    count={tableReports.length}    color="bg-accent/10 text-accent"    onClick={() => go('reports')} />
        <StatCard icon={KanbanSquare}   label="Kanbans"    count={kanbans.length}         color="bg-warning/10 text-warning"  onClick={() => go('kanbans')} />
        <StatCard icon={CalendarDays}   label="Schedules"  count={schedules.length}       color="bg-info/10 text-info"        onClick={() => go('schedules')} />
        <StatCard icon={BarChart2}      label="Charts"     count={charts.length}          color="bg-accent/10 text-accent"    onClick={() => go('charts')} />
        <StatCard icon={Map}            label="Maps"       count={maps.length}            color="bg-success/10 text-success"  onClick={() => go('maps')} />
        <StatCard icon={Clock}          label="Timesheets" count={timesheets.length}       color="bg-info/10 text-info"        onClick={() => go('timesheets')} />
        <StatCard icon={LayoutDashboard}label="Pages"      count={dashboards.length}      color="bg-warning/10 text-warning"  onClick={() => go('pages')} />
        <StatCard icon={Workflow}       label="Workflows"  count={workflows.length}       color="bg-primary/10 text-primary"  onClick={() => go('workflows')} />
        <StatCard icon={Code2}          label="Views"      count={views.length}           color="bg-accent/10 text-accent"    onClick={() => go('views')} />
        {isAdmin && <StatCard icon={Users}      label="Members"  count={members.length}  color="bg-info/10 text-info"       onClick={() => go('members')} />}
        {isAdmin && <StatCard icon={GitBranch}  label="Versions" count={versions.length} color="bg-success/10 text-success"  onClick={() => go('publish')} />}
      </div>

      {/* ── App Builder launcher (admin only) ────────────────────────────── */}
      {isAdmin && (
        <button
          onClick={() => openDock(true)}
          className="w-full group flex items-center gap-3 rounded-xl border border-border bg-card p-4 text-left hover:border-primary/40 hover:bg-muted/30 transition-all"
        >
          <div className="rounded-lg p-2 bg-primary/10 text-primary">
            <Sparkles className="h-4 w-4" />
          </div>
          <div className="flex-1 min-w-0">
            <p className="text-sm font-semibold text-foreground">App Builder</p>
            <p className="text-xs text-muted-foreground mt-0.5">
              Build and refine this app conversationally — ask in plain language to add tables,
              fields, forms, pages or workflows. Opens the panel on the right, which stays with
              you on every screen in this app; the conversation is shared with the whole team.
            </p>
          </div>
          <ArrowRight className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary group-hover:translate-x-0.5 transition-all shrink-0" />
        </button>
      )}

      {/* ── Bottom row: active workflows + recent versions (admin only) ────── */}
      {isAdmin && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">

          {/* Active workflows */}
          <div className="rounded-xl border border-border bg-card p-4">
            <div className="flex items-center justify-between mb-3">
              <p className="text-sm font-semibold text-foreground flex items-center gap-2">
                <Workflow className="h-4 w-4 text-primary" />
                Workflows
              </p>
              <button onClick={() => go('workflows')} className="text-xs text-primary hover:underline">
                View all
              </button>
            </div>
            {workflows.length === 0 ? (
              <p className="text-xs text-muted-foreground py-3 text-center">No workflows yet.</p>
            ) : (
              <div className="space-y-2">
                {workflows.slice(0, 5).map((wf) => (
                  <div key={wf.id} className="flex items-center justify-between text-xs">
                    <span className="text-foreground truncate flex-1">{wf.name}</span>
                    <Badge variant={wf.is_active ? 'success' : 'secondary'} className="text-[10px] shrink-0 ml-2">
                      {wf.is_active ? 'active' : 'off'}
                    </Badge>
                  </div>
                ))}
                {workflows.length > 5 && (
                  <p className="text-xs text-muted-foreground">+{workflows.length - 5} more</p>
                )}
              </div>
            )}
            {workflows.length > 0 && (
              <p className="text-xs text-muted-foreground mt-3 pt-3 border-t border-border">
                {activeWorkflows} of {workflows.length} active
              </p>
            )}
          </div>

          {/* Version history */}
          <div className="rounded-xl border border-border bg-card p-4">
            <div className="flex items-center justify-between mb-3">
              <p className="text-sm font-semibold text-foreground flex items-center gap-2">
                <GitBranch className="h-4 w-4 text-success" />
                Version History
              </p>
              <button onClick={() => go('publish')} className="text-xs text-primary hover:underline">
                View all
              </button>
            </div>
            {versions.length === 0 ? (
              <div className="py-3 text-center">
                <p className="text-xs text-muted-foreground">Not published yet.</p>
                <button
                  onClick={() => go('publish')}
                  className="text-xs text-primary hover:underline mt-1"
                >
                  Publish now →
                </button>
              </div>
            ) : (
              <div className="space-y-2">
                {versions.slice(0, 5).map((v) => (
                  <div key={v.id} className="flex items-start justify-between text-xs gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <Badge variant="outline" className="text-[10px] shrink-0">v{v.version_number}</Badge>
                      {v.reverted_from && (
                        <Badge variant="secondary" className="text-[10px] shrink-0">revert</Badge>
                      )}
                      <span className="text-muted-foreground truncate">
                        {v.release_notes ?? 'No release notes'}
                      </span>
                    </div>
                    <span className="text-muted-foreground/60 shrink-0 whitespace-nowrap">
                      {formatRelative(v.created_at)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

        </div>
      )}
    </div>
  )
}
