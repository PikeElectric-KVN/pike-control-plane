import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import {
  LayoutDashboard, Table, FileText, BarChart2, Workflow, Users,
  Activity, CheckCircle2, XCircle, TrendingUp, Database,
} from 'lucide-react'
import {
  AreaChart, Area, BarChart, Bar, PieChart, Pie, Cell,
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Legend,
} from 'recharts'
import { orgsApi } from '@/api/orgs'
import { PageHeader } from '@/components/ui/page-header'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { formatRelative } from '@/utils/formatters'

// ─── Palette ────────────────────────────────────────────────────────────────
// Data-series colours only — they have to read the same on every theme, so they
// stay fixed. Chart *chrome* (grid, ticks, tooltip) uses theme tokens instead;
// the dark-only border/surface/bg entries that used to live here were what made
// the grid a near-black mesh on the light themes.
const COLORS = {
  accent: '#6C63FF',
  success: '#34D399',
  warning: '#FBBF24',
  danger: '#F87171',
  info: '#60A5FA',
  muted: '#8B90A8',
}

const CATEGORY_COLORS: Record<string, string> = {
  data: COLORS.accent,
  schema: COLORS.info,
  auth: COLORS.warning,
  workflow: COLORS.success,
  admin: COLORS.danger,
}

const STATUS_COLORS: Record<string, string> = {
  published: COLORS.success,
  draft: COLORS.muted,
}

const RUN_COLORS: Record<string, string> = {
  success: COLORS.success,
  failed: COLORS.danger,
  running: COLORS.warning,
}

const CATEGORY_LABELS: Record<string, string> = {
  data: 'Data',
  schema: 'Schema',
  auth: 'Auth',
  workflow: 'Workflow',
  admin: 'Admin',
}

