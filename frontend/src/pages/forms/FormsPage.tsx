import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { Plus, FileText, Trash2, Play, Upload, AlertTriangle } from 'lucide-react'
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useForm } from 'react-hook-form'
import { formsApi } from '@/api/forms'
import { tablesApi } from '@/api/tables'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import type { Form } from '@/types'
import { Input, Textarea } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'

export function FormsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [formToDelete, setFormToDelete] = useState<Form | null>(null)
  const [tableId, setTableId] = useState('')
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()

  const { data: forms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      formsApi.create(orgId!, appId!, { ...data, table_id: tableId }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['forms', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
    },
    onError: (err: any) => {
      setCreateError(err?.response?.data?.detail ?? 'Failed to create. You may not have permission.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (formId: string) => formsApi.delete(orgId!, appId!, formId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['forms', orgId, appId] })
      setFormToDelete(null)
    },
  })

  const importFileRef = useRef<HTMLInputElement>(null)
  const [importError, setImportError] = useState<string | null>(null)

  const importMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      formsApi.importForm(orgId!, appId!, payload),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['forms', orgId, appId] })
      setImportError(null)
      navigate(`/orgs/${orgId}/apps/${appId}/forms/${created.form_id}`)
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
      if (!payload || typeof payload !== 'object' || payload.format !== 'pike-form') {
        setImportError("That file isn't a Pike form export.")
        return
      }
      importMutation.mutate(payload)
    } catch (err) {
      setImportError(`Couldn't read file: ${(err as Error).message}`)
    }
  }

  const tableOptions = tables.map((t) => ({ value: t.id, label: t.name }))

  return (
    <div>
      <PageHeader
        title="Forms"
        description="Create forms for data entry"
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
              disabled={!can('form', 'create') || importMutation.isPending}
              title="Upload a form exported from another app"
            >
              <Upload className="h-4 w-4" />
              {importMutation.isPending ? 'Importing…' : 'Upload'}
            </Button>
            <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('form', 'create')}>
              <Plus className="h-4 w-4" />
              New Form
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

      {forms.length === 0 ? (
        <EmptyState
          icon={FileText}
          title="No forms yet"
          description="Create forms to allow users to input data."
          action={{ label: 'Create Form', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {forms.map((f) => (
            <Card
              key={f.id}
              className="cursor-pointer hover:border-primary/50 transition-colors group/card relative"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms/${f.id}`)}
            >
              <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all">
                <button
                  onClick={(e) => { e.stopPropagation(); navigate(`/orgs/${orgId}/apps/${appId}/forms/${f.id}/entry`) }}
                  className="p-1 rounded text-muted-foreground/40 hover:text-success hover:bg-success/10 transition-colors"
                  title="Preview form"
                >
                  <Play className="h-3.5 w-3.5" />
                </button>
                {can('form', 'delete') && (
                  <button
                    onClick={(e) => { e.stopPropagation(); setFormToDelete(f) }}
                    className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                    title="Delete form"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              <CardHeader>
                <CardTitle className="text-sm">{f.name}</CardTitle>
                {f.description && <CardDescription>{f.description}</CardDescription>}
              </CardHeader>
              <CardContent>
                <p className="text-xs text-muted-foreground">{f.field_count ?? 0} fields</p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal open={!!formToDelete} onClose={() => setFormToDelete(null)} title="Delete Form" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Are you sure you want to delete <span className="font-semibold text-foreground">{formToDelete?.name}</span>? This cannot be undone.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setFormToDelete(null)}>Cancel</Button>
            <Button
              variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => formToDelete && deleteMutation.mutate(formToDelete.id)}
            >
              Delete
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Form" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Form Name" placeholder="Contact Form" required {...register('name')} />
          <Select
            label="Table"
            value={tableId}
            onValueChange={setTableId}
            options={tableOptions}
            placeholder="Select a table..."
          />
          <Textarea label="Description" placeholder="What is this form for?" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending} disabled={!tableId}>Create</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
