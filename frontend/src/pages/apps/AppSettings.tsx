import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { useEffect, useState } from 'react'
import { Trash2, AlertTriangle, Plus, X, Filter, GripVertical, WifiOff } from 'lucide-react'
import { appsApi } from '@/api/apps'
import { orgsApi } from '@/api/orgs'
import { tablesApi } from '@/api/tables'
import { dashboardsApi } from '@/api/reports'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { PageHeader } from '@/components/ui/page-header'
import { IntegrationsCard } from '@/components/integrations/IntegrationsCard'
import { PortalSettingsCard } from '@/components/published/PortalSettingsCard'
import { BasemapCard } from '@/components/maps/BasemapCard'
import { SecretsCard } from '@/components/secrets/SecretsCard'
import { PAGE_ICON_MAP, ICON_COLORS } from '@/pages/dashboards/DashboardBuilderPage'
import { LayoutDashboard } from 'lucide-react'
import { cn } from '@/utils/cn'
import type { FilterChainEntry } from '@/types'
import type { Dashboard } from '@/types/report'
import {
  DndContext,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext,
  arrayMove,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'

// ── FilterChainRow ────────────────────────────────────────────────────────────

interface FilterChainRowProps {
  idx: number
  entry: FilterChainEntry
  tables: { id: string; name: string; fields?: { name: string; field_type: string }[] }[]
  orgId: string
  appId: string
  isFirst: boolean
  onChange: (patch: Partial<FilterChainEntry>) => void
  onRemove: () => void
}

function FilterChainRow({ idx, entry, tables, orgId, isFirst, onChange, onRemove }: FilterChainRowProps) {
  const { data: tableInfo } = useQuery({
    queryKey: ['table', entry.table_id],
    queryFn: () => tablesApi.get(orgId, entry.table_id),
    enabled: !!entry.table_id,
    staleTime: 60_000,
  })
  const relationFields = (tableInfo?.fields ?? []).filter((f) => f.field_type === 'relation')

  return (
    <div className="flex items-start gap-2 p-2 rounded-md border border-border bg-surface/50">
      <GripVertical className="h-4 w-4 text-muted-foreground/40 mt-2 shrink-0" />
      <div className="flex-1 grid grid-cols-3 gap-2">
        {/* Label */}
        <input
          value={entry.label}
          onChange={(e) => onChange({ label: e.target.value })}
          placeholder={`Level ${idx + 1} label`}
          className="text-xs bg-transparent border border-border rounded px-2 py-1.5 outline-none focus:ring-1 focus:ring-primary text-foreground placeholder:text-muted-foreground/40"
        />
        {/* Table picker */}
        <select
          value={entry.table_id}
          onChange={(e) => onChange({ table_id: e.target.value, fk_to_parent: null })}
          className="text-xs bg-surface border border-border rounded px-2 py-1.5 outline-none focus:ring-1 focus:ring-primary text-foreground"
        >
          <option value="">Select table…</option>
          {tables.map((t) => (
            <option key={t.id} value={t.id}>{t.name}</option>
          ))}
        </select>
        {/* FK field picker (hidden for first level) */}
        {!isFirst ? (
          <select
            value={entry.fk_to_parent ?? ''}
            onChange={(e) => onChange({ fk_to_parent: e.target.value || null })}
            disabled={!entry.table_id}
            className="text-xs bg-surface border border-border rounded px-2 py-1.5 outline-none focus:ring-1 focus:ring-primary text-foreground disabled:opacity-40"
          >
            <option value="">FK to parent…</option>
            {relationFields.map((f) => (
              <option key={f.name} value={f.name}>{f.name}</option>
            ))}
          </select>
        ) : (
          <div className="text-[10px] text-muted-foreground/50 flex items-center px-1">
            (top level)
          </div>
        )}
      </div>
      <button
        type="button"
        onClick={onRemove}
        className="p-1 text-muted-foreground/50 hover:text-destructive mt-1 shrink-0"
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  )
}

// ── SortablePageRow ───────────────────────────────────────────────────────────

function SortablePageRow({ page }: { page: Dashboard }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: page.id })
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={cn(
        'flex items-center gap-2.5 px-3 py-2 rounded-md border border-border bg-card',
        isDragging && 'opacity-50 shadow-lg z-50',
      )}
    >
      <button
        type="button"
        {...attributes}
        {...listeners}
        className="cursor-grab active:cursor-grabbing text-muted-foreground/40 hover:text-muted-foreground shrink-0"
      >
        <GripVertical className="h-4 w-4" />
      </button>
      <span className="text-sm text-foreground truncate">{page.name}</span>
    </div>
  )
}

