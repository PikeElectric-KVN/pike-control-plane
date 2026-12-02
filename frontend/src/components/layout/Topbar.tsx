import { Menu, LogOut, User as UserIcon, ChevronDown, Building2, Plus, Check, Bell, ChevronRight, LayoutDashboard, Search } from 'lucide-react'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, useRef, useEffect } from 'react'
import { useForm } from 'react-hook-form'
import { useTheme } from 'next-themes'
import { useAuthStore } from '@/store/authStore'
import { useAppStore } from '@/store/appStore'
import { orgsApi } from '@/api/orgs'
import { appsApi } from '@/api/apps'
import { notificationsApi, type Notification } from '@/api/notifications'
import { workflowsApi, type WorkflowApproval } from '@/api/workflows'
import { metaApi, promotionAdminApi } from '@/api/promotions'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { cn } from '@/utils/cn'
// The theme catalogue is shared with the published portal, which applies an
// app-level default from `app.config.portal.theme` — see lib/themes.ts.
import { THEME_OPTIONS } from '@/lib/themes'
import { GlobalSearch } from './GlobalSearch'
import { BrandLogo } from '@/components/layout/BrandLogo'

export { isLightTheme } from '@/lib/themes'

// The catalogue owns the icon as well as the value, so the "Auto" row below
// cannot drift from it the way a separately imported lucide icon can.
const SystemThemeIcon = THEME_OPTIONS.system.icon

function slugify(name: string) {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '')
}


