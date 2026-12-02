import { useState } from 'react'
import { NavLink, useParams } from 'react-router-dom'
import {
  LayoutDashboard,
  Database,
  Table,
  FileText,
  ScrollText,
  Grid3x3,
  BarChart2,
  Workflow,
  Users,
  Settings,
  Shield,
  ShieldCheck,
  Activity,
  Home,
  Code2,
  MessageSquare,
  KanbanSquare,
  Layers,
  CalendarDays,
  Map,
  Clock,
  Bell,
  BookOpen,
  ShieldAlert,
  GitBranch,
  HelpCircle,
  Server,
  Share2,
  Zap,
  Sparkles,
  Wrench,
  Library,
  Plug,
} from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { cn } from '@/utils/cn'
import { useAppStore } from '@/store/appStore'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import { useAuthStore } from '@/store/authStore'
import { orgsApi } from '@/api/orgs'
import { useOrgTableAccessQuery } from './orgTableAccess'

interface NavItem {
  label: string
  icon: React.ElementType
  to: string
  end?: boolean
  permission?: [string, string] // [resource, action]
}

function NavGroup({ title, items, collapsed }: { title: string; items: NavItem[]; collapsed?: boolean }) {
  if (items.length === 0) return null
  return (
    <div className="mb-4">
      {/* In rail mode the section title collapses to zero height; it returns
          when the rail expands (driven by `collapsed`, which the parent flips
          off on hover). */}
      <p
        className={cn(
          'px-3 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 overflow-hidden whitespace-nowrap transition-all duration-200',
          collapsed ? 'h-0 opacity-0' : 'h-4 mb-1 opacity-100',
        )}
      >
        {title}
      </p>
      {items.map((item) => (
        <NavLink
          key={item.to}
          to={item.to}
          end={item.end}
          title={collapsed ? item.label : undefined}
          className={({ isActive }) =>
            cn(
              'flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors',
              isActive
                ? 'bg-primary/15 text-primary font-medium'
                : 'text-sidebar-foreground hover:bg-sidebar-accent/10 hover:text-foreground',
            )
          }
        >
          <item.icon className="h-4 w-4 shrink-0" />
          {/* Label is clipped by the rail's overflow-hidden and faded out; it
              fades back in when the rail expands. The icon keeps the same
              x-position in both states so nothing jumps. */}
          <span className={cn('truncate transition-opacity duration-200', collapsed && 'opacity-0')}>
            {item.label}
          </span>
        </NavLink>
      ))}
    </div>
  )
}

