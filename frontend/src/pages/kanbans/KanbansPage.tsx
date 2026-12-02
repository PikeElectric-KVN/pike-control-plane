import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { Plus, KanbanSquare, Trash2, Settings2 } from 'lucide-react'
import { useForm } from 'react-hook-form'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import type { Report } from '@/types'

export function KanbansPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toDelete, setToDelete] = useState<Report | null>(null)
  const [tableId, setTableId] = useState('')
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const { data: allReports = [] } = useQuery({
    queryKey: ['reports', orgId, appId],
    queryFn: () => reportsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })
  const kanbans = allReports.filter((r) => r.report_type === 'kanban')

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      reportsApi.create(orgId!, appId!, {
        name: data.name,
        report_type: 'kanban',
        table_id: tableId,
        config: {
          table_id: tableId,
          column_field: '',
          title_field: '',
          column_order: [],
          secondary_fields: [],
        },
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      setTableId('')
      navigate(`/orgs/${orgId}/apps/${appId}/kanbans/${created.id}`)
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

  return (
    <div>
      <PageHeader
        title="Kanbans"
        description="Build kanban boards from your table data"
        actions={
          <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('kanban', 'create')}>
            <Plus className="h-4 w-4" />
            New Kanban
          </Button>
        }
      />

      {kanbans.length === 0 ? (
        <EmptyState
          icon={KanbanSquare}
          title="No kanban boards yet"
          description="Create a kanban board to visualise and manage records by status."
          action={{ label: 'Create Kanban', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {kanbans.map((k) => {
            const cfg = k.config as { table_id?: string; column_field?: string } | undefined
            return (
              <Card
                key={k.id}
                className="cursor-pointer hover:border-warning/50 transition-colors group/card relative"
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/kanbans/${k.id}`)}
              >
                <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all">
                  {can('kanban', 'edit') && (
                    <button
                      onClick={(e) => { e.stopPropagation(); navigate(`/orgs/${orgId}/apps/${appId}/kanbans/${k.id}`) }}
                      className="p-1 rounded text-muted-foreground/40 hover:text-warning hover:bg-warning/10 transition-colors"
                      title="Configure"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {can('kanban', 'delete') && (
                    <button
                      onClick={(e) => { e.stopPropagation(); setToDelete(k) }}
                      className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                      title="Delete"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                <CardHeader>
                  <div className="flex items-center gap-2">
                    <KanbanSquare className="h-4 w-4 text-warning shrink-0" />
                    <CardTitle className="text-sm">{k.name}</CardTitle>
                  </div>
                  {k.description && <CardDescription>{k.description}</CardDescription>}
                </CardHeader>
                <CardContent>
                  <p className="text-xs text-muted-foreground">
                    {cfg?.table_id ? tableNameFor(cfg.table_id) : 'No table'}{' '}
                    {cfg?.column_field ? `· grouped by ${cfg.column_field}` : '· not configured'}
                  </p>
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}

      {/* Delete confirm */}
      <Modal open={!!toDelete} onClose={() => setToDelete(null)} title="Delete Kanban" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Delete <span className="font-semibold text-foreground">{toDelete?.name}</span>? This cannot be undone.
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

      {/* Create */}
      <Modal open={showCreate} onClose={() => { setShowCreate(false); reset(); setTableId(''); setCreateError(null) }} title="New Kanban Board" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Name" placeholder="Project Pipeline" required {...register('name')} />
          <Select
            label="Table"
            value={tableId}
            onValueChange={setTableId}
            options={tableOptions}
            placeholder="Select a table…"
          />
          <Textarea label="Description" placeholder="What is this board for?" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); reset(); setTableId(''); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending} disabled={!tableId}>Create & Configure</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