export function Topbar() {
  const { user, logout } = useAuthStore()
  const { toggleSidebar, lastOrgId, setLastOrgId } = useAppStore()
  const navigate = useNavigate()
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const { theme, setTheme } = useTheme()

  // Which environment this is (Dev / QA / UAT / Prod), and — for super admins —
  // how many promotions the upstream is offering it.
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: metaApi.get, staleTime: Infinity })
  const envName = meta?.environment_name
  const { data: promoCount } = useQuery({
    queryKey: ['promotion-inbox-count'],
    queryFn: promotionAdminApi.inboxCount,
    enabled: !!user?.is_super_admin,
    refetchInterval: 120_000,
    staleTime: 60_000,
  })

  // Cmd+K / Ctrl+K to open global search.
  // Skipped when the keystroke originated inside a CodeMirror editor or
  // any contenteditable — those surfaces own Ctrl+K (e.g. inline AI in the
  // tool builder and workflow Python step). Without this guard the shortcut
  // would fire both behaviors at once.
  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (!((e.metaKey || e.ctrlKey) && e.key === 'k' && appId)) return
      const target = e.target as HTMLElement | null
      if (target?.closest?.('.cm-editor') || target?.isContentEditable) return
      e.preventDefault()
      setSearchOpen((v) => !v)
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [appId])

  // Notifications
  const [notifOpen, setNotifOpen] = useState(false)
  const notifRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function handleClickOutside(e: MouseEvent) {
      if (notifRef.current && !notifRef.current.contains(e.target as Node)) {
        setNotifOpen(false)
      }
    }
    if (notifOpen) document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [notifOpen])

  const { data: notifications = [] } = useQuery({
    queryKey: ['notifications'],
    queryFn: () => notificationsApi.list(50),
    refetchInterval: 30_000,
  })

  const unreadCount = notifications.filter((n) => !n.is_read).length

  const markReadMutation = useMutation({
    mutationFn: (id: string) => notificationsApi.markRead(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })

  const markAllReadMutation = useMutation({
    mutationFn: () => notificationsApi.markAllRead(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['notifications'] }),
  })

  const { data: pendingApprovals = [] } = useQuery({
    queryKey: ['my-approvals'],
    queryFn: () => workflowsApi.listMyApprovals('pending'),
    refetchInterval: 30_000,
  })

  const approveMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => workflowsApi.approve(id, note),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['my-approvals'] }),
  })

  const rejectMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => workflowsApi.reject(id, note),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['my-approvals'] }),
  })

  const totalBadgeCount = unreadCount + pendingApprovals.length

  const { data: orgs = [] } = useQuery({
    queryKey: ['orgs'],
    queryFn: () => orgsApi.list(),
  })

  const activeOrgId = orgId ?? lastOrgId
  useEffect(() => { if (orgId) setLastOrgId(orgId) }, [orgId, setLastOrgId])
  const currentOrg = orgs.find((o) => o.id === activeOrgId)

  const { data: directOrg } = useQuery({
    queryKey: ['org', activeOrgId],
    queryFn: () => orgsApi.get(activeOrgId!),
    enabled: !!activeOrgId && !currentOrg,
    staleTime: 60_000,
  })
  const resolvedOrg = currentOrg ?? directOrg


  const { data: currentApp } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { register, handleSubmit, reset, setValue } = useForm<{ name: string; slug: string }>()

  const createMutation = useMutation({
    mutationFn: (data: { name: string; slug: string }) => orgsApi.create(data),
    onSuccess: (org) => {
      qc.invalidateQueries({ queryKey: ['orgs'] })
      setShowCreate(false)
      reset()
      navigate(`/orgs/${org.id}`)
    },
  })

  const handleLogout = () => {
    setLastOrgId(null)
    logout()
    qc.clear()
    navigate('/login')
  }

  return (
    <>
      <header className="h-12 border-b border-border bg-card flex items-center px-4 gap-3 shrink-0">
        <Button variant="ghost" size="icon-sm" onClick={toggleSidebar}>
          <Menu className="h-4 w-4" />
        </Button>

        <button
          onClick={() => navigate(orgId ? `/orgs/${orgId}` : lastOrgId ? `/orgs/${lastOrgId}` : '/home')}
          className="hover:opacity-75 transition-opacity"
        >
          <BrandLogo className="h-7" />
        </button>
        {envName && <EnvironmentBadge name={envName} />}
        {user?.is_super_admin && (promoCount?.count ?? 0) > 0 && (
          <button
            onClick={() => navigate('/admin?tab=promotions')}
            className="rounded-full bg-primary/20 text-primary text-[11px] font-medium px-2 py-0.5 hover:bg-primary/30"
            title="Promotions waiting for your approval"
          >
            {promoCount!.count} to approve
          </button>
        )}

        {/* Org switcher */}
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button className={cn(
              'flex items-center gap-1.5 rounded-md px-2 py-1 text-sm hover:bg-secondary transition-colors',
              'focus:outline-none focus:ring-2 focus:ring-ring',
            )}>
              <Building2 className="h-3.5 w-3.5 text-muted-foreground" />
              <span className="text-sm text-foreground max-w-[160px] truncate">
                {resolvedOrg?.name ?? 'Select org'}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content
              className="z-50 min-w-[200px] rounded-md border border-border bg-popover p-1 shadow-md"
              align="start"
              sideOffset={4}
            >
              <div className="px-2 py-1.5 border-b border-border mb-1">
                <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
                  Organizations
                </p>
              </div>
              {orgs.map((org) => (
                <DropdownMenu.Item
                  key={org.id}
                  className="flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer hover:bg-secondary outline-none"
                  onClick={() => navigate(`/orgs/${org.id}`)}
                >
                  <div className="h-5 w-5 rounded bg-primary/10 flex items-center justify-center shrink-0">
                    <span className="text-[10px] font-bold text-primary uppercase">{org.name[0]}</span>
                  </div>
                  <span className="flex-1 truncate">{org.name}</span>
                  {org.id === orgId && <Check className="h-3.5 w-3.5 text-primary shrink-0" />}
                </DropdownMenu.Item>
              ))}
              {user?.is_super_admin && (
                <>
                  <DropdownMenu.Separator className="my-1 h-px bg-border" />
                  <DropdownMenu.Item
                    className="flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer hover:bg-secondary outline-none text-primary"
                    onClick={() => setShowCreate(true)}
                  >
                    <Plus className="h-3.5 w-3.5" />
                    New Organization
                  </DropdownMenu.Item>
                </>
              )}
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>

        {/* App breadcrumb */}
        {currentApp && (() => {
          const AppIcon = (currentApp.icon && PAGE_ICON_MAP[currentApp.icon]) ? PAGE_ICON_MAP[currentApp.icon] : LayoutDashboard
          return (
            <div className="flex items-center gap-1 text-muted-foreground">
              <ChevronRight className="h-3.5 w-3.5" />
              <button
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}`)}
                className="flex items-center gap-1.5 rounded-md px-2 py-1 text-sm text-foreground hover:bg-secondary transition-colors focus:outline-none focus:ring-2 focus:ring-ring"
              >
                <AppIcon
                  className="h-3.5 w-3.5 shrink-0"
                  style={currentApp.icon_color ? { color: currentApp.icon_color } : undefined}
                />
                <span className="max-w-[160px] truncate">{currentApp.name}</span>
              </button>
            </div>
          )
        })()}

        <div className="flex-1" />

        {/* Global search button — only inside an app */}
        {appId && (
          <button
            onClick={() => setSearchOpen(true)}
            className={cn(
              'flex items-center gap-2 rounded-md border border-border bg-background px-3 py-1.5 text-sm text-muted-foreground',
              'hover:bg-surface hover:text-foreground transition-colors focus:outline-none focus:ring-2 focus:ring-ring',
            )}
            title="Search records (⌘K)"
          >
            <Search className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Search records…</span>
            <kbd className="hidden sm:inline-flex items-center gap-0.5 rounded border border-border bg-muted px-1.5 py-0.5 text-[10px] font-mono text-muted-foreground/70">
              {typeof navigator !== 'undefined' && navigator.platform.includes('Mac') ? '⌘' : 'Ctrl'} K
            </kbd>
          </button>
        )}

        {/* Notification bell */}
        <div ref={notifRef} className="relative">
          <button
            onClick={() => setNotifOpen((v) => !v)}
            className={cn(
              'relative p-1.5 rounded-md hover:bg-secondary transition-colors',
              'focus:outline-none focus:ring-2 focus:ring-ring',
            )}
            title="Notifications"
          >
            <Bell className="h-4 w-4 text-muted-foreground" />
            {totalBadgeCount > 0 && (
              <span className="absolute -top-0.5 -right-0.5 h-4 w-4 rounded-full bg-primary text-[9px] font-bold text-primary-foreground flex items-center justify-center">
                {totalBadgeCount > 9 ? '9+' : totalBadgeCount}
              </span>
            )}
          </button>

          {notifOpen && (
            <div className="absolute right-0 top-full mt-1.5 z-50 w-80 rounded-md border border-border bg-popover shadow-md">
              <div className="flex items-center justify-between px-3 py-2 border-b border-border">
                <span className="text-sm font-semibold text-foreground">Notifications</span>
                {unreadCount > 0 && (
                  <button
                    onClick={() => markAllReadMutation.mutate()}
                    className="text-[11px] text-primary hover:underline"
                  >
                    Mark all read
                  </button>
                )}
              </div>

              {/* Pending approvals section */}
              {pendingApprovals.length > 0 && (
                <div className="border-b border-border">
                  <div className="px-3 py-1.5 bg-warning/5">
                    <p className="text-[10px] font-semibold uppercase tracking-widest text-warning/80">
                      Pending Approvals ({pendingApprovals.length})
                    </p>
                  </div>
                  {pendingApprovals.map((a: WorkflowApproval) => (
                    <div key={a.id} className="px-3 py-2.5 border-b border-border/50 last:border-0 bg-warning/5">
                      <p className="text-xs font-medium text-foreground mb-0.5 truncate">
                        Workflow requires approval
                      </p>
                      <p className="text-[10px] text-muted-foreground mb-2">
                        {new Date(a.created_at).toLocaleString(undefined, {
                          month: 'short', day: 'numeric',
                          hour: '2-digit', minute: '2-digit',
                        })}
                      </p>
                      <div className="flex gap-1.5">
                        <button
                          onClick={() => approveMutation.mutate({ id: a.id })}
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          className="flex-1 text-[11px] font-medium rounded px-2 py-1 bg-success/20 text-success hover:bg-success/30 transition-colors disabled:opacity-50"
                        >
                          Approve
                        </button>
                        <button
                          onClick={() => rejectMutation.mutate({ id: a.id })}
                          disabled={approveMutation.isPending || rejectMutation.isPending}
                          className="flex-1 text-[11px] font-medium rounded px-2 py-1 bg-destructive/20 text-destructive hover:bg-destructive/30 transition-colors disabled:opacity-50"
                        >
                          Reject
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              <div className="max-h-64 overflow-y-auto">
                {notifications.length === 0 ? (
                  <p className="px-3 py-6 text-center text-sm text-muted-foreground">No notifications</p>
                ) : (
                  notifications.map((n: Notification) => (
                    <button
                      key={n.id}
                      onClick={() => {
                        if (!n.is_read) markReadMutation.mutate(n.id)
                      }}
                      className={cn(
                        'w-full text-left px-3 py-2.5 border-b border-border last:border-0',
                        'hover:bg-secondary transition-colors',
                        !n.is_read && 'bg-primary/5',
                      )}
                    >
                      <div className="flex items-start gap-2">
                        {!n.is_read && (
                          <span className="mt-1.5 h-1.5 w-1.5 rounded-full bg-primary shrink-0" />
                        )}
                        <div className={cn('flex-1 min-w-0', n.is_read && 'pl-3.5')}>
                          <p className="text-xs font-medium text-foreground truncate">{n.title}</p>
                          <p className="text-xs text-muted-foreground line-clamp-2 mt-0.5">{n.message}</p>
                          <p className="text-[10px] text-muted-foreground/60 mt-1">
                            {new Date(n.created_at).toLocaleString(undefined, {
                              month: 'short', day: 'numeric',
                              hour: '2-digit', minute: '2-digit',
                            })}
                          </p>
                        </div>
                      </div>
                    </button>
                  ))
                )}
              </div>
            </div>
          )}
        </div>

        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <button className={cn(
              'flex items-center gap-2 rounded-md px-2 py-1 text-sm hover:bg-secondary transition-colors',
              'focus:outline-none focus:ring-2 focus:ring-ring',
            )}>
              <div className="h-6 w-6 rounded-full bg-primary/20 flex items-center justify-center">
                <UserIcon className="h-3.5 w-3.5 text-primary" />
              </div>
              <span className="text-sm text-foreground max-w-[160px] truncate">
                {user?.full_name ?? user?.email}
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
            </button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content
              className="z-50 min-w-[200px] rounded-md border border-border bg-popover p-1 shadow-md"
              align="end"
              sideOffset={4}
            >
              <div className="px-2 py-1.5 border-b border-border mb-1">
                <p className="text-xs text-muted-foreground truncate">{user?.email}</p>
              </div>

              {/* Theme picker */}
              <div className="px-2 py-1.5">
                {(['light', 'dark'] as const).map((group) => (
                  <div key={group} className="mb-2">
                    <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-1">
                      {group === 'light' ? 'Light' : 'Dark'}
                    </p>
                    <div className="grid grid-cols-3 gap-1">
                      {THEME_OPTIONS[group].map(({ value, label, icon: Icon, color }) => (
                        <button
                          key={value}
                          onClick={() => setTheme(value)}
                          className={cn(
                            'flex flex-col items-center gap-1 rounded-md px-1 py-1.5 text-[10px] transition-colors',
                            theme === value
                              ? 'bg-primary/15 text-primary'
                              : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                          )}
                          title={label}
                        >
                          <div className="relative">
                            <Icon className="h-3.5 w-3.5" />
                            <span
                              className="absolute -bottom-0.5 -right-1 h-1.5 w-1.5 rounded-full border border-background"
                              style={{ backgroundColor: color }}
                            />
                          </div>
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>
                ))}
                <div>
                  <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60 mb-1">Auto</p>
                  <button
                    onClick={() => setTheme(THEME_OPTIONS.system.value)}
                    className={cn(
                      'w-full flex items-center gap-2 rounded-md px-2 py-1.5 text-[10px] transition-colors',
                      theme === THEME_OPTIONS.system.value
                        ? 'bg-primary/15 text-primary'
                        : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                    )}
                  >
                    <SystemThemeIcon className="h-3.5 w-3.5 shrink-0" />
                    Use system preference
                  </button>
                </div>
              </div>

              <DropdownMenu.Separator className="my-1 h-px bg-border" />
              <DropdownMenu.Item
                className="flex items-center gap-2 rounded px-2 py-1.5 text-sm cursor-pointer hover:bg-secondary outline-none"
                onClick={handleLogout}
              >
                <LogOut className="h-4 w-4 text-muted-foreground" />
                Sign out
              </DropdownMenu.Item>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </header>

      <GlobalSearch open={searchOpen} onClose={() => setSearchOpen(false)} />

      {/* Create org modal */}
      <Modal open={showCreate} onClose={() => { setShowCreate(false); reset() }} title="New Organization" size="sm">
        <form
          onSubmit={handleSubmit((d) => createMutation.mutate(d))}
          className="space-y-4"
        >
          <Input
            label="Organization Name"
            placeholder="Acme Corp"
            required
            {...register('name', {
              onChange: (e) => setValue('slug', slugify(e.target.value)),
            })}
          />
          <Input
            label="Slug"
            placeholder="acme-corp"
            required
            {...register('slug')}
          />
          <p className="text-xs text-muted-foreground -mt-2">
            Used in URLs — lowercase letters, numbers, and hyphens only.
          </p>
          {createMutation.isError && (
            <p className="text-xs text-destructive">
              {(createMutation.error as Error)?.message ?? 'Failed to create organization'}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); reset() }}>
              Cancel
            </Button>
            <Button type="submit" isLoading={createMutation.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Modal>
    </>
  )
}


/** Coloured so nobody mistakes Prod for Dev. Unknown names get neutral. */
function EnvironmentBadge({ name }: { name: string }) {
  const n = name.trim().toLowerCase()
  const tone = n.startsWith('prod') ? 'bg-destructive/20 text-destructive'
    : n.startsWith('uat') || n.startsWith('stag') ? 'bg-warning/20 text-warning'
    : n.startsWith('qa') || n.startsWith('test') ? 'bg-info/20 text-info'
    : n.startsWith('dev') || n.startsWith('local') ? 'bg-success/20 text-success'
    : 'bg-secondary text-secondary-foreground'
  return (
    <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider', tone)} title={`Environment: ${name}`}>
      {name}
    </span>
  )
}
