import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, Workflow, Play, Pause, Trash2, AlertTriangle, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { useForm } from 'react-hook-form'
import { workflowsApi } from '@/api/workflows'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardTitle, CardDescription } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'

export function WorkflowsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<{ id: string; name: string } | null>(null)
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const { data: workflows = [], isError } = useQuery({
    queryKey: ['workflows', orgId, appId],
    queryFn: () => workflowsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      workflowsApi.create(orgId!, appId!, {
        name: data.name,
        description: data.description,
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['workflows', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      navigate(`/orgs/${orgId}/apps/${appId}/workflows/${created.id}`)
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  const toggleMutation = useMutation({
    mutationFn: (workflowId: string) => workflowsApi.toggle(orgId!, appId!, workflowId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['workflows', orgId, appId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (workflowId: string) => workflowsApi.delete(orgId!, appId!, workflowId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['workflows', orgId, appId] })
      setDeleteTarget(null)
    },
  })

  const importFileRef = useRef<HTMLInputElement>(null)
  const [importError, setImportError] = useState<string | null>(null)

  const importMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      workflowsApi.importWorkflow(orgId!, appId!, payload),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['workflows', orgId, appId] })
      setImportError(null)
      navigate(`/orgs/${orgId}/apps/${appId}/workflows/${created.workflow_id}`)
    },
    onError: (err: any) => {
      setImportError(err?.response?.data?.detail ?? err?.message ?? 'Import failed')
    },
  })

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setImportError(null)
    try {
      const text = await file.text()
      const payload = JSON.parse(text)
      if (!payload || typeof payload !== 'object' || payload.format !== 'pike-workflow') {
        setImportError('That file isn\'t a Pike workflow export.')
        return
      }
      importMutation.mutate(payload)
    } catch (err) {
      setImportError(`Couldn't read file: ${(err as Error).message}`)
    }
  }


  if (isError) {
    return (
      <div className="flex flex-col items-center justify-center py-16 text-center">
        <p className="text-sm font-medium text-destructive">Failed to load workflows</p>
        <p className="text-xs text-muted-foreground mt-1">Check that the backend is running and try refreshing.</p>
      </div>
    )
  }

  return (
    <div>
      <PageHeader
        title="Workflows"
        description="Automate actions triggered by events"
        actions={
          <div className="flex items-center gap-2">
            <input
              ref={importFileRef}
              type="file"
              accept="application/json,.json"
              className="sr-only"
              onChange={handleImportFile}
            />
            <Button
              variant="outline"
              size="sm"
              onClick={() => importFileRef.current?.click()}
              disabled={!can('workflow', 'create') || importMutation.isPending}
              title="Upload a workflow exported from another app"
            >
              <Upload className="h-4 w-4" />
              {importMutation.isPending ? 'Importing…' : 'Upload'}
            </Button>
            <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('workflow', 'create')}>
              <Plus className="h-4 w-4" />
              New Workflow
            </Button>
          </div>
        }
      />

      {importError && (
        <div className="rounded-md bg-destructive/10 border border-destructive/30 px-3 py-2 mb-3 flex items-start gap-2">
          <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
          <p className="text-sm text-destructive flex-1">{importError}</p>
          <button onClick={() => setImportError(null)} className="text-destructive/60 hover:text-destructive shrink-0 text-xs">×</button>
        </div>
      )}

      {workflows.length === 0 ? (
        <EmptyState
          icon={Workflow}
          title="No workflows yet"
          description="Create workflows to automate tasks like sending emails, updating records, or calling webhooks."
          action={{ label: 'Create Workflow', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="space-y-3">
          {workflows.map((w) => (
            <Card
              key={w.id}
              className="cursor-pointer hover:border-primary/50 transition-colors"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/workflows/${w.id}`)}
            >
              <CardContent className="flex items-center justify-between py-3">
                <div>
                  <div className="flex items-center gap-2 mb-1">
                    <CardTitle className="text-sm">{w.name}</CardTitle>
                    <Badge variant={w.is_active ? 'success' : 'secondary'}>
                      {w.is_active ? 'Active' : 'Inactive'}
                    </Badge>
                  </div>
                  {w.description && (
                    <CardDescription>{w.description}</CardDescription>
                  )}
                </div>
                <div className="flex items-center gap-1">
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    onClick={(e) => { e.stopPropagation(); toggleMutation.mutate(w.id) }}
                    title={w.is_active ? 'Pause' : 'Activate'}
                  >
                    {w.is_active ? (
                      <Pause className="h-4 w-4 text-warning" />
                    ) : (
                      <Play className="h-4 w-4 text-success" />
                    )}
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    onClick={(e) => { e.stopPropagation(); setDeleteTarget({ id: w.id, name: w.name }) }}
                    title="Delete workflow"
                    disabled={!can('workflow', 'delete')}
                  >
                    <Trash2 className="h-4 w-4 text-muted-foreground hover:text-destructive" />
                  </Button>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal open={!!deleteTarget} onClose={() => setDeleteTarget(null)} title="Delete Workflow" size="sm">
        <div className="space-y-4">
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-sm text-destructive">
              This will permanently delete <strong>{deleteTarget?.name}</strong> and all its run history. This <strong>cannot be undone</strong>.
            </p>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button
              variant="destructive"
              onClick={() => deleteTarget && deleteMutation.mutate(deleteTarget.id)}
              isLoading={deleteMutation.isPending}
            >
              Delete Workflow
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Workflow" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Workflow Name" placeholder="e.g. Send welcome email" required {...register('name')} />
          <Textarea label="Description" placeholder="What does this workflow do?" {...register('description')} />
          <p className="text-xs text-muted-foreground">Add triggers after creating from the Triggers page.</p>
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
