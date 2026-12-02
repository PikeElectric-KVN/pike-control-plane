import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { Plus, BarChart2, Trash2, Settings2 } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { viewsApi } from '@/api/views'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import type { Report } from '@/types'

export function ChartsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toDelete, setToDelete] = useState<Report | null>(null)
  const [sourceType, setSourceType] = useState<'table' | 'view'>('table')
  const [tableId, setTableId] = useState('')
  const [viewId, setViewId] = useState('')
  const { register, handleSubmit, reset } = useForm<{ name: string }>()

  const { data: allReports = [] } = useQuery({
    queryKey: ['reports', orgId, appId],
    queryFn: () => reportsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })
  const charts = allReports.filter((r) => r.report_type === 'chart')

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: views = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string }) =>
      reportsApi.create(orgId!, appId!, {
        name: data.name,
        report_type: 'chart',
        table_id: sourceType === 'table' ? tableId : null,
        view_id: sourceType === 'view' ? viewId : undefined,
        config: {
          table_id: sourceType === 'table' ? tableId : '',
          view_id: sourceType === 'view' ? viewId : undefined,
          chart_type: 'bar',
          x_field: '',
          y_field: 'count',
          y_aggregation: 'count',
          max_items: 20,
          sort: 'value_desc',
          show_legend: true,
          // Off by default — see the same default in ChartBuilderPage.
          show_grid: false,
          show_data_labels: false,
          color_palette: 'default',
        },
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      setTableId('')
      setViewId('')
      setSourceType('table')
      navigate(`/orgs/${orgId}/apps/${appId}/charts/${created.id}`)
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => reportsApi.delete(orgId!, appId!, id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setToDelete(null)
    },
  })

  const tableOptions = tables.map((t) => ({ value: t.id, label: t.name }))
  const tableNameFor = (id: string) => tables.find((t) => t.id === id)?.name ?? id
  const viewNameFor = (id: string) => views.find((v) => v.id === id)?.name ?? id

  return (
    <div>
      <PageHeader
        title="Charts"
        description="Build interactive charts from your table data"
        actions={
          <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('chart', 'create')}>
            <Plus className="h-4 w-4" />
            New Chart
          </Button>
        }
      />

      {charts.length === 0 ? (
        <EmptyState
          icon={BarChart2}
          title="No charts yet"
          description="Create bar, line, pie, area, donut, or radar charts from your tables."
          action={{ label: 'Create Chart', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {charts.map((c) => {
            const cfg = c.config as { table_id?: string; view_id?: string; chart_type?: string } | undefined
            return (
              <Card
                key={c.id}
                className="cursor-pointer hover:border-accent/50 transition-colors group/card relative"
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/charts/${c.id}`)}
              >
                <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all">
                  {can('chart', 'edit') && (
                    <button
                      onClick={(e) => { e.stopPropagation(); navigate(`/orgs/${orgId}/apps/${appId}/charts/${c.id}`) }}
                      className="p-1 rounded text-muted-foreground/40 hover:text-accent hover:bg-accent/10 transition-colors"
                      title="Configure"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {can('chart', 'delete') && (
                    <button
                      onClick={(e) => { e.stopPropagation(); setToDelete(c) }}
                      className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                      title="Delete"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                <CardHeader>
                  <div className="flex items-center gap-2">
                    <BarChart2 className="h-4 w-4 text-accent shrink-0" />
                    <CardTitle className="text-sm">{c.name}</CardTitle>
                  </div>
                </CardHeader>
                <CardContent>
                  <p className="text-xs text-muted-foreground">
                    {cfg?.table_id ? tableNameFor(cfg.table_id) : cfg?.view_id ? viewNameFor(cfg.view_id) : 'No source'}
                    {cfg?.chart_type ? ` · ${cfg.chart_type.replace('_', ' ')}` : ' · not configured'}
                  </p>
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}

      {/* Delete confirm */}
      <Modal open={!!toDelete} onClose={() => setToDelete(null)} title="Delete Chart" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Delete <span className="font-semibold text-foreground">{toDelete?.name}</span>? This cannot be undone.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setToDelete(null)}>Cancel</Button>
            <Button variant="destructive" isLoading={deleteMutation.isPending}
              onClick={() => toDelete && deleteMutation.mutate(toDelete.id)}>Delete</Button>
          </div>
        </div>
      </Modal>

      {/* Create modal */}
      <Modal open={showCreate} onClose={() => { setShowCreate(false); reset(); setTableId(''); setViewId(''); setSourceType('table'); setCreateError(null) }} title="New Chart" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Name" placeholder="Sales by Status" required {...register('name')} />
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">Source</label>
            <div className="flex rounded-md border border-border overflow-hidden text-xs">
              {(['table', 'view'] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => { setSourceType(t); setTableId(''); setViewId('') }}
                  className={`flex-1 py-1.5 capitalize transition-colors ${sourceType === t ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted/50'}`}
                >
                  {t}
                </button>
              ))}
            </div>
            {sourceType === 'table' ? (
              <Select value={tableId} onValueChange={setTableId} options={tableOptions} placeholder="Select a table…" />
            ) : (
              <Select value={viewId} onValueChange={setViewId} options={views.map((v) => ({ value: v.id, label: v.name }))} placeholder="Select a view…" />
            )}
          </div>
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); reset(); setTableId(''); setViewId(''); setSourceType('table'); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending} disabled={sourceType === 'table' ? !tableId : !viewId}>Create & Configure</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
