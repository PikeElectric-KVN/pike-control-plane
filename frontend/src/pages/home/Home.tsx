import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, LayoutDashboard, Trash2, AlertTriangle, Upload, Download, Search, LayoutGrid, List, X } from 'lucide-react'
import { PAGE_ICON_MAP } from '@/pages/dashboards/DashboardBuilderPage'
import { useState, useRef, useMemo } from 'react'
import { useForm } from 'react-hook-form'
import { appsApi } from '@/api/apps'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { formatRelative } from '@/utils/formatters'
import type { App } from '@/types'
import { ImportAppModal } from './ImportAppModal'
import { ExportAppModal } from './ExportAppModal'

export function Home() {
  const { orgId } = useParams<{ orgId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [appToDelete, setAppToDelete] = useState<App | null>(null)
  const [appToExport, setAppToExport] = useState<App | null>(null)
  // Grid vs list layout for the apps list, remembered across visits.
  const [view, setView] = useState<'grid' | 'list'>(
    () => (localStorage.getItem('pike_apps_view') === 'list' ? 'list' : 'grid'),
  )
  const setViewPersist = (v: 'grid' | 'list') => { setView(v); localStorage.setItem('pike_apps_view', v) }
  const [appSearch, setAppSearch] = useState('')

  const { data: apps = [], isLoading } = useQuery({
    queryKey: ['apps', orgId],
    queryFn: () => appsApi.list(orgId!),
    enabled: !!orgId,
  })

  const filteredApps = useMemo(() => {
    const q = appSearch.trim().toLowerCase()
    if (!q) return apps
    return apps.filter(
      (a) => a.name.toLowerCase().includes(q) || (a.description ?? '').toLowerCase().includes(q),
    )
  }, [apps, appSearch])

  const appIconFor = (app: App) =>
    (app.icon && PAGE_ICON_MAP[app.icon]) ? PAGE_ICON_MAP[app.icon] : LayoutDashboard

  const { data: myRole } = useQuery({
    queryKey: ['my-org-role', orgId],
    queryFn: () => orgsApi.myRole(orgId!),
    enabled: !!orgId,
    staleTime: 30_000,
  })

  const { data: org } = useQuery({
    queryKey: ['org', orgId],
    queryFn: () => orgsApi.get(orgId!),
    enabled: !!orgId,
  })

  const roleRank: Record<string, number> = { member: 0, admin: 1, owner: 2 }
  const userRank = roleRank[myRole?.role ?? ''] ?? -1
  const requiredRank = roleRank[org?.app_creation_role ?? 'admin'] ?? 1
  const canCreateApp = userRank >= requiredRank

  const [pendingImportFile, setPendingImportFile] = useState<File | null>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [createFieldErrors, setCreateFieldErrors] = useState<{ name?: string }>({})
  const [createFormError, setCreateFormError] = useState<string | null>(null)
  // No schema field: an app doesn't own a Postgres schema — its tables go in
  // the org's shared schema, which the backend provisions with the org.
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      appsApi.create(orgId!, {
        name: data.name,
        description: data.description || undefined,
      }),
    onSuccess: (app) => {
      qc.invalidateQueries({ queryKey: ['apps', orgId] })
      setShowCreate(false)
      setCreateFieldErrors({})
      setCreateFormError(null)
      reset()
      navigate(`/orgs/${orgId}/apps/${app.id}`)
    },
    onError: (err: unknown) => {
      // PikeException → { error: { code, message } }; HTTPException → { detail }
      const e = err as { response?: { data?: { error?: { code?: string; message?: string }; detail?: string } } }
      const code = e?.response?.data?.error?.code
      const message = e?.response?.data?.error?.message ?? e?.response?.data?.detail ?? 'Create failed.'
      const next: { name?: string } = {}
      if (code === 'APP_NAME_DUPLICATE' || code === 'APP_NAME_REQUIRED') {
        next.name = message
      } else {
        setCreateFormError(message)
      }
      setCreateFieldErrors(next)
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (appId: string) => appsApi.delete(orgId!, appId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['apps', orgId] })
      setAppToDelete(null)
    },
  })

  const handleImportSuccess = (app: App) => {
    qc.invalidateQueries({ queryKey: ['apps', orgId] })
    setPendingImportFile(null)
    navigate(`/orgs/${orgId}/apps/${app.id}`)
  }

  if (isLoading) return null

  return (
    <div>
      <input
        ref={fileInputRef}
        type="file"
        accept=".zip,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) setPendingImportFile(file)
          // Reset so the same file can be re-selected after closing the modal
          e.target.value = ''
        }}
      />
      <PageHeader
        title="Apps"
        description="Build and manage your applications"
        actions={
          canCreateApp && (
            <div className="flex items-center gap-2">
              <Button variant="outline" onClick={() => fileInputRef.current?.click()}>
                <Upload className="h-4 w-4" />
                Import App
              </Button>
              <Button onClick={() => setShowCreate(true)}>
                <Plus className="h-4 w-4" />
                New App
              </Button>
            </div>
          )
        }
      />

      {apps.length === 0 ? (
        <EmptyState
          icon={LayoutDashboard}
          title="No apps yet"
          description="Create your first app to get started building with KBase."
          action={canCreateApp ? { label: 'Create App', onClick: () => setShowCreate(true) } : undefined}
        />
      ) : (
        <>
          {/* Toolbar: search + grid/list toggle */}
          <div className="flex items-center gap-2 mb-4">
            <div className="relative flex-1 max-w-sm">
              <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
              <input
                type="text"
                value={appSearch}
                onChange={(e) => setAppSearch(e.target.value)}
                placeholder="Search apps…"
                className="w-full pl-9 pr-8 h-9 text-sm rounded-md border border-input bg-surface text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              />
              {appSearch && (
                <button
                  onClick={() => setAppSearch('')}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                  title="Clear"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
            <div className="ml-auto flex items-center rounded-md border border-border overflow-hidden">
              <button
                onClick={() => setViewPersist('grid')}
                title="Grid view"
                className={`flex items-center justify-center h-9 w-9 transition-colors ${view === 'grid' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'}`}
              >
                <LayoutGrid className="h-4 w-4" />
              </button>
              <button
                onClick={() => setViewPersist('list')}
                title="List view"
                className={`flex items-center justify-center h-9 w-9 border-l border-border transition-colors ${view === 'list' ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'}`}
              >
                <List className="h-4 w-4" />
              </button>
            </div>
          </div>

          {filteredApps.length === 0 ? (
            <p className="text-sm text-muted-foreground py-10 text-center">
              No apps match “{appSearch}”.
            </p>
          ) : view === 'grid' ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {filteredApps.map((app) => {
                const AppIcon = appIconFor(app)
                return (
                  <Card
                    key={app.id}
                    className="cursor-pointer hover:border-primary/50 transition-colors group"
                    onClick={() => navigate(`/orgs/${orgId}/apps/${app.id}`)}
                  >
                    <CardHeader>
                      <div className="flex items-start justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <div className="h-7 w-7 rounded-md bg-muted/50 flex items-center justify-center shrink-0">
                            <AppIcon className="h-4 w-4" style={app.icon_color ? { color: app.icon_color } : { color: 'hsl(var(--muted-foreground))' }} />
                          </div>
                          <CardTitle className="text-sm truncate">{app.name}</CardTitle>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <Badge variant={app.status === 'published' ? 'success' : 'secondary'}>{app.status}</Badge>
                          <Button variant="ghost" size="icon-sm" className="opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground hover:text-foreground" onClick={(e) => { e.stopPropagation(); setAppToExport(app) }} title="Export app">
                            <Download className="h-3.5 w-3.5" />
                          </Button>
                          <Button variant="ghost" size="icon-sm" className="opacity-0 group-hover:opacity-100 transition-opacity text-destructive hover:text-destructive hover:bg-destructive/10" onClick={(e) => { e.stopPropagation(); setAppToDelete(app) }} title="Delete app">
                            <Trash2 className="h-3.5 w-3.5" />
                          </Button>
                        </div>
                      </div>
                      {app.description && (<CardDescription className="truncate-2">{app.description}</CardDescription>)}
                    </CardHeader>
                    <CardContent>
                      <p className="text-xs text-muted-foreground">Updated {formatRelative(app.updated_at)}</p>
                    </CardContent>
                  </Card>
                )
              })}
            </div>
          ) : (
            <div className="rounded-lg border border-border divide-y divide-border overflow-hidden">
              {filteredApps.map((app) => {
                const AppIcon = appIconFor(app)
                return (
                  <div
                    key={app.id}
                    onClick={() => navigate(`/orgs/${orgId}/apps/${app.id}`)}
                    className="group flex items-center gap-3 px-4 py-2.5 bg-surface hover:bg-muted/40 cursor-pointer transition-colors"
                  >
                    <div className="h-7 w-7 rounded-md bg-muted/50 flex items-center justify-center shrink-0">
                      <AppIcon className="h-4 w-4" style={app.icon_color ? { color: app.icon_color } : { color: 'hsl(var(--muted-foreground))' }} />
                    </div>
                    <div className="min-w-0 flex-1">
                      <p className="text-sm font-medium text-foreground truncate">{app.name}</p>
                      {app.description && (<p className="text-xs text-muted-foreground truncate">{app.description}</p>)}
                    </div>
                    <p className="text-xs text-muted-foreground shrink-0 hidden sm:block">Updated {formatRelative(app.updated_at)}</p>
                    <Badge variant={app.status === 'published' ? 'success' : 'secondary'}>{app.status}</Badge>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button variant="ghost" size="icon-sm" className="opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground hover:text-foreground" onClick={(e) => { e.stopPropagation(); setAppToExport(app) }} title="Export app">
                        <Download className="h-3.5 w-3.5" />
                      </Button>
                      <Button variant="ghost" size="icon-sm" className="opacity-0 group-hover:opacity-100 transition-opacity text-destructive hover:text-destructive hover:bg-destructive/10" onClick={(e) => { e.stopPropagation(); setAppToDelete(app) }} title="Delete app">
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </>
      )}

      {/* Create modal */}
      <Modal
        open={showCreate}
        onClose={() => { setShowCreate(false); setCreateFieldErrors({}); setCreateFormError(null) }}
        title="Create App"
        size="sm"
      >
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input
            label="App Name"
            placeholder="My App"
            required
            error={createFieldErrors.name}
            {...register('name')}
          />
          <Textarea label="Description" placeholder="What does this app do?" {...register('description')} />
          {createFormError && (
            <p className="text-sm text-destructive">{createFormError}</p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="outline"
              type="button"
              onClick={() => { setShowCreate(false); setCreateFieldErrors({}); setCreateFormError(null) }}
            >
              Cancel
            </Button>
            <Button type="submit" isLoading={createMutation.isPending}>
              Create
            </Button>
          </div>
        </form>
      </Modal>

      {/* Import modal — opens after the user picks a file from the hidden
          input. Lets them edit app name + schema name before posting. */}
      <ImportAppModal
        orgId={orgId!}
        file={pendingImportFile}
        onClose={() => setPendingImportFile(null)}
        onSuccess={handleImportSuccess}
      />

      {/* Export modal — previews what the bundle will contain, then downloads. */}
      <ExportAppModal
        app={appToExport}
        onClose={() => setAppToExport(null)}
      />

      {/* Delete confirmation modal */}
      <Modal
        open={!!appToDelete}
        onClose={() => setAppToDelete(null)}
        title="Delete App"
        size="sm"
      >
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{appToDelete?.name}</strong> and everything inside it —
              all tables and their data, fields, forms, reports, dashboards, workflows, members,
              and version history. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setAppToDelete(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => appToDelete && deleteMutation.mutate(appToDelete.id)}
              isLoading={deleteMutation.isPending}
            >
              Yes, delete everything
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