export function Sidebar() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { sidebarCollapsed, lastOrgId } = useAppStore()
  const { can, isAdmin } = useAppPermissions(appId)
  const { user } = useAuthStore()
  // Hover-to-expand for the collapsed rail. The sidebar is expanded whenever it
  // isn't collapsed, or while the pointer is over the collapsed rail.
  const [hovered, setHovered] = useState(false)
  const expanded = !sidebarCollapsed || hovered

  const activeOrgId = orgId ?? lastOrgId ?? undefined

  const { data: orgRole } = useQuery({
    queryKey: ['my-org-role', activeOrgId],
    queryFn: () => orgsApi.myRole(activeOrgId!),
    enabled: !!activeOrgId,
    staleTime: 30_000,
  })
  const isStrictOrgAdmin = orgRole?.is_admin === true
  const isOrgViewer = orgRole?.role === 'viewer'
  // Tables and the DB Designer are org screens, shown to anyone whose role in
  // some app of the org grants table:view — the access they had in-app.
  const { data: tableAccess } = useOrgTableAccessQuery(activeOrgId)
  const canSeeTables = tableAccess?.can.view === true

  if (!activeOrgId && !user?.is_super_admin) {
    return (
      <aside
        className={cn(
          'shrink-0 border-r border-sidebar-border bg-sidebar flex flex-col transition-[width] duration-200',
          sidebarCollapsed ? 'w-16' : 'w-56',
        )}
      />
    )
  }

  const base = activeOrgId ? `/orgs/${activeOrgId}` : null
  const appBase = appId ? `${base}/apps/${appId}` : null

  const appSections: { title: string; items: NavItem[] }[] = [
    {
      title: 'App',
      items: [{ label: 'Overview', icon: LayoutDashboard, to: `${appBase}`, end: true }],
    },
    {
      title: 'Builder',
      items: [
        { label: 'Data Grids', icon: Grid3x3, to: `${appBase}/data-grids`, permission: ['data_grid', 'view'] },
        { label: 'Forms', icon: FileText, to: `${appBase}/forms`, permission: ['form', 'view'] },
        { label: 'Kanbans', icon: KanbanSquare, to: `${appBase}/kanbans`, permission: ['kanban', 'view'] },
        { label: 'Reports', icon: ScrollText, to: `${appBase}/reports`, permission: ['report', 'view'] },
        { label: 'Charts', icon: BarChart2, to: `${appBase}/charts`, permission: ['chart', 'view'] },
        { label: 'Schedules', icon: CalendarDays, to: `${appBase}/schedules`, permission: ['schedule', 'view'] },
        { label: 'Maps', icon: Map, to: `${appBase}/maps`, permission: ['map', 'view'] },
        { label: 'Timesheets', icon: Clock, to: `${appBase}/timesheets`, permission: ['timesheet', 'view'] },
        { label: 'Pages', icon: LayoutDashboard, to: `${appBase}/pages`, permission: ['dashboard', 'view'] },
        { label: 'Sections', icon: Layers, to: `${appBase}/sections`, permission: ['section', 'view'] },
        { label: 'Rules', icon: ShieldCheck, to: `${appBase}/rules`, permission: ['rule', 'view'] },
        { label: 'Views', icon: Code2, to: `${appBase}/views`, permission: ['view', 'view'] },
        { label: 'Lookups', icon: BookOpen, to: `${appBase}/lookups`, permission: ['lookup', 'view'] },
      ],
    },
    {
      title: 'AI',
      items: [
        { label: 'Agents', icon: Sparkles, to: `${appBase}/agents`, permission: ['agent', 'view'] },
        { label: 'Tools', icon: Wrench, to: `${appBase}/tools`, permission: ['tool', 'view'] },
        { label: 'Knowledge Bases', icon: Library, to: `${appBase}/knowledge-bases`, permission: ['knowledge_base', 'view'] },
        { label: 'MCP Servers', icon: Plug, to: `${appBase}/mcp-servers`, permission: ['tool', 'view'] },
        { label: 'AI Chat', icon: MessageSquare, to: `${appBase}/ai-chat`, permission: ['ai', 'run'] },
      ],
    },
    {
      title: 'Automation',
      items: [
        { label: 'Triggers', icon: Zap, to: `${appBase}/triggers`, permission: ['workflow', 'view'] },
        { label: 'Workflows', icon: Workflow, to: `${appBase}/workflows`, permission: ['workflow', 'view'] },
        { label: 'Workflow Runs', icon: Activity, to: `${appBase}/workflow-runs`, permission: ['workflow', 'view'] },
      ],
    },
  ]

  const visibleAppSections = appBase
    ? appSections
        .map((section) => ({
          title: section.title,
          items: section.items.filter((item) => !item.permission || can(item.permission[0], item.permission[1])),
        }))
        .filter((section) => section.items.length > 0)
    : []

  const managementItems: NavItem[] = appBase && isAdmin
    ? [
        { label: 'Members', icon: Users, to: `${appBase}/members` },
        { label: 'Roles', icon: Shield, to: `${appBase}/roles` },
        { label: 'Publishing', icon: GitBranch, to: `${appBase}/publish` },
        { label: 'Audit Log', icon: Activity, to: `${appBase}/audit` },
        { label: 'Settings', icon: Settings, to: `${appBase}/settings` },
      ]
    : []

  const workspaceItems: NavItem[] = base ? [
    { label: 'Home', icon: Home, to: base, end: true },
    ...(isStrictOrgAdmin ? [
      { label: 'Overview', icon: LayoutDashboard, to: `${base}/overview` },
    ] : []),
    ...(canSeeTables ? [
      { label: 'Tables', icon: Table, to: `${base}/tables` },
      { label: 'DB Designer', icon: Database, to: `${base}/designer` },
    ] : []),
    ...(isStrictOrgAdmin ? [
      // Master data shared with / from other orgs (read-only synced copies).
      { label: 'Shared data', icon: Share2, to: `${base}/shared-data` },
      { label: 'Audit Log', icon: Activity, to: `${base}/audit` },
    ] : []),
    { label: 'Notifications', icon: Bell, to: `${base}/notifications` },
    { label: 'Help', icon: HelpCircle, to: `${base}/help` },
    ...(isStrictOrgAdmin ? [
      { label: 'Runtimes', icon: Server, to: `${base}/runtimes` },
    ] : []),
    ...(isStrictOrgAdmin ? [
      { label: 'Settings', icon: Settings, to: `${base}/settings` },
    ] : []),
  ] : []

  return (
    // The <aside> reserves the rail's width in the layout (w-16 collapsed) so
    // main content doesn't reflow. The inner panel is absolutely positioned and
    // expands to full width on hover, overlaying the content rather than pushing
    // it; on mouse-leave it shrinks back to the icon rail.
    <aside className={cn('relative shrink-0 transition-[width] duration-200', sidebarCollapsed ? 'w-16' : 'w-56')}>
      <div
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        className={cn(
          'absolute inset-y-0 left-0 z-30 flex flex-col overflow-hidden border-r border-sidebar-border bg-sidebar transition-[width] duration-200',
          expanded ? 'w-56' : 'w-16',
          sidebarCollapsed && hovered && 'shadow-2xl',
        )}
      >
        <nav className="flex-1 overflow-y-auto p-2 pt-3">
          <NavGroup
            collapsed={!expanded}
            title="Admin"
            items={user?.is_super_admin ? [{ label: 'Admin Panel', icon: ShieldAlert, to: '/admin' }] : []}
          />
          <NavGroup
            collapsed={!expanded}
            title="Workspace"
            items={workspaceItems}
          />

          {appBase && (
            <>
              {visibleAppSections.map((section) => (
                <NavGroup key={section.title} collapsed={!expanded} title={section.title} items={section.items} />
              ))}
              <NavGroup collapsed={!expanded} title="Management" items={managementItems} />
            </>
          )}
        </nav>
      </div>
    </aside>
  )
}
