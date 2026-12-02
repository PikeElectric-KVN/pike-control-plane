import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, BarChart2, Table2, Code2, Trash2, Upload, AlertTriangle } from 'lucide-react'
import { useRef, useState } from 'react'
import { useForm } from 'react-hook-form'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { viewsApi } from '@/api/views'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { cn } from '@/utils/cn'
import { useAppPermissions } from '@/hooks/useAppPermissions'
import type { Report } from '@/types'

const REPORT_TYPES = [
  { value: 'table', label: 'Table Report' },
  { value: 'summary', label: 'Summary Report' },
]

export function ReportsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [toDelete, setToDelete] = useState<Report | null>(null)
  const [reportType, setReportType] = useState('table')
  const [sourceType, setSourceType] = useState<'table' | 'view'>('table')
  const [tableId, setTableId] = useState('')
  const [viewId, setViewId] = useState('')
  const { register, handleSubmit, reset } = useForm<{ name: string }>()

  const { data: reports = [] } = useQuery({
    queryKey: ['reports', orgId, appId],
    queryFn: () => reportsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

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
        table_id: sourceType === 'table' ? tableId : undefined,
        view_id: sourceType === 'view' ? viewId : undefined,
        report_type: reportType as never,
        config: {},
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      setTableId('')
      setViewId('')
      setSourceType('table')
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

  const importFileRef = useRef<HTMLInputElement>(null)
  const [importError, setImportError] = useState<string | null>(null)

  const importMutation = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      reportsApi.importReport(orgId!, appId!, payload),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setImportError(null)
      navigate(`/orgs/${orgId}/apps/${appId}/reports/${created.report_id}`)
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
      if (!payload || typeof payload !== 'object' || payload.format !== 'pike-report') {
        setImportError("That file isn't a Pike report export.")
        return
      }
      importMutation.mutate(payload)
    } catch (err) {
      setImportError(`Couldn't read file: ${(err as Error).message}`)
    }
  }

  const tableOptions = tables.map((t) => ({ value: t.id, label: t.name }))
  const viewOptions = views.map((v) => ({ value: v.id, label: v.name }))
  const canCreate = sourceType === 'table' ? !!tableId : !!viewId

  return (
    <div>
      <PageHeader
        title="Reports"
        description="Build and view reports from your tables or SQL views"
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
              disabled={!can('report', 'create') || importMutation.isPending}
              title="Upload a report exported from another app"
            >
              <Upload className="h-4 w-4" />
              {importMutation.isPending ? 'Importing…' : 'Upload'}
            </Button>
            <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('report', 'create')}>
              <Plus className="h-4 w-4" />
              New Report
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

      {(() => {
        const visibleReports = reports.filter((r) => r.report_type === 'table' || r.report_type === 'summary')
        return visibleReports.length === 0 ? (
        <EmptyState
          icon={BarChart2}
          title="No reports yet"
          description="Create table or summary reports from tables or SQL views."
          action={{ label: 'Create Report', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {visibleReports.map((r) => (
            <Card
              key={r.id}
              className="cursor-pointer hover:border-primary/50 transition-colors group/card relative"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/reports/${r.id}`)}
            >
              {can('report', 'delete') && (
                <div className="absolute top-2 right-2 opacity-0 group-hover/card:opacity-100 transition-all">
                  <button
                    onClick={(e) => { e.stopPropagation(); setToDelete(r) }}
                    className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                    title="Delete"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              )}
              <CardHeader>
                <CardTitle className="text-sm">{r.name}</CardTitle>
              </CardHeader>
              <CardContent className="flex items-center gap-2">
                <Badge variant="secondary">{r.report_type}</Badge>
                {r.view_id ? (
                  <Badge variant="outline" className="text-[10px] gap-1">
                    <Code2 className="h-2.5 w-2.5" /> view
                  </Badge>
                ) : (
                  <Badge variant="outline" className="text-[10px] gap-1">
                    <Table2 className="h-2.5 w-2.5" /> table
                  </Badge>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      )})()}

      <Modal open={!!toDelete} onClose={() => setToDelete(null)} title="Delete Report" size="sm">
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

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Report" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Report Name" placeholder="Sales Overview" required {...register('name')} />

          {/* Source type toggle */}
          <div>
            <p className="text-xs font-medium text-foreground mb-1.5">Data Source</p>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setSourceType('table')}
                className={cn(
                  'flex items-center justify-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors',
                  sourceType === 'table'
                    ? 'border-primary bg-primary/10 text-primary font-medium'
                    : 'border-border text-muted-foreground hover:text-foreground',
                )}
              >
                <Table2 className="h-3.5 w-3.5" />
                Table
              </button>
              <button
                type="button"
                onClick={() => setSourceType('view')}
                className={cn(
                  'flex items-center justify-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors',
                  sourceType === 'view'
                    ? 'border-primary bg-primary/10 text-primary font-medium'
                    : 'border-border text-muted-foreground hover:text-foreground',
                )}
              >
                <Code2 className="h-3.5 w-3.5" />
                SQL View
              </button>
            </div>
          </div>

          {sourceType === 'table' ? (
            <Select
              label="Table"
              value={tableId}
              onValueChange={setTableId}
              options={tableOptions}
              placeholder="Select a table..."
            />
          ) : (
            <Select
              label="View"
              value={viewId}
              onValueChange={setViewId}
              options={viewOptions}
              placeholder={views.length === 0 ? 'No views — create one first' : 'Select a view...'}
            />
          )}

          <Select
            label="Report Type"
            value={reportType}
            onValueChange={setReportType}
            options={REPORT_TYPES}
          />

          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending} disabled={!canCreate}>
              Create
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
