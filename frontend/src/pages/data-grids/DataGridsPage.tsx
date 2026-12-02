import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import { Plus, Grid3x3, Trash2, ExternalLink } from 'lucide-react'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { dataGridsApi, type DataGrid } from '@/api/dataGrids'
import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'

export function DataGridsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toDelete, setToDelete] = useState<DataGrid | null>(null)
  const { register, handleSubmit, reset, watch } = useForm<{ name: string; description: string; table_id: string }>()
  const selectedTableId = watch('table_id')

  const { data: grids = [] } = useQuery({
    queryKey: ['data-grids', appId],
    queryFn: () => dataGridsApi.list(appId!),
    enabled: !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const tablesById = Object.fromEntries(tables.map((t) => [t.id, t]))

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string; table_id: string }) =>
      dataGridsApi.create(appId!, {
        name: data.name,
        description: data.description || null,
        table_id: data.table_id,
        save_mode: 'batch',
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['data-grids', appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${created.id}/edit`)
    },
    onError: (err: { response?: { data?: { detail?: string } }; message?: string }) => {
      setCreateError(err?.response?.data?.detail ?? err?.message ?? 'Failed to create data grid.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (gridId: string) => dataGridsApi.delete(gridId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['data-grids', appId] })
      setToDelete(null)
    },
  })

  return (
    <div>
      <PageHeader
        title="Data Grids"
        description="Configurable views of your tables. Pick columns, set per-grid labels and widget types, save filters, and embed grids on Pages."
        actions={
          <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('data_grid', 'create')}>
            <Plus className="h-4 w-4" />
            New Data Grid
          </Button>
        }
      />

      {grids.length === 0 ? (
        <EmptyState
          icon={Grid3x3}
          title="No data grids yet"
          description="Data Grids are configurable views of your tables — choose columns, set display labels, save filters, and embed them on Pages."
          action={{ label: 'Create Data Grid', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {grids.map((g) => (
            <Card
              key={g.id}
              className="cursor-pointer hover:border-primary/50 transition-colors group/card relative"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${g.id}`)}
            >
              <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all">
                {can('data_grid', 'edit') && (
                  <button
                    onClick={(e) => {
                      e.stopPropagation()
                      navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${g.id}/edit`)
                    }}
                    className="p-1 rounded text-muted-foreground/30 hover:text-foreground hover:bg-white/5 transition-colors"
                    title="Configure"
                  >
                    <ExternalLink className="h-3.5 w-3.5" />
                  </button>
                )}
                {can('data_grid', 'delete') && (
                  <button
                    onClick={(e) => { e.stopPropagation(); setToDelete(g) }}
                    className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                    title="Delete"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              <CardHeader>
                <CardTitle className="text-sm flex items-center gap-2 pr-12">
                  <Grid3x3 className="h-4 w-4 text-muted-foreground shrink-0" />
                  <span className="truncate">{g.name}</span>
                </CardTitle>
                {g.description && <CardDescription className="line-clamp-2">{g.description}</CardDescription>}
              </CardHeader>
              <CardContent>
                <p className="text-[11px] text-muted-foreground">
                  Table: {tablesById[g.table_id]?.display_name || tablesById[g.table_id]?.name || g.table_id}
                </p>
                <p className="text-[11px] text-muted-foreground">
                  {g.is_editable ? 'Editable' : 'Read-only'} · {Object.keys(g.column_overrides ?? {}).length} column override{Object.keys(g.column_overrides ?? {}).length === 1 ? '' : 's'}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal open={!!toDelete} onClose={() => setToDelete(null)} title="Delete Data Grid" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Delete <span className="font-semibold text-foreground">{toDelete?.name}</span>? This won't delete the underlying table or its data.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setToDelete(null)}>Cancel</Button>
            <Button
              variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => toDelete && deleteMutation.mutate(toDelete.id)}
            >
              Delete
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Data Grid" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <div>
            <label className="text-sm font-medium text-foreground block mb-1">Table</label>
            <select
              required
              {...register('table_id', { required: true })}
              className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
            >
              <option value="">— select a table —</option>
              {tables.map((t) => (
                <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
              ))}
            </select>
          </div>
          <Input label="Grid Name" placeholder="e.g. Open Orders" required {...register('name')} />
          <Textarea label="Description" placeholder="Optional — what this grid is for" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" disabled={!selectedTableId} isLoading={createMutation.isPending}>
              Create &amp; Configure
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