// ─── Stat card ───────────────────────────────────────────────────────────────
function StatCard({
  icon: Icon,
  label,
  value,
  sub,
  color = 'accent',
}: {
  icon: React.ElementType
  label: string
  value: number | string
  sub?: string
  color?: keyof typeof COLORS
}) {
  return (
    <Card>
      <CardContent className="pt-5 pb-4">
        <div className="flex items-start justify-between">
          <div>
            <p className="text-xs text-muted-foreground mb-1">{label}</p>
            <p className="text-3xl font-semibold text-foreground">{value}</p>
            {sub && <p className="text-xs text-muted-foreground mt-1">{sub}</p>}
          </div>
          <div
            className="h-10 w-10 rounded-lg flex items-center justify-center shrink-0"
            style={{ background: `${COLORS[color]}20` }}
          >
            <Icon className="h-5 w-5" style={{ color: COLORS[color] }} />
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

// ─── Custom tooltip ───────────────────────────────────────────────────────────
function ChartTooltip({ active, payload, label }: any) {
  if (!active || !payload?.length) return null
  return (
    <div className="rounded-md border border-border bg-surface-raised px-3 py-2 text-xs shadow-lg">
      <p className="text-muted-foreground mb-1">{label}</p>
      {payload.map((p: any) => (
        <p key={p.dataKey} style={{ color: p.color }}>
          {p.name ?? p.dataKey}: <span className="font-semibold text-foreground">{p.value}</span>
        </p>
      ))}
    </div>
  )
}

// ─── Event type badge ─────────────────────────────────────────────────────────
function EventTypeBadge({ category }: { category: string }) {
  const color = CATEGORY_COLORS[category] ?? COLORS.muted
  return (
    <span
      className="inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-medium"
      style={{ background: `${color}20`, color }}
    >
      {CATEGORY_LABELS[category] ?? category}
    </span>
  )
}

// ─── Main page ─────────────────────────────────────────────────────────────────
export function OrgOverviewPage() {
  const { orgId } = useParams<{ orgId: string }>()

  const { data: metrics, isLoading, isError, error } = useQuery({
    queryKey: ['org-metrics', orgId],
    queryFn: () => orgsApi.metrics(orgId!),
    enabled: !!orgId,
    refetchInterval: 60_000,
    retry: 1,
  })

  if (isLoading) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Overview" description="Organization-wide metrics and activity" />
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="h-24 rounded-lg bg-surface border border-border animate-pulse" />
          ))}
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <div className="lg:col-span-2 h-64 rounded-lg bg-surface border border-border animate-pulse" />
          <div className="h-64 rounded-lg bg-surface border border-border animate-pulse" />
        </div>
      </div>
    )
  }

  if (isError || !metrics) {
    return (
      <div className="flex flex-col gap-4">
        <PageHeader title="Overview" description="Organization-wide metrics and activity" />
        <div className="flex flex-col items-center justify-center py-24 gap-3 text-center">
          <div className="h-12 w-12 rounded-full bg-destructive/10 flex items-center justify-center">
            <XCircle className="h-6 w-6 text-destructive" />
          </div>
          <p className="text-sm font-medium text-foreground">Failed to load metrics</p>
          <p className="text-xs text-muted-foreground max-w-sm">
            {(error as Error)?.message || 'Could not fetch organization metrics. Please try refreshing the page.'}
          </p>
        </div>
      </div>
    )
  }

  const totalWorkflowRuns = metrics.workflow_runs_by_status.reduce((s, r) => s + r.count, 0)
  const successRuns = metrics.workflow_runs_by_status.find((r) => r.status === 'success')?.count ?? 0
  const successRate = totalWorkflowRuns > 0 ? Math.round((successRuns / totalWorkflowRuns) * 100) : null

  // Axis tick formatter: shorten day label to "Mar 15"
  const fmtDay = (d: string) => {
    const dt = new Date(d + 'T00:00:00')
    return dt.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
  }

  return (
    <div className="flex flex-col gap-6 pb-8">
      <PageHeader title="Overview" description="Organization-wide metrics and activity" />

      {/* ── KPI stat grid ── */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        <StatCard icon={LayoutDashboard} label="Total Apps" value={metrics.total_apps}
          sub={`${metrics.apps_by_status.find((s) => s.status === 'published')?.count ?? 0} published`}
          color="accent" />
        <StatCard icon={Database} label="Tables" value={metrics.total_tables} color="info" />
        <StatCard icon={FileText} label="Forms" value={metrics.total_forms} color="warning" />
        <StatCard icon={BarChart2} label="Reports" value={metrics.total_reports} color="success" />
        <StatCard icon={LayoutDashboard} label="Dashboards" value={metrics.total_dashboards} color="accent" />
        <StatCard icon={Workflow} label="Workflows" value={metrics.total_workflows}
          sub={`${metrics.active_workflows} active`} color="success" />
        <StatCard icon={Users} label="Members" value={metrics.total_members} color="info" />
        <StatCard icon={Activity} label="Events (30d)" value={metrics.audit_events_30d}
          sub="audit log entries" color="muted" />
      </div>

      {/* ── Charts row 1 ── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Activity line chart */}
        <Card className="lg:col-span-2">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Activity — Last 14 Days</CardTitle>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={220} className="text-muted-foreground">
              <AreaChart data={metrics.activity_by_day} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                <defs>
                  <linearGradient id="actGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor={COLORS.accent} stopOpacity={0.3} />
                    <stop offset="95%" stopColor={COLORS.accent} stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid className="stroke-border" vertical={false} />
                <XAxis dataKey="day" tickFormatter={fmtDay} tick={{ fontSize: 11, fill: 'currentColor' }}
                  tickLine={false} axisLine={false} interval={2} />
                <YAxis tick={{ fontSize: 11, fill: 'currentColor' }} tickLine={false} axisLine={false} />
                <Tooltip content={<ChartTooltip />} cursor={{ stroke: 'rgba(128,128,128,0.4)', strokeWidth: 1 }} />
                <Area type="monotone" dataKey="count" name="Events" stroke={COLORS.accent}
                  strokeWidth={2} fill="url(#actGrad)" dot={false} activeDot={{ r: 4 }}
                  isAnimationActive animationBegin={300} animationDuration={800} />
              </AreaChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        {/* Apps by status donut */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Apps by Status</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col items-center">
            <ResponsiveContainer width="100%" height={160} className="text-muted-foreground">
              <PieChart>
                <Pie data={metrics.apps_by_status} dataKey="count" nameKey="status"
                  cx="50%" cy="50%" innerRadius={45} outerRadius={70} paddingAngle={3}
                  isAnimationActive animationBegin={300} animationDuration={800}>
                  {metrics.apps_by_status.map((entry) => (
                    <Cell key={entry.status} fill={STATUS_COLORS[entry.status] ?? COLORS.muted} />
                  ))}
                </Pie>
                <Tooltip content={<ChartTooltip />} />
              </PieChart>
            </ResponsiveContainer>
            <div className="flex gap-4 mt-2">
              {metrics.apps_by_status.map((s) => (
                <div key={s.status} className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <span className="h-2.5 w-2.5 rounded-full shrink-0"
                    style={{ background: STATUS_COLORS[s.status] ?? COLORS.muted }} />
                  <span className="capitalize">{s.status}</span>
                  <span className="font-semibold text-foreground">{s.count}</span>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* ── Charts row 2 ── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Audit events by category bar */}
        <Card className="lg:col-span-2">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Audit Events by Category (30d)</CardTitle>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={200} className="text-muted-foreground">
              <BarChart
                data={metrics.audit_by_category.map((d) => ({ ...d, label: CATEGORY_LABELS[d.category] ?? d.category }))}
                margin={{ top: 4, right: 8, left: -20, bottom: 0 }}
              >
                <CartesianGrid className="stroke-border" vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: 'currentColor' }} tickLine={false} axisLine={false} />
                <YAxis tick={{ fontSize: 11, fill: 'currentColor' }} tickLine={false} axisLine={false} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: 'rgba(128,128,128,0.1)' }} />
                <Bar dataKey="count" name="Events" radius={[4, 4, 0, 0]}
                  isAnimationActive animationBegin={300} animationDuration={800}>
                  {metrics.audit_by_category.map((entry) => (
                    <Cell key={entry.category} fill={CATEGORY_COLORS[entry.category] ?? COLORS.accent} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        {/* Workflow runs donut */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Workflow Runs (30d)</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col items-center">
            {totalWorkflowRuns === 0 ? (
              <div className="flex-1 flex items-center justify-center py-8 text-sm text-muted-foreground">
                No runs yet
              </div>
            ) : (
              <>
                <ResponsiveContainer width="100%" height={160} className="text-muted-foreground">
                  <PieChart>
                    <Pie data={metrics.workflow_runs_by_status} dataKey="count" nameKey="status"
                      cx="50%" cy="50%" innerRadius={45} outerRadius={70} paddingAngle={3}
                      isAnimationActive animationBegin={300} animationDuration={800}>
                      {metrics.workflow_runs_by_status.map((entry) => (
                        <Cell key={entry.status} fill={RUN_COLORS[entry.status] ?? COLORS.muted} />
                      ))}
                    </Pie>
                    <Tooltip content={<ChartTooltip />} />
                  </PieChart>
                </ResponsiveContainer>
                <div className="flex gap-3 mt-2 flex-wrap justify-center">
                  {metrics.workflow_runs_by_status.map((s) => (
                    <div key={s.status} className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <span className="h-2.5 w-2.5 rounded-full shrink-0"
                        style={{ background: RUN_COLORS[s.status] ?? COLORS.muted }} />
                      <span className="capitalize">{s.status}</span>
                      <span className="font-semibold text-foreground">{s.count}</span>
                    </div>
                  ))}
                </div>
                {successRate !== null && (
                  <p className="text-xs text-muted-foreground mt-2">
                    <span className="text-success font-semibold">{successRate}%</span> success rate
                  </p>
                )}
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* ── Charts row 3 ── */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Apps created trend */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">New Apps — Last 14 Days</CardTitle>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={180} className="text-muted-foreground">
              <BarChart data={metrics.apps_trend} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                <CartesianGrid className="stroke-border" vertical={false} />
                <XAxis dataKey="day" tickFormatter={fmtDay} tick={{ fontSize: 11, fill: 'currentColor' }}
                  tickLine={false} axisLine={false} interval={2} />
                <YAxis tick={{ fontSize: 11, fill: 'currentColor' }} tickLine={false} axisLine={false}
                  allowDecimals={false} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: 'rgba(128,128,128,0.1)' }} />
                <Bar dataKey="count" name="Apps Created" fill={COLORS.info} radius={[4, 4, 0, 0]}
                  isAnimationActive animationBegin={300} animationDuration={800} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>

        {/* Workflow active/inactive bar */}
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Workflow Status</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4 pt-2">
            {metrics.total_workflows === 0 ? (
              <p className="text-sm text-muted-foreground py-8 text-center">No workflows yet</p>
            ) : (
              <>
                <WorkflowBar label="Active" value={metrics.active_workflows} total={metrics.total_workflows} color={COLORS.success} />
                <WorkflowBar label="Inactive" value={metrics.inactive_workflows} total={metrics.total_workflows} color={COLORS.muted} />
                <div className="mt-2 flex gap-6">
                  <div className="flex items-center gap-2 text-sm">
                    <CheckCircle2 className="h-4 w-4 text-success" />
                    <span className="text-muted-foreground">Active</span>
                    <span className="font-semibold text-foreground">{metrics.active_workflows}</span>
                  </div>
                  <div className="flex items-center gap-2 text-sm">
                    <XCircle className="h-4 w-4 text-muted-foreground" />
                    <span className="text-muted-foreground">Inactive</span>
                    <span className="font-semibold text-foreground">{metrics.inactive_workflows}</span>
                  </div>
                </div>
              </>
            )}
          </CardContent>
        </Card>
      </div>

      {/* ── Recent activity ── */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm flex items-center gap-2">
            <TrendingUp className="h-4 w-4 text-muted-foreground" />
            Recent Activity
          </CardTitle>
        </CardHeader>
        <CardContent>
          {metrics.recent_activity.length === 0 ? (
            <p className="text-sm text-muted-foreground py-4 text-center">No activity recorded yet</p>
          ) : (
            <div className="divide-y divide-border/50">
              {metrics.recent_activity.map((evt, i) => (
                <div key={i} className="flex items-center gap-3 py-2.5">
                  <EventTypeBadge category={evt.event_category} />
                  <span className="text-xs text-foreground font-mono flex-1">
                    {evt.event_type.replace(/_/g, ' ')}
                    {evt.resource_type && (
                      <span className="text-muted-foreground"> · {evt.resource_type}</span>
                    )}
                  </span>
                  <span className="text-xs text-muted-foreground shrink-0">
                    {formatRelative(evt.created_at)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}

// Progress bar helper
function WorkflowBar({ label, value, total, color }: { label: string; value: number; total: number; color: string }) {
  const pct = total > 0 ? Math.round((value / total) * 100) : 0
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{label}</span>
        <span>{value} <span className="text-foreground/40">({pct}%)</span></span>
      </div>
      <div className="h-2 w-full rounded-full bg-surface-raised overflow-hidden">
        <div className="h-full rounded-full transition-all" style={{ width: `${pct}%`, background: color }} />
      </div>
    </div>
  )
}