// ── AppSettings ───────────────────────────────────────────────────────────────

export function AppSettings() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()
  const navigate = useNavigate()
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [deleteConfirmName, setDeleteConfirmName] = useState('')
  const [selectedIcon, setSelectedIcon] = useState<string | null>(null)
  const [selectedIconColor, setSelectedIconColor] = useState<string | null>(null)
  const [filterChain, setFilterChain] = useState<FilterChainEntry[]>([])

  const { data: app } = useQuery({
    queryKey: ['app', orgId, appId],
    queryFn: () => appsApi.get(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // For the read-only "Organization Schema" row below — the schema belongs to
  // the org, not the app.
  const { data: org } = useQuery({
    queryKey: ['org', orgId],
    queryFn: () => orgsApi.get(orgId!),
    enabled: !!orgId,
  })

  const { register, handleSubmit, reset, formState: { isDirty } } = useForm<{ name: string; description: string }>()

  useEffect(() => {
    if (app) {
      reset({ name: app.name, description: app.description ?? '' })
      setSelectedIcon(app.icon ?? null)
      setSelectedIconColor(app.icon_color ?? null)
      setFilterChain(app.config?.filter_chain ?? [])
    }
  }, [app, reset])

  // Every table in the org — this app can reference all of them.
  const { data: orgTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  const appTables = orgTables.map((t) => ({ id: t.id, name: t.name }))

  const [filterChainSaved, setFilterChainSaved] = useState(false)
  const [pageOrder, setPageOrder] = useState<Dashboard[]>([])

  const { data: dashboards = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  useEffect(() => {
    if (dashboards.length > 0) setPageOrder(dashboards)
  }, [dashboards])

  const reorderMutation = useMutation({
    mutationFn: (orderedIds: string[]) => dashboardsApi.reorder(orgId!, appId!, orderedIds),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['dashboards', orgId, appId] }),
  })

  const pageSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }))

  function handlePageDragEnd(event: DragEndEvent) {
    const { active, over } = event
    if (!over || active.id === over.id) return
    const oldIdx = pageOrder.findIndex((p) => p.id === active.id)
    const newIdx = pageOrder.findIndex((p) => p.id === over.id)
    const reordered = arrayMove(pageOrder, oldIdx, newIdx)
    setPageOrder(reordered)
    reorderMutation.mutate(reordered.map((p) => p.id))
  }

  const filterChainMutation = useMutation({
    mutationFn: (chain: FilterChainEntry[]) =>
      appsApi.update(orgId!, appId!, { config: { ...(app?.config ?? {}), filter_chain: chain } as Record<string, unknown> }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['app', orgId, appId] })
      setFilterChainSaved(true)
      setTimeout(() => setFilterChainSaved(false), 2000)
    },
    onError: (err) => {
      console.error('Failed to save filter chain:', err)
    },
  })

  const saveFilterChain = (chain: FilterChainEntry[]) => {
    filterChainMutation.mutate(chain)
  }

  const addFilterLevel = () => {
    const newEntry: FilterChainEntry = { table_id: '', label: '', fk_to_parent: null }
    setFilterChain((prev) => [...prev, newEntry])
  }

  const removeFilterLevel = (idx: number) => {
    const updated = filterChain.filter((_, i) => i !== idx)
    setFilterChain(updated)
    const valid = updated.filter((e) => e.table_id && e.label.trim())
    filterChainMutation.mutate(valid)
  }

  const updateFilterLevel = (idx: number, patch: Partial<FilterChainEntry>) => {
    setFilterChain((prev) => prev.map((e, i) => i === idx ? { ...e, ...patch } : e))
  }

  const filterChainIncomplete = filterChain.some((e) => !e.table_id || !e.label.trim())

  const updateMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      appsApi.update(orgId!, appId!, { ...data, icon: selectedIcon ?? undefined, icon_color: selectedIconColor ?? undefined }),
    onSuccess: (_, variables) => {
      reset(variables)
      qc.invalidateQueries({ queryKey: ['app', orgId, appId] })
    },
  })

  const offlineEnabled = !!app?.config?.offline_enabled
  const offlineMutation = useMutation({
    mutationFn: (enabled: boolean) =>
      appsApi.update(orgId!, appId!, {
        config: { ...(app?.config ?? {}), offline_enabled: enabled } as Record<string, unknown>,
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['app', orgId, appId] }),
  })

  const saveIcon = (icon: string, color?: string) => {
    setSelectedIcon(icon)
    const colorToSave = color !== undefined ? color : (selectedIconColor ?? undefined)
    appsApi.update(orgId!, appId!, { icon, icon_color: colorToSave })
      .then(() => qc.invalidateQueries({ queryKey: ['app', orgId, appId] }))
  }

  const saveIconColor = (icon_color: string) => {
    setSelectedIconColor(icon_color)
    appsApi.update(orgId!, appId!, { icon_color, ...(selectedIcon ? { icon: selectedIcon } : {}) })
      .then(() => qc.invalidateQueries({ queryKey: ['app', orgId, appId] }))
  }

  const deleteMutation = useMutation({
    mutationFn: () => appsApi.delete(orgId!, appId!),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['apps', orgId] })
      navigate(`/orgs/${orgId}`)
    },
  })

  const CurrentIcon = (selectedIcon && PAGE_ICON_MAP[selectedIcon]) ? PAGE_ICON_MAP[selectedIcon] : LayoutDashboard
  const iconStyle = selectedIconColor ? { color: selectedIconColor } : undefined

  return (
    <div>
      <PageHeader title="App Settings" />

      <div className="max-w-lg space-y-6">
        {/* General */}
        <Card>
          <CardHeader><CardTitle className="text-sm">General</CardTitle></CardHeader>
          <CardContent>
            <form onSubmit={handleSubmit((d) => updateMutation.mutate(d))} className="space-y-4">
              <Input label="App Name" {...register('name')} />
              <Textarea label="Description" {...register('description')} />
              <Button type="submit" size="sm" isLoading={updateMutation.isPending} disabled={!isDirty}>
                Save Changes
              </Button>
            </form>
            {/* Read-only schema name. Belongs to the organization and is frozen
                at org create — moving tables to a new schema would require
                physical-table rewrites, so this isn't editable from the UI.
                Useful for SQL views and cross-environment promotions. */}
            <div className="mt-4 pt-4 border-t border-border">
              <p className="text-xs font-medium text-muted-foreground mb-1">Organization Schema</p>
              <p className="text-xs font-mono text-foreground break-all">
                {org?.db_schema ?? <span className="text-muted-foreground/60 italic font-sans">— (not provisioned yet)</span>}
              </p>
              <p className="text-[10px] text-muted-foreground mt-1">
                Physical tables for every app in this organization live in this schema. Set when the organization is created and cannot be changed.
              </p>
            </div>
          </CardContent>
        </Card>

        {/* App Icon */}
        <Card>
          <CardHeader><CardTitle className="text-sm">App Icon</CardTitle></CardHeader>
          <CardContent>
            <p className="text-xs text-muted-foreground mb-3">
              Choose an icon shown in the published app sidebar.
            </p>
            {/* Current selection preview */}
            <div className="flex items-center gap-3 mb-4">
              <div className="h-10 w-10 rounded-lg bg-accent/10 flex items-center justify-center">
                <CurrentIcon className="h-5 w-5" style={iconStyle ?? { color: 'hsl(var(--accent))' }} />
              </div>
              <div className="flex-1 min-w-0">
                <span className="text-sm text-foreground font-medium">{selectedIcon ?? 'Default'}</span>
                {selectedIconColor && (
                  <span className="ml-2 text-xs text-muted-foreground">
                    {ICON_COLORS.find((c) => c.value === selectedIconColor)?.name ?? selectedIconColor}
                  </span>
                )}
              </div>
              {(selectedIcon || selectedIconColor) && (
                <button
                  onClick={() => { setSelectedIcon(null); setSelectedIconColor(null); appsApi.update(orgId!, appId!, { icon: 'LayoutDashboard', icon_color: undefined }) }}
                  className="text-xs text-muted-foreground hover:text-foreground underline"
                >
                  Reset
                </button>
              )}
            </div>
            {/* Color swatches */}
            <p className="text-xs text-muted-foreground mb-2">Icon Color</p>
            <div className="flex items-center gap-1.5 mb-4">
              {ICON_COLORS.map(({ name, value: cval }) => (
                <button
                  key={name}
                  title={name}
                  onClick={() => saveIconColor(cval)}
                  className={cn(
                    'h-6 w-6 rounded-full border-2 transition-transform hover:scale-110',
                    selectedIconColor === cval ? 'border-foreground scale-110' : 'border-transparent',
                  )}
                  style={{ backgroundColor: cval }}
                />
              ))}
            </div>
            {/* Icon grid */}
            <p className="text-xs text-muted-foreground mb-2">Icon</p>
            <div className="grid grid-cols-8 gap-1.5">
              {Object.entries(PAGE_ICON_MAP).map(([name, Icon]) => (
                <button
                  key={name}
                  title={name}
                  onClick={() => saveIcon(name)}
                  className={cn(
                    'h-9 w-9 rounded-lg flex items-center justify-center transition-colors',
                    selectedIcon === name
                      ? 'bg-accent/10 ring-1 ring-accent/40'
                      : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground',
                  )}
                  style={selectedIcon === name ? iconStyle : undefined}
                >
                  <Icon className="h-4 w-4" />
                </button>
              ))}
            </div>
          </CardContent>
        </Card>

        {/* Page Order */}
        {pageOrder.length > 1 && (
          <Card>
            <CardHeader>
              <CardTitle className="text-sm flex items-center gap-2">
                <LayoutDashboard className="h-4 w-4 text-muted-foreground" />
                Page Order
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-xs text-muted-foreground mb-3">
                Drag to set the order pages appear in the published app sidebar.
              </p>
              <DndContext sensors={pageSensors} collisionDetection={closestCenter} onDragEnd={handlePageDragEnd}>
                <SortableContext items={pageOrder.map((p) => p.id)} strategy={verticalListSortingStrategy}>
                  <div className="space-y-1.5">
                    {pageOrder.map((page) => (
                      <SortablePageRow key={page.id} page={page} />
                    ))}
                  </div>
                </SortableContext>
              </DndContext>
            </CardContent>
          </Card>
        )}

        {/* Global Context Filters */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <Filter className="h-4 w-4 text-muted-foreground" />
              Global Context Filters
            </CardTitle>
          </CardHeader>
          <CardContent>
            <p className="text-xs text-muted-foreground mb-4">
              Define a hierarchy (e.g., Program → Project → Release) that appears as a persistent
              filter bar in the published portal sidebar. All widgets automatically scope to the
              selected context.
            </p>

            <div className="space-y-2 mb-3">
              {filterChain.map((entry, idx) => (
                <FilterChainRow
                  key={idx}
                  idx={idx}
                  entry={entry}
                  tables={appTables}
                  orgId={orgId!}
                  appId={appId!}
                  isFirst={idx === 0}
                  onChange={(patch) => updateFilterLevel(idx, patch)}
                  onRemove={() => removeFilterLevel(idx)}
                />
              ))}
            </div>

            {filterChainIncomplete && (
              <p className="text-[11px] text-amber-500 mb-2">
                Complete all entries (label + table) before saving.
              </p>
            )}
            {filterChainMutation.isError && (
              <p className="text-[11px] text-destructive mb-2">
                Save failed — check your connection and try again.
              </p>
            )}
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={addFilterLevel}
                className="gap-1.5"
              >
                <Plus className="h-3.5 w-3.5" />
                Add level
              </Button>
              <Button
                type="button"
                size="sm"
                onClick={() => saveFilterChain(filterChain.filter((e) => e.table_id && e.label.trim()))}
                disabled={filterChain.length === 0 || filterChainIncomplete || filterChainMutation.isPending}
                isLoading={filterChainMutation.isPending}
                className="gap-1.5"
              >
                {filterChainSaved ? 'Saved!' : 'Save filter chain'}
              </Button>
            </div>
          </CardContent>
        </Card>

        {/* Offline availability */}
        <Card>
          <CardHeader>
            <CardTitle className="text-sm flex items-center gap-2">
              <WifiOff className="h-4 w-4 text-muted-foreground" />
              Offline Access
            </CardTitle>
          </CardHeader>
          <CardContent>
            <label className="flex items-start justify-between gap-4 cursor-pointer">
              <div className="min-w-0">
                <p className="text-sm font-medium text-foreground">Make this app available offline</p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  When enabled, this app's data and pages are cached for offline use across the
                  published portal — not just while it's open. All offline-enabled apps the user can
                  access are kept in sync in the background. Off by default.
                </p>
              </div>
              <input
                type="checkbox"
                checked={offlineEnabled}
                onChange={(e) => offlineMutation.mutate(e.target.checked)}
                disabled={offlineMutation.isPending}
                className="h-4 w-4 rounded accent-primary mt-0.5 shrink-0"
              />
            </label>
          </CardContent>
        </Card>

        {/* Published portal chrome (nav mode, home page, shell page) */}
        {orgId && appId && <PortalSettingsCard orgId={orgId} appId={appId} />}

        {/* Integrations (per-app SendGrid + Anthropic keys) */}
        {appId && <IntegrationsCard scope="app" scopeId={appId} />}

        {/* Secrets (named encrypted values for tools + workflows) */}
        {appId && <SecretsCard appId={appId} />}

        {/* Basemap (tile provider + key for every map in the app) */}
        {appId && <BasemapCard appId={appId} />}

        {/* Danger Zone */}
        <Card className="border-destructive/40">
          <CardHeader>
            <CardTitle className="text-sm text-destructive flex items-center gap-2">
              <AlertTriangle className="h-4 w-4" />
              Danger Zone
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium text-foreground">Delete this app</p>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Permanently deletes the app and all its tables, fields, forms, reports,
                  workflows, and members. This cannot be undone.
                </p>
              </div>
              <Button
                variant="destructive"
                size="sm"
                className="shrink-0"
                onClick={() => setShowDeleteConfirm(true)}
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete App
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Confirmation modal */}
      <Modal
        open={showDeleteConfirm}
        onClose={() => { setShowDeleteConfirm(false); setDeleteConfirmName('') }}
        title="Delete App"
        size="sm"
      >
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{app?.name}</strong> and everything inside it:
              all tables and their data, fields, forms, reports, dashboards, workflows, members,
              and version history. This action <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="space-y-1.5">
            <p className="text-xs text-muted-foreground">
              Type <strong className="text-foreground">{app?.name}</strong> to confirm:
            </p>
            <Input
              value={deleteConfirmName}
              onChange={(e) => setDeleteConfirmName(e.target.value)}
              placeholder={app?.name ?? ''}
              autoFocus
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => { setShowDeleteConfirm(false); setDeleteConfirmName('') }}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              onClick={() => deleteMutation.mutate()}
              isLoading={deleteMutation.isPending}
              disabled={deleteConfirmName !== app?.name}
            >
              Yes, delete everything
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
